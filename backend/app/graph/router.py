from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.models import Loan
from app.db.session import get_db
from app.graph.workflow import get_workflow_checkpoint, run_workflow_for_loan

router = APIRouter(prefix="/api/loans", tags=["workflow"])


@router.post("/{loan_id}/workflow/run")
def trigger_workflow(loan_id: str, db: Session = Depends(get_db)) -> dict:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")
    return run_workflow_for_loan(loan_id)


@router.get("/{loan_id}/workflow/state")
def inspect_workflow_checkpoint(loan_id: str) -> dict:
    state = get_workflow_checkpoint(loan_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"No Postgres checkpoint found for loan_id: {loan_id}")
    return state
