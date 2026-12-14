# Mortgage Pre-Underwriter Agent

Plug-and-play, webhook-driven Agentic AI platform for **US Mortgage Pre-Underwriting Packaging (0%-to-95% Underwriting Readiness)**—architected as a non-invasive overlay for existing Loan Origination Systems (LOS).

## Reusable Gold-Standard System PRD Structure

This repository also publishes a **domain-agnostic, 5-layer JSON PRD standard** designed so both engineering teams and AI coding agents (GitHub Copilot, Cursor, Claude Code) can parse, validate, and build systems end-to-end with strict traceability:

- [`prd/prd.schema.json`](prd/prd.schema.json) — JSON Schema (Draft 2020-12) validating all 5 layers and 19 sections (with `ai_and_agent_specifications` optional for non-AI systems).
- [`prd/prd.template.json`](prd/prd.template.json) — Copy-and-reuse blank template for any software or AI system.
- [`prd/mvp-prd.json`](prd/mvp-prd.json) — Live MVP PRD for **Mortgage Pre-Underwriter Agent**, drafted and approved section by section.

### The 5 Layers (Why → Guardrails → What → How → Proof & Build Order)

1. **Layer 1 — Strategy & Commercial Intent:** `meta` (with canonical `glossary` & `section_status`), `product_vision`, `value_proposition`, `business_case`, `scope_and_boundaries`
2. **Layer 2 — Trust, Quality & Non-Functional Constraints:** `trust_guardrails_and_compliance`, `non_functional_requirements` (including `observability_and_ops`)
3. **Layer 3 — Product Behavior & Ecosystem Integrations:** `user_journeys_and_scenarios`, `functional_requirements`, `external_integrations`
4. **Layer 4 — Technical Blueprint, Boilerplate & Contracts:** `system_architecture_and_stack`, `repository_and_boilerplate_structure`, `data_model_and_contracts`, `api_event_and_tool_contracts`, `ai_and_agent_specifications` *(optional for non-AI systems)*, `ui_ux_specifications`
5. **Layer 5 — Verification & Execution Plan:** `verification_and_test_fixtures`, `epics_and_user_stories` *(ordered by implementation sequence + dependency DAG)*, `milestones_risks_and_open_decisions`

## Reusing the Template for Your Own Project

1. Copy `prd/prd.schema.json` and `prd/prd.template.json` into your repository.
2. Fill in `meta.system_type` (omit `ai_and_agent_specifications` for deterministic non-AI systems).
3. Draft and approve each section in order, updating `meta.section_status` from `pending` → `draft` → `approved`.
