from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class Loan(Base):
    __tablename__ = "loans"

    loan_id: Mapped[str] = mapped_column(Text, primary_key=True)
    borrower_pair_id: Mapped[str] = mapped_column(Text, nullable=False, default="BP-01")
    mismo_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    los_state_hash: Mapped[str] = mapped_column(Text, nullable=False)
    complexity_tier: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="INGESTED")
    doc_bundle_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LoanDocument(Base):
    __tablename__ = "loan_documents"

    doc_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    borrower_pair_id: Mapped[str] = mapped_column(Text, nullable=False, default="BP-01")
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    ocr_status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OcrSpan(Base):
    __tablename__ = "ocr_spans"

    span_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("loan_documents.doc_id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_num: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_x0: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y0: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_x1: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y1: Mapped[float] = mapped_column(Float, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_numeric: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    is_injection_stripped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        CheckConstraint("bbox_x0 >= 0.0 AND bbox_x0 <= 1.0", name="ck_ocr_bbox_x0"),
        CheckConstraint("bbox_y0 >= 0.0 AND bbox_y0 <= 1.0", name="ck_ocr_bbox_y0"),
        CheckConstraint("bbox_x1 >= 0.0 AND bbox_x1 <= 1.0", name="ck_ocr_bbox_x1"),
        CheckConstraint("bbox_y1 >= 0.0 AND bbox_y1 <= 1.0", name="ck_ocr_bbox_y1"),
        Index("ix_ocr_spans_doc_page", "doc_id", "page_num"),
    )


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    thread_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    model_snapshot_id: Mapped[str] = mapped_column(Text, nullable=False)
    rule_pkg_ver: Mapped[str] = mapped_column(Text, nullable=False, default="fnma-2026.1")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="RUNNING")
    dark_shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal("0.000000"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SpecialistFinding(Base):
    __tablename__ = "specialist_findings"

    finding_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    borrower_pair_id: Mapped[str] = mapped_column(Text, nullable=False, default="BP-01")
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    extracted_value: Mapped[str] = mapped_column(Text, nullable=False)
    ocr_span_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ocr_spans.span_id", ondelete="SET NULL"), nullable=True
    )
    page_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    attempt_num: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    requires_forced_inspection: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    inspected_by: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("attempt_num >= 1 AND attempt_num <= 2", name="ck_findings_max_attempts"),
        Index("ix_findings_loan_domain", "loan_id", "domain"),
    )


class RuleAuditLog(Base):
    __tablename__ = "rule_audit_log"

    audit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workflow_runs.run_id", ondelete="SET NULL"), nullable=True
    )
    formula_id: Mapped[str] = mapped_column(Text, nullable=False)
    rule_pkg_ver: Mapped[str] = mapped_column(Text, nullable=False, default="fnma-2026.1")
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    outputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    pass_fail: Mapped[bool] = mapped_column(Boolean, nullable=False)
    ecoa_rule_code: Mapped[str] = mapped_column(Text, nullable=False)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StagedCondition(Base):
    __tablename__ = "staged_conditions"

    condition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    condition_code: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    draft_loe_text: Mapped[str] = mapped_column(Text, nullable=False)
    ecoa_rule_code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING_REVIEW")
    cleared_by_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("loan_documents.doc_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_REVIEW', 'APPROVED_STAGED', 'CLEARED', 'WAIVED')",
            name="ck_staged_conditions_status",
        ),
    )


class HumanOverride(Base):
    __tablename__ = "human_overrides"

    override_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("specialist_findings.finding_id", ondelete="CASCADE"), nullable=False, index=True
    )
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str] = mapped_column(Text, nullable=False)
    new_value: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "reason_code IN ('OCR_MISREAD', 'POLICY_EXCEPTION', 'STALE_DOC', 'BORROWER_PAIR_SPLIT')",
            name="ck_human_overrides_reason_code",
        ),
    )


class TransactionalOutbox(Base):
    __tablename__ = "transactional_outbox"

    outbox_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    idempotency_key: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    loan_id: Mapped[str] = mapped_column(Text, ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'DISPATCHED', 'RETRYING', 'DLQ')",
            name="ck_outbox_status",
        ),
    )


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    loan_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    processed_status: Mapped[str] = mapped_column(Text, nullable=False, default="ACCEPTED")


class SystemConfig(Base):
    __tablename__ = "system_config"

    config_key: Mapped[str] = mapped_column(Text, primary_key=True)
    config_value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[str] = mapped_column(Text, nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
