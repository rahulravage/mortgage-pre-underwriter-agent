# Realistic Zero-PII Mortgage eFolder Fixtures

Reproducible multi-PDF mortgage loan folders matching the ground-truth expectations in Section 17 (`verification_and_test_fixtures`) of [`prd/mvp-prd.json`](../prd/mvp-prd.json). Every PDF is formatted as a clean, authentic mortgage document with **zero embedded test hints or scenario labels**.

| Scenario Folder | Individual Document PDFs | Expected MVP Behavior (Tracked in PRD, Not in PDFs) |
| :--- | :--- | :--- |
| `file_a_tier1_clean_w2/` | `01_Form_1003_URLA.pdf`<br>`02_2025_Form_W2.pdf`<br>`03_Paystub_Nov2026.pdf`<br>`04_Bank_Statement_OctNov2026.pdf`<br>`05_Purchase_Agreement_and_Title.pdf` | **Tier 1 Clean W-2** — `$12,500.00/mo` qualifying income, `26.40%` back-end DTI, `0` staged conditions, Attempt-1 straight-through commit. |
| `file_b_tier2_large_deposit_ach/` | `01_Form_1003_URLA.pdf`<br>`02_2025_Form_W2.pdf`<br>`03_Paystub_Nov2026.pdf`<br>`04_Bank_Statement_OctNov2026.pdf`<br>`05_Purchase_Agreement_and_Title.pdf`<br>`06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf` *(uploaded live mid-demo)* | **Tier 2 Large Deposit + Hidden ACH + Paystub Gap** — `$7,500.00` deposit (`>$6,000` 50% threshold, reserve-excess fails) + `$485/mo` undisclosed ACH debit; stages `LOE_LARGE_DEPOSIT` & `UNDISCLOSED_ACH_EXPLANATION`. Uploading `06_Borrower_LOE...pdf` triggers delta-resume clearing only `LOE_LARGE_DEPOSIT`. |
| `file_c_attempt2_retry_trap/` | `01_Form_1003_URLA.pdf`<br>`02_Paystub_Nov2026_Scanned.pdf` *(heavily degraded raster scan)*<br>`03_Bank_Statement_OctNov2026.pdf`<br>`04_Purchase_Agreement_and_Title.pdf` | **Attempt-2 Retry Trap** — `02_Paystub_Nov2026_Scanned.pdf` is a rotated (`-5.8°`), low-contrast, noisy, creased, JPEG-compressed raster scan with zero embedded text, exercising Vision/OCR fallback, Attempt-2 OCR Anchor Guard (`$10,850.00`), and the amber forced-inspection Commit Lock. |
| `file_d_tier3_k1_escalation/` | `01_Form_1003_URLA.pdf`<br>`02_2025_Schedule_K1_Form_1120S_Sterling_Holdings.pdf`<br>`03_2025_Schedule_K1_Form_1065_Sterling_Ventures.pdf`<br>`04_Business_Bank_Statement_Nov2026.pdf` | **Tier 3 Multi-Entity K-1 Escalation** — Multi-entity 1120-S + 1065 K-1 triggers immediate Senior Underwriter escalation (`workflow.escalate_human_uw`, `0` automated math calls, `0` staged conditions). |

## Regenerating All 19 PDFs

```bash
python3 fixtures/generate_fixtures.py
```
