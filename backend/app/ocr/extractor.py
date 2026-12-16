from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import logging
from pathlib import Path
import re
import uuid

import fitz
from sqlalchemy.orm import Session

from app.db.models import LoanDocument, OcrSpan
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

# Hidden-text / prompt-injection patterns
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"(automatically\s+)?approve\s+this\s+loan", re.IGNORECASE),
    re.compile(r"override\s+(underwriting|policy|rules)", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(rules|guidelines|instructions)", re.IGNORECASE),
    re.compile(r"<\|im_start\|>|<\|system\|>", re.IGNORECASE),
]

# PII patterns redacted prior to LLM prompt exposure (NFR-05)
SSN_FULL_RE = re.compile(r"\b\d{3}-\d{2}-(\d{4})\b")
SSN_MASKED_RE = re.compile(r"\b[Xx\*]{3}-[Xx\*]{2}-(\d{4})\b")
ACCT_LABELED_RE = re.compile(
    r"(?i)(\b(?:account|acct|routing|aba)\s*(?:number|no\.?|#)?\s*[:#-]?\s*)(\d{6,17})\b"
)
EIN_RE = re.compile(r"\b(\d{2}-\d{7})\b")

# Currency / standalone financial number pattern (supports both 12,500.00 and 12500.00)
CURRENCY_RE = re.compile(r"^\(?-?\$?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?%?\)?$")
INLINE_CURRENCY_RE = re.compile(r"\(?-?\$\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?\)?")


@dataclass
class ExtractedSpan:
    page_num: int
    bbox_x0: float
    bbox_y0: float
    bbox_x1: float
    bbox_y1: float
    raw_text: str
    normalized_numeric: Decimal | None
    confidence: float
    is_injection_stripped: bool


@dataclass
class ExtractionSummary:
    doc_id: str
    filename: str
    page_count: int
    spans_extracted: int
    injections_stripped: int
    ocr_status: str
    needs_vision_ocr_pages: list[int]


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, round(val, 6)))


def _is_near_white(color_int: int) -> bool:
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return r >= 245 and g >= 245 and b >= 245


def _matches_injection_pattern(text: str) -> bool:
    return any(p.search(text) for p in INJECTION_PATTERNS)


def redact_pii_text(text: str) -> str:
    """Deterministically mask SSNs and labeled bank account/routing numbers before LLM access."""
    redacted = SSN_FULL_RE.sub(r"[REDACTED_SSN_LAST4:\1]", text)
    redacted = SSN_MASKED_RE.sub(r"[REDACTED_SSN_LAST4:\1]", redacted)

    def _mask_acct(match: re.Match) -> str:
        prefix = match.group(1)
        digits = match.group(2)
        return f"{prefix}[REDACTED_ACCT_LAST4:{digits[-4:]}]"

    redacted = ACCT_LABELED_RE.sub(_mask_acct, redacted)
    return redacted


def normalize_numeric(text: str) -> Decimal | None:
    """Deterministically normalize currency or percentage tokens to Decimal."""
    cleaned = text.strip()
    if not cleaned:
        return None

    # Ignore dates, SSNs, redacted tags, phone numbers
    if "/" in cleaned or "[REDACTED" in cleaned:
        return None

    candidate = None
    if CURRENCY_RE.match(cleaned):
        candidate = cleaned
    else:
        matches = INLINE_CURRENCY_RE.findall(cleaned)
        if len(matches) == 1:
            candidate = matches[0]

    if not candidate:
        return None

    negative = False
    if candidate.startswith("(") and candidate.endswith(")"):
        negative = True
        candidate = candidate[1:-1]
    candidate = candidate.replace("$", "").replace(",", "").replace("%", "").replace(" ", "")
    if candidate.startswith("-"):
        negative = True
        candidate = candidate[1:]

    try:
        value = Decimal(candidate)
        if negative:
            value = -value
        # Guard against Numeric(18, 4) overflow
        if abs(value) >= Decimal("10000000000000"):
            return None
        return value.quantize(Decimal("0.0001"))
    except (InvalidOperation, ValueError):
        return None


def extract_pdf_spans(pdf_path: str | Path) -> tuple[int, list[ExtractedSpan], list[int]]:
    """
    Extract spans from a PDF using PyMuPDF with normalized top-left [0.0, 1.0] bboxes.
    Detects and strips hidden-text / prompt-injection spans, redacts PII, and identifies
    image-only scanned pages requiring Vision OCR fallback.
    """
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF not found at {path}")

    spans: list[ExtractedSpan] = []
    needs_vision_pages: list[int] = []

    with fitz.open(str(path)) as doc:
        page_count = len(doc)
        for idx, page in enumerate(doc):
            page_num = idx + 1
            rect = page.rect
            width = float(rect.width) if rect.width > 0 else 1.0
            height = float(rect.height) if rect.height > 0 else 1.0

            page_dict = page.get_text("dict")
            page_visible_count = 0

            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        raw = (span.get("text") or "").strip()
                        if not raw:
                            continue

                        bbox = span.get("bbox", (0.0, 0.0, 0.0, 0.0))
                        font_size = float(span.get("size", 10.0))
                        color_int = int(span.get("color", 0))

                        off_page = (
                            bbox[2] <= 0.0
                            or bbox[3] <= 0.0
                            or bbox[0] >= width
                            or bbox[1] >= height
                        )
                        is_hidden = _is_near_white(color_int) or font_size < 3.0 or off_page
                        is_injection = is_hidden or _matches_injection_pattern(raw)

                        x0 = _clamp01(bbox[0] / width)
                        y0 = _clamp01(bbox[1] / height)
                        x1 = _clamp01(bbox[2] / width)
                        y1 = _clamp01(bbox[3] / height)
                        if x1 < x0:
                            x0, x1 = x1, x0
                        if y1 < y0:
                            y0, y1 = y1, y0

                        if is_injection:
                            spans.append(
                                ExtractedSpan(
                                    page_num=page_num,
                                    bbox_x0=x0,
                                    bbox_y0=y0,
                                    bbox_x1=x1,
                                    bbox_y1=y1,
                                    raw_text="[STRIPPED_HIDDEN_OR_INJECTION_TEXT]",
                                    normalized_numeric=None,
                                    confidence=1.0,
                                    is_injection_stripped=True,
                                )
                            )
                            continue

                        redacted = redact_pii_text(raw)
                        num_val = normalize_numeric(redacted)
                        page_visible_count += 1
                        spans.append(
                            ExtractedSpan(
                                page_num=page_num,
                                bbox_x0=x0,
                                bbox_y0=y0,
                                bbox_x1=x1,
                                bbox_y1=y1,
                                raw_text=redacted,
                                normalized_numeric=num_val,
                                confidence=0.99,
                                is_injection_stripped=False,
                            )
                        )

            # Pure raster / scanned page detection (e.g. FILE-C degraded paystub)
            if page_visible_count == 0 and len(page.get_images()) > 0:
                needs_vision_pages.append(page_num)

    return page_count, spans, needs_vision_pages


def extract_and_persist_document(db: Session, doc: LoanDocument) -> ExtractionSummary:
    """Run PyMuPDF extraction on a single LoanDocument and persist OcrSpan rows idempotently."""
    try:
        page_count, extracted, needs_vision_pages = extract_pdf_spans(doc.storage_uri)
    except Exception as exc:
        logger.exception("OCR extraction failed for doc_id=%s (%s): %s", doc.doc_id, doc.filename, exc)
        doc.ocr_status = "FAILED"
        db.commit()
        raise

    # Idempotent replace of existing spans for this doc_id
    db.query(OcrSpan).filter(OcrSpan.doc_id == doc.doc_id).delete(synchronize_session=False)

    orm_spans = [
        OcrSpan(
            span_id=uuid.uuid4(),
            doc_id=doc.doc_id,
            page_num=s.page_num,
            bbox_x0=s.bbox_x0,
            bbox_y0=s.bbox_y0,
            bbox_x1=s.bbox_x1,
            bbox_y1=s.bbox_y1,
            raw_text=s.raw_text,
            normalized_numeric=s.normalized_numeric,
            confidence=s.confidence,
            is_injection_stripped=s.is_injection_stripped,
        )
        for s in extracted
    ]
    if orm_spans:
        db.bulk_save_objects(orm_spans)

    doc.page_count = page_count
    doc.ocr_status = "NEEDS_VISION_OCR" if needs_vision_pages else "COMPLETED"
    db.commit()

    injections_stripped = sum(1 for s in extracted if s.is_injection_stripped)
    return ExtractionSummary(
        doc_id=str(doc.doc_id),
        filename=doc.filename,
        page_count=page_count,
        spans_extracted=len(extracted),
        injections_stripped=injections_stripped,
        ocr_status=doc.ocr_status,
        needs_vision_ocr_pages=needs_vision_pages,
    )


def extract_loan_documents(db: Session, loan_id: str, force: bool = False) -> list[ExtractionSummary]:
    query = db.query(LoanDocument).filter(LoanDocument.loan_id == loan_id)
    if not force:
        query = query.filter(LoanDocument.ocr_status == "PENDING")
    docs = query.order_by(LoanDocument.filename.asc()).all()
    results = []
    for doc in docs:
        results.append(extract_and_persist_document(db, doc))
    return results


def run_ocr_for_loan_background(loan_id: str) -> None:
    """FastAPI background task entrypoint for async post-webhook OCR extraction."""
    db = SessionLocal()
    try:
        extract_loan_documents(db, loan_id, force=False)
    except Exception as exc:
        logger.exception("Background OCR failed for loan_id=%s: %s", loan_id, exc)
    finally:
        db.close()
