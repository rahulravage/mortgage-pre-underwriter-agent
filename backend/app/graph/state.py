from typing import Any, Literal, TypedDict

DomainName = Literal["income", "asset", "collateral"]


class PreUWGraphState(TypedDict, total=False):
    loan_id: str
    loan_context: dict[str, Any]
    doc_manifest: list[dict[str, Any]]
    specialist_findings: dict[str, Any]
    rule_audit_log: list[dict[str, Any]]
    staged_conditions: list[dict[str, Any]]
    retry_budget: dict[str, dict[str, int]]
    dirty_domains: list[DomainName]
    hitl_state: dict[str, Any]
    escalation: dict[str, Any] | None
    status: str
    trace_events: list[dict[str, Any]]
