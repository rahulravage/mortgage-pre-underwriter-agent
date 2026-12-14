# Synthetic Demo Loan Jackets (Zero PII)

Reproducible synthetic PDF fixtures aligned to Section 17 (`verification_and_test_fixtures`) of [`prd/mvp-prd.json`](../prd/mvp-prd.json).

| Folder | PDF File(s) | Scenario & Expected MVP Outcome |
| :--- | :--- | :--- |
| `file_a_tier1_clean_w2/` | `FILE-A_Sarah_Jenkins_Loan_Jacket.pdf` (5 pages) | **Tier 1 Clean W-2** — `$12,500.00/mo` qualifying income, `26.40%` back-end DTI, `0` staged conditions, Attempt-1 straight-through commit. |
| `file_b_tier2_large_deposit_ach/` | `FILE-B_Marcus_Vance_Loan_Jacket.pdf` (4 pages)<br>`FILE-B_Borrower_LOE_Large_Deposit.pdf` (1 page) | **Tier 2 Large Deposit + Hidden ACH + Paystub Gap** — `$7,500.00` unsourced deposit (`>$6,000` 50% cap, reserve-excess fails) + `$485/mo` undisclosed ACH debit; stages `LOE_LARGE_DEPOSIT` & `UNDISCLOSED_ACH_EXPLANATION`. Uploading the companion LOE PDF triggers delta-resume clearing only `LOE_LARGE_DEPOSIT`. |
| `file_c_attempt2_retry_trap/` | `FILE-C_Elena_Rostova_Loan_Jacket.pdf` (3 pages) | **Attempt-2 Retry Trap (Skewed Scan)** — Page 2 contains an intentionally rotated/blurred paystub image (`$10,850.00/mo`) to test Attempt-2 OCR Anchor Guard + amber forced-inspection Commit Lock. |
| `file_d_tier3_k1_escalation/` | `FILE-D_Devon_Sterling_Loan_Jacket.pdf` (3 pages) | **Tier 3 Multi-Entity 1120S / 1065 K-1** — Immediate short-circuit after intake metadata extraction (`workflow.escalate_human_uw`, `0` math calls, `0` staged conditions). |

## Regenerating Fixtures

```bash
python3 fixtures/generate_fixtures.py
```
