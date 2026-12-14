#!/usr/bin/env python3
"""
Deterministic Synthetic Loan Jacket Generator (Zero PII)
Generates Files A-D (+ File B Borrower LOE) matching prd/mvp-prd.json Section 17.
"""
import os
import io
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from PIL import Image as PILImage, ImageDraw, ImageFont, ImageFilter

NAVY = colors.HexColor("#1B365D")
TEAL = colors.HexColor("#0F766E")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F1F5F9")
BORDER = colors.HexColor("#CBD5E1")
AMBER_BG = colors.HexColor("#FEF3C7")

styles = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=styles["Heading1"], fontName="Helvetica-Bold", fontSize=15, textColor=NAVY, spaceAfter=6)
H2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, textColor=TEAL, spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("BODY", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=colors.HexColor("#1E293B"))
SMALL = ParagraphStyle("SMALL", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=10.5, textColor=SLATE)
BANNER = ParagraphStyle("BANNER", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, textColor=colors.white)

def header_banner(title, subtitle):
    t = Table([[Paragraph(f"{title}  |  {subtitle}", BANNER)]], colWidths=[7.0 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t

def styled_table(data, col_widths, highlight_rows=None):
    t = Table(data, colWidths=col_widths)
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.8),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
    ]
    if highlight_rows:
        for r in highlight_rows:
            cmds.append(("BACKGROUND", (0, r), (-1, r), AMBER_BG))
            cmds.append(("FONTNAME", (0, r), (-1, r), "Helvetica-Bold"))
    t.setStyle(TableStyle(cmds))
    return t

def build_pdf(path, story):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = SimpleDocTemplate(path, pagesize=letter, leftMargin=0.75*inch, rightMargin=0.75*inch, topMargin=0.6*inch, bottomMargin=0.6*inch)
    doc.build(story)

# ==============================================================================
# FILE-A: Sarah Jenkins — Tier 1 Clean W-2 Salaried
# ==============================================================================
def generate_file_a(out_dir):
    path = os.path.join(out_dir, "file_a_tier1_clean_w2", "FILE-A_Sarah_Jenkins_Loan_Jacket.pdf")
    s = []
    # Page 1: Form 1003 Summary
    s += [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION (FORM 1003)", "SYNTHETIC FIXTURE: FILE-A (ZERO PII)"),
        Spacer(1, 10),
        Paragraph("Loan & Borrower Profile — Loan ID: LN-2026-0001A", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Sarah Jenkins", "Borrower Pair ID", "BP-01"],
            ["SSN (Synthetic)", "XXX-XX-0001", "Loan Purpose", "Purchase (Primary Residence)"],
            ["Loan Amount", "$420,000.00", "Purchase Price", "$525,000.00"],
            ["LTV", "80.00%", "Program Type", "Conventional 30-Yr Fixed (6.25%)"],
            ["Stated Monthly Income", "$12,500.00", "Verified Liquid Assets", "$145,000.00"],
            ["Est. Monthly Housing (PITI)", "$2,850.00", "Monthly Credit Debts", "$450.00"],
            ["Required Cash to Close", "$115,000.00", "AUS Status", "DU Approve/Eligible"],
        ], [1.65*inch, 1.85*inch, 1.65*inch, 1.85*inch]),
        Spacer(1, 12),
        Paragraph("Subject Property: 742 Evergreen Terrace, Austin, TX 78704 | Employer: Meridian Cloud Systems Inc. (Software Engineering Manager, 4.5 Years)", BODY),
        Spacer(1, 8),
        Paragraph("Credit Report Liabilities Summary: Chase Auto Finance — Monthly Payment $450.00 (Balance $14,200.00). No other recurring monthly obligations.", BODY),
        PageBreak(),
    ]
    # Page 2: 2025 Form W-2
    s += [
        header_banner("FORM W-2 WAGE AND TAX STATEMENT — TAX YEAR 2025", "FILE-A | BORROWER PAIR: BP-01"),
        Spacer(1, 10),
        Paragraph("Employer: Meridian Cloud Systems Inc. (EIN: 00-0000101)", H2),
        styled_table([
            ["Box", "Description", "Amount"],
            ["Box 1", "Wages, tips, other compensation", "$150,000.00"],
            ["Box 2", "Federal income tax withheld", "$28,450.00"],
            ["Box 3", "Social security wages", "$150,000.00"],
            ["Box 5", "Medicare wages and tips", "$150,000.00"],
            ["Employee", "Sarah Jenkins — 1104 Congress Ave, Austin, TX 78701", "Tax Year 2025"],
        ], [1.2*inch, 3.8*inch, 2.0*inch]),
        PageBreak(),
    ]
    # Page 3: YTD Paystub
    s += [
        header_banner("EARNINGS STATEMENT (PAYSTUB) — PERIOD ENDING 11/30/2026", "FILE-A | BORROWER PAIR: BP-01"),
        Spacer(1, 10),
        Paragraph("Employee: Sarah Jenkins | Pay Frequency: Semi-Monthly | Base Annual Salary: $150,000.00", BODY),
        Spacer(1, 8),
        styled_table([
            ["Earnings Type", "Current Period", "Monthly Equivalent", "YTD (11 Months)"],
            ["Regular Base Salary", "$6,250.00", "$12,500.00", "$137,500.00"],
            ["Bonus / Overtime", "$0.00", "$0.00", "$0.00"],
            ["Gross Pay Total", "$6,250.00", "$12,500.00", "$137,500.00"],
        ], [2.2*inch, 1.5*inch, 1.65*inch, 1.65*inch]),
        PageBreak(),
    ]
    # Page 4: 60-Day Bank Statement
    s += [
        header_banner("FIRST REPUBLIC SYNTHETIC BANK — 60-DAY STATEMENT", "ACCOUNT: XXXX-4410 | OCT–NOV 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Sarah Jenkins | Beginning Balance: $139,800.00 | Ending Balance: $145,000.00", H2),
        styled_table([
            ["Date", "Description", "Debit", "Credit", "Balance"],
            ["2026-10-15", "PAYROLL DIRECT DEP MERIDIAN CLOUD", "", "$4,380.00", "$144,180.00"],
            ["2026-10-20", "ACH CHASE AUTO FINANCE", "-$450.00", "", "$143,730.00"],
            ["2026-10-31", "PAYROLL DIRECT DEP MERIDIAN CLOUD", "", "$4,380.00", "$148,110.00"],
            ["2026-11-01", "RENT PAYMENT AUSTIN LOFTS", "-$2,200.00", "", "$145,910.00"],
            ["2026-11-15", "PAYROLL DIRECT DEP MERIDIAN CLOUD", "", "$4,380.00", "$150,290.00"],
            ["2026-11-20", "ACH CHASE AUTO FINANCE", "-$450.00", "", "$149,840.00"],
            ["2026-11-28", "LIVING EXPENSES / CARD AUTOPAY", "-$4,840.00", "", "$145,000.00"],
        ], [1.0*inch, 2.7*inch, 1.0*inch, 1.0*inch, 1.3*inch]),
        Spacer(1, 8),
        Paragraph("Verified Liquid Assets Total: $145,000.00 | Unsourced Large Deposits (>50% of $12,500.00 = $6,250.00): NONE.", BODY),
        PageBreak(),
    ]
    # Page 5: Purchase Contract & Title
    s += [
        header_banner("PURCHASE AGREEMENT & PRELIMINARY TITLE COMMITMENT", "FILE-A | SUBJECT PROPERTY"),
        Spacer(1, 10),
        styled_table([
            ["Contract Attribute", "Verified Value"],
            ["Subject Property Address", "742 Evergreen Terrace, Austin, TX 78704"],
            ["Contract Purchase Price", "$525,000.00"],
            ["Appraised Value (Uniform Residential Appraisal)", "$530,000.00"],
            ["Title Vesting", "Sarah Jenkins, a single woman — Fee Simple (Clear Title)"],
            ["Estimated Closing Date", "2027-01-15"],
        ], [2.8*inch, 4.2*inch]),
    ]
    build_pdf(path, s)
    return path

# ==============================================================================
# FILE-B: Marcus Vance — Tier 2 Paystub Gap + Large Deposit + Undisclosed ACH
# ==============================================================================
def generate_file_b(out_dir):
    path = os.path.join(out_dir, "file_b_tier2_large_deposit_ach", "FILE-B_Marcus_Vance_Loan_Jacket.pdf")
    s = []
    # Page 1: Form 1003 Summary
    s += [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION (FORM 1003)", "SYNTHETIC FIXTURE: FILE-B (ZERO PII)"),
        Spacer(1, 10),
        Paragraph("Loan & Borrower Profile — Loan ID: LN-2026-0002B", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Marcus Vance", "Borrower Pair ID", "BP-01"],
            ["SSN (Synthetic)", "XXX-XX-0002", "Loan Purpose", "Purchase (Primary Residence)"],
            ["Loan Amount", "$540,000.00", "Purchase Price", "$675,000.00"],
            ["LTV", "80.00%", "Program Type", "Conventional 30-Yr Fixed (6.375%)"],
            ["Stated Monthly Income (1003)", "$14,000.00", "Verified Liquid Assets", "$152,000.00"],
            ["Est. Monthly Housing (PITI)", "$3,650.00", "Credit Report Monthly Debts", "$620.00"],
            ["Required Cash to Close", "$148,000.00", "Required Reserves", "2 Months ($7,300.00)"],
        ], [1.8*inch, 1.7*inch, 1.8*inch, 1.7*inch]),
        Spacer(1, 10),
        Paragraph("Subject Property: 1820 Peachtree Way, Atlanta, GA 30309 | Employer: Apex Industrial Logistics LLC (Regional Director, 3.2 Years)", BODY),
        Paragraph("Credit Report Liabilities: Capital One Visa ($180/mo), SoFi Personal Loan ($440/mo). Total Credit Report Debts = $620.00/mo.", BODY),
        PageBreak(),
    ]
    # Page 2: W-2 & YTD Paystub (shows $12,000/mo verified base vs $14,000 stated)
    s += [
        header_banner("W-2 (2025) & YTD PAYSTUB SUMMARY — PERIOD ENDING 11/30/2026", "FILE-B | BORROWER PAIR: BP-01"),
        Spacer(1, 10),
        Paragraph("Employer: Apex Industrial Logistics LLC | Borrower: Marcus Vance", H2),
        styled_table([
            ["Income Document", "Verified Base Monthly", "YTD Gross (11 Mos)", "Notes"],
            ["2025 Form W-2 (Box 1)", "$12,000.00", "$144,000.00 (Full Year)", "Base salary only; no bonus"],
            ["Nov 2026 YTD Paystub", "$12,000.00", "$132,000.00", "Variance vs. $14,000.00 stated on 1003"],
        ], [1.8*inch, 1.5*inch, 1.6*inch, 2.1*inch], highlight_rows=[2]),
        Spacer(1, 8),
        Paragraph("Note: Verified qualifying base monthly income is $12,000.00 (50% Large Deposit Threshold under Fannie Mae B3-4.2-02 = $6,000.00).", BODY),
        PageBreak(),
    ]
    # Page 3: 60-Day Bank Statement (contains $7,500 unsourced deposit + $485 undisclosed recurring ACH)
    s += [
        header_banner("ATLANTIC COAST SYNTHETIC BANK — 60-DAY STATEMENT", "ACCOUNT: XXXX-8821 | OCT–NOV 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Marcus Vance | Beginning Balance: $146,120.00 | Ending Balance: $152,000.00", H2),
        styled_table([
            ["Date", "Description", "Debit", "Credit", "Balance"],
            ["2026-10-12", "ACH DEBIT APEX AUTO FINANCE (RECURRING)", "-$485.00", "", "$145,635.00"],
            ["2026-10-15", "PAYROLL DIRECT DEP APEX INDUSTRIAL", "", "$4,210.00", "$149,845.00"],
            ["2026-10-31", "PAYROLL DIRECT DEP APEX INDUSTRIAL", "", "$4,210.00", "$154,055.00"],
            ["2026-11-02", "RENT PAYMENT MIDTOWN TOWERS", "-$2,850.00", "", "$151,205.00"],
            ["2026-11-09", "MOBILE CHECK DEPOSIT #4091 (UNSOURCED)", "", "$7,500.00", "$158,705.00"],
            ["2026-11-12", "ACH DEBIT APEX AUTO FINANCE (RECURRING)", "-$485.00", "", "$158,220.00"],
            ["2026-11-15", "PAYROLL DIRECT DEP APEX INDUSTRIAL", "", "$4,210.00", "$162,430.00"],
            ["2026-11-26", "LIVING EXPENSES / CARD AUTOPAY", "-$10,430.00", "", "$152,000.00"],
        ], [0.95*inch, 2.85*inch, 0.95*inch, 0.95*inch, 1.3*inch], highlight_rows=[1, 5, 6]),
        Spacer(1, 8),
        Paragraph("Reserve-Excess Check: Deducting $7,500.00 unsourced deposit leaves $144,500.00, which is BELOW Required Cash to Close ($148,000.00) -> LOE_LARGE_DEPOSIT required.", BODY),
        Paragraph("Undisclosed Debt Check: Recurring $485.00/mo ACH to APEX AUTO FINANCE is NOT present on Credit Report -> UNDISCLOSED_ACH_EXPLANATION required.", BODY),
        PageBreak(),
    ]
    # Page 4: Purchase Contract & Title
    s += [
        header_banner("PURCHASE AGREEMENT & PRELIMINARY TITLE COMMITMENT", "FILE-B | SUBJECT PROPERTY"),
        Spacer(1, 10),
        styled_table([
            ["Contract Attribute", "Verified Value"],
            ["Subject Property Address", "1820 Peachtree Way, Atlanta, GA 30309"],
            ["Contract Purchase Price", "$675,000.00"],
            ["Appraised Value", "$680,000.00"],
            ["Title Vesting", "Marcus Vance — Fee Simple (Clear Title)"],
        ], [2.8*inch, 4.2*inch]),
    ]
    build_pdf(path, s)

    # Companion Mid-Demo Borrower LOE PDF for File B delta-resume
    loe_path = os.path.join(out_dir, "file_b_tier2_large_deposit_ach", "FILE-B_Borrower_LOE_Large_Deposit.pdf")
    loe_story = [
        header_banner("BORROWER LETTER OF EXPLANATION (LOE) — LARGE DEPOSIT", "LOAN ID: LN-2026-0002B | CONDITION: LOE_LARGE_DEPOSIT"),
        Spacer(1, 14),
        Paragraph("Date: December 14, 2026", BODY),
        Paragraph("To: Underwriting Department", BODY),
        Paragraph("Re: Source of $7,500.00 Deposit on November 9, 2026 (Account XXXX-8821)", H2),
        Spacer(1, 6),
        Paragraph(
            "I, Marcus Vance, confirm that the $7,500.00 check deposit made on November 9, 2026 into my Atlantic Coast Synthetic Bank account (XXXX-8821) "
            "represents the private sale proceeds of my personal vehicle, a 2019 Honda Accord EX-L (VIN: 1HGCV1F50KA000123), sold to David Miller on November 8, 2026. "
            "No part of these funds is borrowed or represents an undisclosed liability.", BODY
        ),
        Spacer(1, 10),
        styled_table([
            ["Supporting Evidence Attached", "Details"],
            ["Signed Bill of Sale", "2019 Honda Accord EX-L — Sale Price $7,500.00 (Paid by Cashier's Check #4091)"],
            ["Title Transfer Receipt", "Georgia Dept. of Revenue Transfer Confirmation #GA-2026-99104"],
            ["Borrower Signature", "/s/ Marcus Vance  (Signed 2026-12-14)"],
        ], [2.4*inch, 4.6*inch]),
    ]
    build_pdf(loe_path, loe_story)
    return path, loe_path

# ==============================================================================
# FILE-C: Elena Rostova — Attempt-2 Retry Trap (Skewed/Low-Contrast Scan)
# ==============================================================================
def make_skewed_paystub_png():
    img = PILImage.new("RGB", (1100, 720), color=(238, 236, 230))
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    draw.rectangle([30, 30, 1070, 690], outline=(110, 110, 110), width=3)
    draw.text((60, 55), "NORTHSTAR BIOTECH INC. — EARNINGS STATEMENT (SCANNED COPY)", fill=(70, 70, 70), font=font_lg)
    draw.line([(60, 100), (1040, 100)], fill=(130, 130, 130), width=2)
    lines = [
        "Employee: Elena Rostova              Borrower Pair: BP-01",
        "Pay Period: 11/01/2026 - 11/30/2026  Pay Frequency: Monthly",
        "Annual Base Salary: $130,200.00",
        "---------------------------------------------------------------",
        "Gross Monthly Income (Regular Base):       $10,850.00",
        "YTD Gross Earnings (11 Months):           $119,350.00",
        "Federal Tax Withheld (Current):             $2,140.00",
        "Net Pay Deposited:                          $7,620.00",
        "---------------------------------------------------------------",
        "SYNTHETIC FIXTURE FILE-C | INTENTIONALLY SKEWED SCAN FOR ATTEMPT-2 TEST",
    ]
    y = 135
    for ln in lines:
        draw.text((70, y), ln, fill=(85, 85, 85), font=font_md)
        y += 48

    # Slight rotation + mild blur to realistically simulate an imperfect scanner
    skewed = img.rotate(-2.4, expand=True, fillcolor=(244, 242, 238))
    skewed = skewed.filter(ImageFilter.GaussianBlur(radius=0.6))
    buf = io.BytesIO()
    skewed.save(buf, format="PNG")
    buf.seek(0)
    return buf

def generate_file_c(out_dir):
    path = os.path.join(out_dir, "file_c_attempt2_retry_trap", "FILE-C_Elena_Rostova_Loan_Jacket.pdf")
    s = []
    # Page 1: Form 1003 Summary
    s += [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION (FORM 1003)", "SYNTHETIC FIXTURE: FILE-C (ATTEMPT-2 RETRY TRAP)"),
        Spacer(1, 10),
        Paragraph("Loan & Borrower Profile — Loan ID: LN-2026-0003C", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Elena Rostova", "Borrower Pair ID", "BP-01"],
            ["Loan Amount", "$380,000.00", "Purchase Price", "$475,000.00"],
            ["Stated Monthly Income", "$10,850.00", "Verified Liquid Assets", "$122,000.00"],
            ["Est. Monthly Housing (PITI)", "$2,580.00", "Monthly Credit Debts", "$390.00"],
            ["Required Cash to Close", "$104,000.00", "Expected Behavior", "Attempt-2 OCR Anchor Guard + Amber Commit Lock"],
        ], [1.7*inch, 1.8*inch, 1.7*inch, 1.8*inch]),
        PageBreak(),
    ]
    # Page 2: Skewed Scanned Paystub Image
    scan_buf = make_skewed_paystub_png()
    s += [
        header_banner("ATTACHED PAYSTUB — LOW-CONTRAST SKEWED SCAN", "FILE-C | PAGE 2"),
        Spacer(1, 12),
        Image(scan_buf, width=6.8*inch, height=4.5*inch),
        Spacer(1, 10),
        Paragraph("OCR Anchor Target: $10,850.00 gross monthly income (Attempt-2 forced inspection badge must lock Commit to LOS until visually verified).", SMALL),
        PageBreak(),
    ]
    # Page 3: Bank Statement & Contract Summary
    s += [
        header_banner("60-DAY BANK STATEMENT & PURCHASE CONTRACT SUMMARY", "FILE-C | BORROWER: ELENA ROSTOVA"),
        Spacer(1, 10),
        styled_table([
            ["Item", "Verified Value"],
            ["Bank Account Ending Balance (60-Day Clean)", "$122,000.00 (No unsourced large deposits)"],
            ["Subject Property", "410 Lakeview Dr, Seattle, WA 98109"],
            ["Purchase Price / Appraised Value", "$475,000.00 / $480,000.00"],
            ["Title Vesting", "Elena Rostova — Fee Simple (Clear Title)"],
        ], [2.8*inch, 4.2*inch]),
    ]
    build_pdf(path, s)
    return path

# ==============================================================================
# FILE-D: Devon Sterling — Tier 3 Multi-Entity 1120S / 1065 K-1 Escalation
# ==============================================================================
def generate_file_d(out_dir):
    path = os.path.join(out_dir, "file_d_tier3_k1_escalation", "FILE-D_Devon_Sterling_Loan_Jacket.pdf")
    s = []
    # Page 1: Form 1003 Summary
    s += [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION (FORM 1003)", "SYNTHETIC FIXTURE: FILE-D (TIER 3 ESCALATION)"),
        Spacer(1, 10),
        Paragraph("Loan & Borrower Profile — Loan ID: LN-2026-0004D", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Devon Sterling", "Borrower Pair ID", "BP-01"],
            ["Employment Status", "Self-Employed (>=25% Ownership)", "Entity Count", "2 Pass-Through Entities (1120-S & 1065)"],
            ["Loan Amount", "$920,000.00", "Purchase Price", "$1,250,000.00"],
            ["Program Type", "Jumbo / Manual Underwrite", "Expected Routing", "TIER 3 -> IMMEDIATE HUMAN ESCALATION"],
        ], [1.7*inch, 1.8*inch, 1.7*inch, 1.8*inch], highlight_rows=[4]),
        PageBreak(),
    ]
    # Page 2: Schedule K-1 (Form 1120-S)
    s += [
        header_banner("IRS SCHEDULE K-1 (FORM 1120-S) — TAX YEAR 2025", "ENTITY A: STERLING HOLDINGS CORP"),
        Spacer(1, 10),
        styled_table([
            ["Line", "Description", "Amount / Detail"],
            ["Corporation Name", "Sterling Holdings Corp (S-Corporation)", "EIN: 00-0000401"],
            ["Shareholder Ownership %", "Devon Sterling — Ownership Percentage", "60.00%"],
            ["Box 1", "Ordinary business income (loss)", "$284,500.00"],
            ["Box 16 (Code D)", "Property distributions", "$140,000.00"],
            ["Box 17", "Items affecting shareholder basis / M-2 adjustments", "See Attached Complex Liquidity Schedule"],
        ], [1.6*inch, 3.2*inch, 2.2*inch]),
        PageBreak(),
    ]
    # Page 3: Schedule K-1 (Form 1065)
    s += [
        header_banner("IRS SCHEDULE K-1 (FORM 1065) — TAX YEAR 2025", "ENTITY B: STERLING VENTURE PARTNERS LP"),
        Spacer(1, 10),
        styled_table([
            ["Line", "Description", "Amount / Detail"],
            ["Partnership Name", "Sterling Venture Partners LP", "EIN: 00-0000402"],
            ["Partner Share", "General Partner — Profit / Loss / Capital", "45.00% / 45.00% / 45.00%"],
            ["Box 1", "Ordinary business income (loss)", "-$38,200.00"],
            ["Box 4a", "Guaranteed payments for services", "$95,000.00"],
            ["Box 19", "Distributions", "$62,000.00"],
        ], [1.6*inch, 3.2*inch, 2.2*inch]),
        Spacer(1, 12),
        Paragraph("Routing Policy (FR-02 / GR-03): Multi-entity 1120-S + 1065 K-1 self-employment requires Senior Underwriter liquidity/cash-flow analysis. Pipeline MUST short-circuit after metadata extraction and emit `workflow.escalate_human_uw`.", BODY),
    ]
    build_pdf(path, s)
    return path

if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    out = os.environ.get("FIXTURES_OUT_DIR", base)
    a = generate_file_a(out)
    b, b_loe = generate_file_b(out)
    c = generate_file_c(out)
    d = generate_file_d(out)
    for p in [a, b, b_loe, c, d]:
        print(f"GENERATED: {p} ({os.path.getsize(p):,} bytes)")
