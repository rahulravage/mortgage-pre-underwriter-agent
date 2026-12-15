import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.models import Loan, LoanDocument, OcrSpan
from app.db.session import get_db
from app.ocr.extractor import extract_loan_documents

router = APIRouter(prefix="/api/loans", tags=["ocr"])


@router.post("/{loan_id}/ocr/extract")
def trigger_loan_ocr(
    loan_id: str,
    force: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")

    summaries = extract_loan_documents(db, loan_id, force=force)
    return {
        "loan_id": loan_id,
        "documents_processed": len(summaries),
        "results": [
            {
                "doc_id": s.doc_id,
                "filename": s.filename,
                "page_count": s.page_count,
                "spans_extracted": s.spans_extracted,
                "injections_stripped": s.injections_stripped,
                "ocr_status": s.ocr_status,
                "needs_vision_ocr_pages": s.needs_vision_ocr_pages,
            }
            for s in summaries
        ],
    }


@router.get("/{loan_id}/ocr/spans")
def list_loan_ocr_spans(
    loan_id: str,
    doc_id: str | None = Query(default=None),
    only_numeric: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")

    docs = (
        db.query(LoanDocument)
        .filter(LoanDocument.loan_id == loan_id)
        .order_by(LoanDocument.filename.asc())
        .all()
    )
    doc_map = {d.doc_id: d for d in docs}

    q = db.query(OcrSpan).join(LoanDocument, OcrSpan.doc_id == LoanDocument.doc_id).filter(
        LoanDocument.loan_id == loan_id
    )
    if doc_id:
        try:
            parsed_doc_id = uuid.UUID(doc_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid doc_id UUID") from exc
        q = q.filter(OcrSpan.doc_id == parsed_doc_id)
    if only_numeric:
        q = q.filter(OcrSpan.normalized_numeric.is_not(None))

    spans = q.order_by(OcrSpan.page_num.asc(), OcrSpan.bbox_y0.asc(), OcrSpan.bbox_x0.asc()).limit(limit).all()

    return {
        "loan_id": loan_id,
        "documents": [
            {
                "doc_id": str(d.doc_id),
                "filename": d.filename,
                "doc_type": d.doc_type,
                "page_count": d.page_count,
                "ocr_status": d.ocr_status,
            }
            for d in docs
        ],
        "span_count": len(spans),
        "spans": [
            {
                "span_id": str(s.span_id),
                "doc_id": str(s.doc_id),
                "filename": doc_map[s.doc_id].filename if s.doc_id in doc_map else None,
                "page_num": s.page_num,
                "bbox": [s.bbox_x0, s.bbox_y0, s.bbox_x1, s.bbox_y1],
                "raw_text": s.raw_text,
                "normalized_numeric": str(s.normalized_numeric) if s.normalized_numeric is not None else None,
                "confidence": s.confidence,
                "is_injection_stripped": s.is_injection_stripped,
            }
            for s in spans
        ],
    }
