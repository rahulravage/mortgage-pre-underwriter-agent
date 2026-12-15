"""Initial 11-table PostgreSQL 16 schema for Mortgage Pre-Underwriter Agent MVP.

Revision ID: 0001_initial_11_tables
Revises:
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_11_tables"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "loans",
        sa.Column("loan_id", sa.Text(), primary_key=True),
        sa.Column("borrower_pair_id", sa.Text(), nullable=False, server_default="BP-01"),
        sa.Column("mismo_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("los_state_hash", sa.Text(), nullable=False),
        sa.Column("complexity_tier", sa.SmallInteger(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="INGESTED"),
        sa.Column("doc_bundle_sha256", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "loan_documents",
        sa.Column("doc_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("borrower_pair_id", sa.Text(), nullable=False, server_default="BP-01"),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("storage_uri", sa.Text(), nullable=False),
        sa.Column("ocr_status", sa.Text(), nullable=False, server_default="PENDING"),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_loan_documents_loan_id", "loan_documents", ["loan_id"])

    op.create_table(
        "ocr_spans",
        sa.Column("span_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("loan_documents.doc_id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_num", sa.Integer(), nullable=False),
        sa.Column("bbox_x0", sa.Float(), nullable=False),
        sa.Column("bbox_y0", sa.Float(), nullable=False),
        sa.Column("bbox_x1", sa.Float(), nullable=False),
        sa.Column("bbox_y1", sa.Float(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("normalized_numeric", sa.Numeric(18, 4), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("is_injection_stripped", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.CheckConstraint("bbox_x0 >= 0.0 AND bbox_x0 <= 1.0", name="ck_ocr_bbox_x0"),
        sa.CheckConstraint("bbox_y0 >= 0.0 AND bbox_y0 <= 1.0", name="ck_ocr_bbox_y0"),
        sa.CheckConstraint("bbox_x1 >= 0.0 AND bbox_x1 <= 1.0", name="ck_ocr_bbox_x1"),
        sa.CheckConstraint("bbox_y1 >= 0.0 AND bbox_y1 <= 1.0", name="ck_ocr_bbox_y1"),
    )
    op.create_index("ix_ocr_spans_doc_id", "ocr_spans", ["doc_id"])
    op.create_index("ix_ocr_spans_doc_page", "ocr_spans", ["doc_id", "page_num"])

    op.create_table(
        "workflow_runs",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("model_snapshot_id", sa.Text(), nullable=False),
        sa.Column("rule_pkg_ver", sa.Text(), nullable=False, server_default="fnma-2026.1"),
        sa.Column("status", sa.Text(), nullable=False, server_default="RUNNING"),
        sa.Column("dark_shadow", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default="0.000000"),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_workflow_runs_loan_id", "workflow_runs", ["loan_id"])
    op.create_index("ix_workflow_runs_thread_id", "workflow_runs", ["thread_id"])

    op.create_table(
        "specialist_findings",
        sa.Column("finding_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("borrower_pair_id", sa.Text(), nullable=False, server_default="BP-01"),
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("field_name", sa.Text(), nullable=False),
        sa.Column("extracted_value", sa.Text(), nullable=False),
        sa.Column("ocr_span_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ocr_spans.span_id", ondelete="SET NULL"), nullable=True),
        sa.Column("page_num", sa.Integer(), nullable=True),
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("attempt_num", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("requires_forced_inspection", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("inspected_by", sa.Text(), nullable=True),
        sa.CheckConstraint("attempt_num >= 1 AND attempt_num <= 2", name="ck_findings_max_attempts"),
    )
    op.create_index("ix_specialist_findings_loan_id", "specialist_findings", ["loan_id"])
    op.create_index("ix_findings_loan_domain", "specialist_findings", ["loan_id", "domain"])

    op.create_table(
        "rule_audit_log",
        sa.Column("audit_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("workflow_runs.run_id", ondelete="SET NULL"), nullable=True),
        sa.Column("formula_id", sa.Text(), nullable=False),
        sa.Column("rule_pkg_ver", sa.Text(), nullable=False, server_default="fnma-2026.1"),
        sa.Column("inputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("pass_fail", sa.Boolean(), nullable=False),
        sa.Column("ecoa_rule_code", sa.Text(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_rule_audit_log_loan_id", "rule_audit_log", ["loan_id"])

    op.create_table(
        "staged_conditions",
        sa.Column("condition_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("condition_code", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("draft_loe_text", sa.Text(), nullable=False),
        sa.Column("ecoa_rule_code", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="PENDING_REVIEW"),
        sa.Column("cleared_by_doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("loan_documents.doc_id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING_REVIEW', 'APPROVED_STAGED', 'CLEARED', 'WAIVED')",
            name="ck_staged_conditions_status",
        ),
    )
    op.create_index("ix_staged_conditions_loan_id", "staged_conditions", ["loan_id"])

    op.create_table(
        "human_overrides",
        sa.Column("override_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("finding_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("specialist_findings.finding_id", ondelete="CASCADE"), nullable=False),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=False),
        sa.Column("new_value", sa.Text(), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "reason_code IN ('OCR_MISREAD', 'POLICY_EXCEPTION', 'STALE_DOC', 'BORROWER_PAIR_SPLIT')",
            name="ck_human_overrides_reason_code",
        ),
    )
    op.create_index("ix_human_overrides_finding_id", "human_overrides", ["finding_id"])
    op.create_index("ix_human_overrides_loan_id", "human_overrides", ["loan_id"])

    op.create_table(
        "transactional_outbox",
        sa.Column("outbox_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False, unique=True),
        sa.Column("loan_id", sa.Text(), sa.ForeignKey("loans.loan_id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="PENDING"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'DISPATCHED', 'RETRYING', 'DLQ')",
            name="ck_outbox_status",
        ),
    )
    op.create_index("ix_transactional_outbox_loan_id", "transactional_outbox", ["loan_id"])
    op.create_index("ix_transactional_outbox_status", "transactional_outbox", ["status"])

    op.create_table(
        "webhook_events",
        sa.Column("event_id", sa.Text(), primary_key=True),
        sa.Column("loan_id", sa.Text(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("signature_valid", sa.Boolean(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("processed_status", sa.Text(), nullable=False, server_default="ACCEPTED"),
    )
    op.create_index("ix_webhook_events_loan_id", "webhook_events", ["loan_id"])

    op.create_table(
        "system_config",
        sa.Column("config_key", sa.Text(), primary_key=True),
        sa.Column("config_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.execute(
        """
        INSERT INTO system_config (config_key, config_value, updated_by)
        VALUES
          ('kill_switch_enabled', '{"enabled": false}'::jsonb, 'migration_0001'),
          ('dark_shadow_mode', '{"enabled": false}'::jsonb, 'migration_0001')
        ON CONFLICT (config_key) DO NOTHING;
        """
    )


def downgrade() -> None:
    for table in [
        "system_config",
        "webhook_events",
        "transactional_outbox",
        "human_overrides",
        "staged_conditions",
        "rule_audit_log",
        "specialist_findings",
        "workflow_runs",
        "ocr_spans",
        "loan_documents",
        "loans",
    ]:
        op.drop_table(table)
