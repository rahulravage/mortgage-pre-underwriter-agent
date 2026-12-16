from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.models import Loan
from app.db.session import get_db
from app.graph.workflow import (
    get_workflow_checkpoint,
    is_paused_at_hitl,
    resume_workflow_for_loan,
    run_workflow_for_loan,
)

router = APIRouter(prefix="/api/loans", tags=["workflow"])


class WorkflowResumeRequest(BaseModel):
    action: str = "DRIFT_CHECK"
    resume_reason: str = "manual_resume"
    approved_by: str | None = None


@router.post("/{loan_id}/workflow/run")
def trigger_workflow(loan_id: str, force_restart: bool = False, db: Session = Depends(get_db)) -> dict:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")
    return run_workflow_for_loan(loan_id, force_restart=force_restart)


@router.post("/{loan_id}/workflow/resume")
def resume_workflow(loan_id: str, req: WorkflowResumeRequest, db: Session = Depends(get_db)) -> dict:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")
    if not is_paused_at_hitl(loan_id):
        raise HTTPException(
            status_code=409,
            detail=f"Loan {loan_id} is not currently paused at hitl_interrupt",
        )
    return resume_workflow_for_loan(
        loan_id=loan_id,
        action=req.action,
        resume_reason=req.resume_reason,
        approved_by=req.approved_by,
    )


@router.get("/{loan_id}/workflow/state")
def inspect_workflow_checkpoint(loan_id: str) -> dict:
    state = get_workflow_checkpoint(loan_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"No Postgres checkpoint found for loan_id: {loan_id}")
    return state
