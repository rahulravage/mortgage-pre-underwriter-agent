from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from pydantic import BaseModel

TWO_PLACES = Decimal("0.01")
RULE_PKG_VER = "fnma-2026.1"

# Matches currency/numeric tokens such as $128,450.00, ($485.00), -485.00, 10,850, 26.40%
NUMERIC_TOKEN_RE = re.compile(r"\(?-?\$?\s*\d{1,3}(?:,\d{3})*(?:\.\d{1,4})?%?\)?|\(?-?\$?\s*\d+(?:\.\d{1,4})?%?\)?")


def _normalize_token_to_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True
        cleaned = cleaned[1:-1]
    cleaned = cleaned.replace("$", "").replace(",", "").replace("%", "").replace(" ", "")
    if cleaned.startswith("-"):
        negative = True
        cleaned = cleaned[1:]
    if not cleaned:
        return None
    try:
        val = Decimal(cleaned)
        if negative:
            val = -val
        return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None


class OcrAnchorGuardRequest(BaseModel):
    loan_id: str
    proposed_numeric_value: Decimal | str | float
    ocr_span_id: str
    ocr_raw_text: str


def verify_ocr_anchor_guard(req: OcrAnchorGuardRequest) -> dict:
    """
    Guardrail GR-02: Immutable OCR Anchor Guard.
    On Attempt-2 cognitive retries, any modified numerical value MUST match an extracted
    OCR span token verbatim (after deterministic currency/comma normalization) or immediately
    short-circuit to human review.
    """
    proposed = _normalize_token_to_decimal(str(req.proposed_numeric_value))
    if proposed is None:
        return {
            "loan_id": req.loan_id,
            "ocr_span_id": req.ocr_span_id,
            "anchored": False,
            "normalized_proposed": str(req.proposed_numeric_value),
            "normalized_ocr": None,
            "matched_ocr_token": None,
            "action": "SHORT_CIRCUIT_HUMAN",
            "formula_id": "GUARD_OCR_ANCHOR_01",
            "rule_pkg_ver": RULE_PKG_VER,
            "ecoa_rule_code": "ECOA_GUARD_ANCHOR_01",
        }

    candidates = NUMERIC_TOKEN_RE.findall(req.ocr_raw_text or "")
    first_normalized_ocr: Decimal | None = None
    matched_token: str | None = None
    matched_decimal: Decimal | None = None

    for tok in candidates:
        norm = _normalize_token_to_decimal(tok)
        if norm is None:
            continue
        if first_normalized_ocr is None:
            first_normalized_ocr = norm
        if norm == proposed:
            matched_token = tok.strip()
            matched_decimal = norm
            break

    anchored = matched_decimal is not None
    return {
        "loan_id": req.loan_id,
        "ocr_span_id": req.ocr_span_id,
        "anchored": anchored,
        "normalized_proposed": f"{proposed:.2f}",
        "normalized_ocr": f"{matched_decimal:.2f}" if anchored else (f"{first_normalized_ocr:.2f}" if first_normalized_ocr is not None else None),
        "matched_ocr_token": matched_token,
        "action": "ACCEPT" if anchored else "SHORT_CIRCUIT_HUMAN",
        "formula_id": "GUARD_OCR_ANCHOR_01",
        "rule_pkg_ver": RULE_PKG_VER,
        "ecoa_rule_code": "ECOA_GUARD_ANCHOR_01",
    }
