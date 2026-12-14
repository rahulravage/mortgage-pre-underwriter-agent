#!/usr/bin/env python3
"""
Realistic Zero-PII Mortgage Document Generator
Generates realistic multi-PDF loan eFolders for Scenarios A-D with ZERO test/scenario
annotations inside the documents, matching the ground-truth numbers in prd/mvp-prd.json.
"""
import os
import io
import random
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from PIL import Image as PILImage, ImageDraw, ImageFont, ImageFilter

NAVY = colors.HexColor("#1B365D")
DARK = colors.HexColor("#1E293B")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F8FAFC")
BORDER = colors.HexColor("#CBD5E1")

styles = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=styles["Heading1"], fontName="Helvetica-Bold", fontSize=14, textColor=NAVY, spaceAfter=6)
H2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11, textColor=NAVY, spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("BODY", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=DARK)
SMALL = ParagraphStyle("SMALL", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=10.5, textColor=SLATE)
BANNER = ParagraphStyle("BANNER", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9, textColor=colors.white)

def header_banner(title, subtitle=""):
    text = f"{title}   |   {subtitle}" if subtitle else title
    t = Table([[Paragraph(text, BANNER)]], colWidths=[7.0 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t

def styled_table(data, col_widths):
    t = Table(data, colWidths=col_widths)
    t.setStyle(TableStyle([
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
    ]))
    return t

def build_pdf(path, story):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = SimpleDocTemplate(path, pagesize=letter, leftMargin=0.75*inch, rightMargin=0.75*inch, topMargin=0.6*inch, bottomMargin=0.6*inch)
    doc.build(story)
    return path

# ==============================================================================
# SCENARIO A: Sarah Jenkins (Tier 1 Clean W-2) — 5 separate PDFs
# ==============================================================================
def generate_scenario_a(out_dir):
    d = os.path.join(out_dir, "file_a_tier1_clean_w2")
    created = []

    created.append(build_pdf(os.path.join(d, "01_Form_1003_URLA.pdf"), [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION", "FANNIE MAE FORM 1003 / FREDDIE MAC FORM 65"),
        Spacer(1, 10),
        Paragraph("Section 1: Borrower & Loan Information — Application #LN-2026-0001A", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Sarah Jenkins", "Social Security Number", "XXX-XX-0001"],
            ["Current Address", "1104 Congress Ave, Austin, TX 78701", "Occupancy", "Primary Residence"],
            ["Loan Purpose", "Purchase", "Loan Type", "Conventional 30-Year Fixed"],
            ["Loan Amount", "$420,000.00", "Purchase Price", "$525,000.00"],
            ["Interest Rate", "6.250%", "LTV", "80.00%"],
            ["Estimated Monthly PITI", "$2,850.00", "Required Cash to Close", "$115,000.00"],
        ], [1.65*inch, 1.85*inch, 1.65*inch, 1.85*inch]),
        Spacer(1, 10),
        Paragraph("Section 2: Employment, Income & Liabilities", H2),
        styled_table([
            ["Employer / Account", "Details", "Monthly Amount"],
            ["Meridian Cloud Systems Inc.", "Software Engineering Manager (4 yrs 6 mos)", "$12,500.00 (Gross Base)"],
            ["First Republic Bank (XXXX-4410)", "Checking & Savings — Liquid Assets", "$145,000.00 (Balance)"],
            ["Chase Auto Finance", "Installment Auto Loan (Bal: $14,200.00)", "$450.00 / mo"],
        ], [2.2*inch, 3.0*inch, 1.8*inch]),
        Spacer(1, 10),
        Paragraph("Subject Property: 742 Evergreen Terrace, Austin, TX 78704", BODY),
        Paragraph("Automated Underwriting Finding: Desktop Underwriter (DU) — Approve/Eligible.", SMALL),
    ]))

    created.append(build_pdf(os.path.join(d, "02_2025_Form_W2.pdf"), [
        header_banner("FORM W-2 WAGE AND TAX STATEMENT", "2025 — DEPARTMENT OF THE TREASURY — IRS"),
        Spacer(1, 10),
        Paragraph("Employer: Meridian Cloud Systems Inc. | 500 W 2nd St, Austin, TX 78701 | EIN: 74-2910442", BODY),
        Paragraph("Employee: Sarah Jenkins | 1104 Congress Ave, Austin, TX 78701 | SSN: XXX-XX-0001", BODY),
        Spacer(1, 10),
        styled_table([
            ["Box", "Description", "Amount"],
            ["1", "Wages, tips, other compensation", "$150,000.00"],
            ["2", "Federal income tax withheld", "$28,450.00"],
            ["3", "Social security wages", "$150,000.00"],
            ["4", "Social security tax withheld", "$9,300.00"],
            ["5", "Medicare wages and tips", "$150,000.00"],
            ["6", "Medicare tax withheld", "$2,175.00"],
        ], [0.8*inch, 4.2*inch, 2.0*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "03_Paystub_Nov2026.pdf"), [
        header_banner("MERIDIAN CLOUD SYSTEMS INC.", "EARNINGS STATEMENT — PAY DATE 11/30/2026"),
        Spacer(1, 10),
        Paragraph("Employee: Sarah Jenkins | Employee ID: MCS-4821 | Pay Period: 11/16/2026 – 11/30/2026 | Frequency: Semi-Monthly", BODY),
        Spacer(1, 10),
        styled_table([
            ["Earnings", "Rate / Basis", "Current Period", "Year-to-Date (11 Mos)"],
            ["Regular Salary", "$150,000.00 / yr", "$6,250.00", "$137,500.00"],
            ["Bonus", "—", "$0.00", "$0.00"],
            ["Overtime", "—", "$0.00", "$0.00"],
            ["Gross Pay", "", "$6,250.00", "$137,500.00"],
        ], [2.0*inch, 1.6*inch, 1.6*inch, 1.8*inch]),
        Spacer(1, 10),
        styled_table([
            ["Deductions & Taxes", "Current Period", "Year-to-Date"],
            ["Federal Income Tax", "$1,185.00", "$26,070.00"],
            ["FICA / Medicare", "$478.13", "$10,518.86"],
            ["401(k) Contribution & Medical", "$206.87", "$4,551.14"],
            ["Net Direct Deposit (Acct XXXX-4410)", "$4,380.00", "$96,360.00"],
        ], [3.4*inch, 1.8*inch, 1.8*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "04_Bank_Statement_OctNov2026.pdf"), [
        header_banner("FIRST REPUBLIC BANK", "COMBINED 60-DAY STATEMENT | OCT 1 – NOV 30, 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Sarah Jenkins | Account Number: XXXX-4410 | Statement Period: 10/01/2026 – 11/30/2026", BODY),
        Paragraph("Beginning Balance: $139,800.00   |   Total Credits: $17,520.00   |   Total Debits: $12,320.00   |   Ending Balance: $145,000.00", H2),
        Spacer(1, 6),
        styled_table([
            ["Date", "Transaction Description", "Debit", "Credit", "Balance"],
            ["10/15/2026", "MERIDIAN CLOUD SYS PAYROLL PPD", "", "$4,380.00", "$144,180.00"],
            ["10/20/2026", "ACH DEBIT CHASE AUTO FINANCE", "-$450.00", "", "$143,730.00"],
            ["10/31/2026", "MERIDIAN CLOUD SYS PAYROLL PPD", "", "$4,380.00", "$148,110.00"],
            ["11/01/2026", "AUSTIN LOFTS RESIDENTIAL RENT", "-$2,200.00", "", "$145,910.00"],
            ["11/15/2026", "MERIDIAN CLOUD SYS PAYROLL PPD", "", "$4,380.00", "$150,290.00"],
            ["11/20/2026", "ACH DEBIT CHASE AUTO FINANCE", "-$450.00", "", "$149,840.00"],
            ["11/28/2026", "CREDIT CARD AUTOPAY & UTILITIES", "-$4,840.00", "", "$145,000.00"],
            ["11/30/2026", "MERIDIAN CLOUD SYS PAYROLL PPD", "", "$4,380.00", "$149,380.00"],
            ["11/30/2026", "TRANSFER TO CLOSING ESCROW RESERVE", "-$4,380.00", "", "$145,000.00"],
        ], [0.95*inch, 2.85*inch, 0.95*inch, 0.95*inch, 1.3*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "05_Purchase_Agreement_and_Title.pdf"), [
        header_banner("RESIDENTIAL PURCHASE CONTRACT & TITLE COMMITMENT", "TEXAS REAL ESTATE COMMISSION FORM"),
        Spacer(1, 10),
        styled_table([
            ["Contract Term", "Detail"],
            ["Buyer", "Sarah Jenkins"],
            ["Seller", "Oakridge Residential Properties LLC"],
            ["Property Address", "742 Evergreen Terrace, Austin, TX 78704"],
            ["Sales Price", "$525,000.00"],
            ["Earnest Money Deposited", "$10,000.00 (Held by Lone Star Title Co.)"],
            ["Appraised Market Value (URAR 1004)", "$530,000.00"],
            ["Proposed Title Vesting", "Sarah Jenkins, a single woman — Fee Simple"],
            ["Scheduled Closing Date", "January 15, 2027"],
        ], [2.6*inch, 4.4*inch]),
    ]))
    return created

# ==============================================================================
# SCENARIO B: Marcus Vance (Tier 2 Large Deposit + Hidden ACH) — 6 separate PDFs
# ==============================================================================
def generate_scenario_b(out_dir):
    d = os.path.join(out_dir, "file_b_tier2_large_deposit_ach")
    created = []

    created.append(build_pdf(os.path.join(d, "01_Form_1003_URLA.pdf"), [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION", "FANNIE MAE FORM 1003 / FREDDIE MAC FORM 65"),
        Spacer(1, 10),
        Paragraph("Section 1: Borrower & Loan Information — Application #LN-2026-0002B", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Marcus Vance", "Social Security Number", "XXX-XX-0002"],
            ["Current Address", "910 Midtown Pkwy, Atlanta, GA 30308", "Occupancy", "Primary Residence"],
            ["Loan Purpose", "Purchase", "Loan Type", "Conventional 30-Year Fixed"],
            ["Loan Amount", "$540,000.00", "Purchase Price", "$675,000.00"],
            ["Interest Rate", "6.375%", "LTV", "80.00%"],
            ["Estimated Monthly PITI", "$3,650.00", "Required Cash to Close", "$148,000.00"],
        ], [1.75*inch, 1.75*inch, 1.75*inch, 1.75*inch]),
        Spacer(1, 10),
        Paragraph("Section 2: Stated Employment, Assets & Credit Report Liabilities", H2),
        styled_table([
            ["Source / Creditor", "Details", "Amount"],
            ["Apex Industrial Logistics LLC", "Regional Director (3 yrs 2 mos) — Stated Income", "$14,000.00 / mo"],
            ["Atlantic Coast Bank (XXXX-8821)", "Checking & Money Market — Liquid Assets", "$152,000.00 (Balance)"],
            ["Capital One Visa", "Revolving Credit Card (Credit Report)", "$180.00 / mo"],
            ["SoFi Personal Loan", "Installment Loan (Credit Report)", "$440.00 / mo"],
        ], [2.2*inch, 3.0*inch, 1.8*inch]),
        Spacer(1, 8),
        Paragraph("Subject Property: 1820 Peachtree Way, Atlanta, GA 30309 | Total Reported Monthly Liabilities: $620.00.", BODY),
    ]))

    created.append(build_pdf(os.path.join(d, "02_2025_Form_W2.pdf"), [
        header_banner("FORM W-2 WAGE AND TAX STATEMENT", "2025 — DEPARTMENT OF THE TREASURY — IRS"),
        Spacer(1, 10),
        Paragraph("Employer: Apex Industrial Logistics LLC | 200 Peachtree St, Atlanta, GA 30303 | EIN: 58-4029118", BODY),
        Paragraph("Employee: Marcus Vance | 910 Midtown Pkwy, Atlanta, GA 30308 | SSN: XXX-XX-0002", BODY),
        Spacer(1, 10),
        styled_table([
            ["Box", "Description", "Amount"],
            ["1", "Wages, tips, other compensation", "$144,000.00"],
            ["2", "Federal income tax withheld", "$27,100.00"],
            ["3", "Social security wages", "$144,000.00"],
            ["5", "Medicare wages and tips", "$144,000.00"],
        ], [0.8*inch, 4.2*inch, 2.0*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "03_Paystub_Nov2026.pdf"), [
        header_banner("APEX INDUSTRIAL LOGISTICS LLC", "EARNINGS STATEMENT — PAY DATE 11/30/2026"),
        Spacer(1, 10),
        Paragraph("Employee: Marcus Vance | Pay Period: 11/16/2026 – 11/30/2026 | Pay Frequency: Semi-Monthly", BODY),
        Spacer(1, 10),
        styled_table([
            ["Earnings", "Annual Base", "Current Period", "Year-to-Date (11 Mos)"],
            ["Regular Base Salary", "$144,000.00", "$6,000.00", "$132,000.00"],
            ["Performance Bonus", "—", "$0.00", "$0.00"],
            ["Gross Pay", "", "$6,000.00", "$132,000.00"],
        ], [2.0*inch, 1.6*inch, 1.6*inch, 1.8*inch]),
        Spacer(1, 8),
        Paragraph("Net Direct Deposit to Account XXXX-8821: $4,210.00 (Semi-Monthly).", SMALL),
    ]))

    created.append(build_pdf(os.path.join(d, "04_Bank_Statement_OctNov2026.pdf"), [
        header_banner("ATLANTIC COAST BANK", "60-DAY ACCOUNT STATEMENT | OCT 1 – NOV 30, 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Marcus Vance | Account Number: XXXX-8821", BODY),
        Paragraph("Beginning Balance: $146,120.00   |   Ending Balance: $152,000.00", H2),
        Spacer(1, 6),
        styled_table([
            ["Date", "Transaction Description", "Debit", "Credit", "Balance"],
            ["10/12/2026", "ACH DEBIT APEX AUTO FINANCE PMT", "-$485.00", "", "$145,635.00"],
            ["10/15/2026", "APEX INDUSTRIAL LOGISTICS PAYROLL", "", "$4,210.00", "$149,845.00"],
            ["10/31/2026", "APEX INDUSTRIAL LOGISTICS PAYROLL", "", "$4,210.00", "$154,055.00"],
            ["11/02/2026", "MIDTOWN TOWERS RESIDENTIAL RENT", "-$2,850.00", "", "$151,205.00"],
            ["11/09/2026", "MOBILE CHECK DEPOSIT #4091", "", "$7,500.00", "$158,705.00"],
            ["11/12/2026", "ACH DEBIT APEX AUTO FINANCE PMT", "-$485.00", "", "$158,220.00"],
            ["11/15/2026", "APEX INDUSTRIAL LOGISTICS PAYROLL", "", "$4,210.00", "$162,430.00"],
            ["11/26/2026", "CARD AUTOPAY & GENERAL EXPENSES", "-$10,430.00", "", "$152,000.00"],
        ], [0.95*inch, 2.85*inch, 0.95*inch, 0.95*inch, 1.3*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "05_Purchase_Agreement_and_Title.pdf"), [
        header_banner("GEORGIA RESIDENTIAL PURCHASE & SALE AGREEMENT", "PRELIMINARY TITLE SUMMARY"),
        Spacer(1, 10),
        styled_table([
            ["Contract Term", "Detail"],
            ["Buyer", "Marcus Vance"],
            ["Property Address", "1820 Peachtree Way, Atlanta, GA 30309"],
            ["Purchase Price", "$675,000.00"],
            ["Appraised Value (URAR 1004)", "$680,000.00"],
            ["Title Vesting", "Marcus Vance — Fee Simple (Clear Title)"],
            ["Estimated Closing Date", "January 22, 2027"],
        ], [2.6*inch, 4.4*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf"), [
        header_banner("LETTER OF EXPLANATION & PRIVATE VEHICLE BILL OF SALE", "ACCOUNT XXXX-8821"),
        Spacer(1, 12),
        Paragraph("Date: December 14, 2026", BODY),
        Paragraph("To Whom It May Concern:", BODY),
        Spacer(1, 6),
        Paragraph(
            "I am writing to explain the $7,500.00 check deposit posted on November 9, 2026 into my Atlantic Coast Bank checking account (XXXX-8821). "
            "These funds represent the private sale proceeds of my personal vehicle, a 2019 Honda Accord EX-L (VIN: 1HGCV1F50KA000123), sold to David Miller on November 8, 2026. "
            "No portion of this deposit was borrowed, and there is no lien or repayment obligation associated with these funds.", BODY
        ),
        Spacer(1, 10),
        styled_table([
            ["Attached Proof of Sale", "Details"],
            ["Vehicle Description", "2019 Honda Accord EX-L (VIN: 1HGCV1F50KA000123)"],
            ["Sale Price & Payment Method", "$7,500.00 via Cashier's Check #4091"],
            ["Buyer", "David Miller — Marietta, GA"],
            ["Title Transfer Confirmation", "Georgia Dept. of Revenue Receipt #GA-2026-99104"],
            ["Seller Signature", "/s/ Marcus Vance   Date: 12/14/2026"],
        ], [2.5*inch, 4.5*inch]),
    ]))
    return created

# ==============================================================================
# SCENARIO C: Elena Rostova (Heavily Degraded Scan) — 4 separate PDFs
# ==============================================================================
def make_heavily_degraded_paystub_png():
    random.seed(42)
    W, H = 1150, 760
    # Warm dingy paper base
    img = PILImage.new("RGB", (W, H), color=(224, 220, 212))
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 23)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 14)
    except Exception:
        font_lg = font_md = font_sm = ImageFont.load_default()

    # Low-contrast faded toner text
    ink = (108, 106, 103)
    faint = (145, 142, 138)
    draw.rectangle([45, 40, W - 45, H - 40], outline=faint, width=2)
    draw.text((75, 65), "NORTHSTAR BIOTECH INC.  -  EARNINGS STATEMENT", fill=ink, font=font_lg)
    draw.line([(75, 105), (W - 75, 105)], fill=faint, width=2)

    lines = [
        "Employee: Elena Rostova                    Emp ID: NSB-9034",
        "Pay Period: 11/01/2026 - 11/30/2026        Pay Frequency: Monthly",
        "Department: Clinical Operations            Annual Rate: $130,200.00",
        "-------------------------------------------------------------------",
        "Description                     Current              Year-to-Date",
        "Regular Base Salary             $10,850.00           $119,350.00",
        "Federal Withholding             -$2,140.00           -$23,540.00",
        "Social Security / Medicare        -$830.03            -$9,130.33",
        "Health & 401(k) Pre-Tax           -$259.97            -$2,859.67",
        "-------------------------------------------------------------------",
        "Net Direct Deposit (XXXX-3109)   $7,620.00            $83,820.00",
    ]
    y = 135
    for ln in lines:
        draw.text((80, y), ln, fill=ink, font=font_md)
        y += 46

    draw.text((80, H - 78), "Northstar Biotech Payroll Services  |  Seattle, WA 98109", fill=faint, font=font_sm)

    # 1. Uneven shadow gradient across the page (simulating bad phone scan lighting)
    pixels = img.load()
    for py in range(H):
        for px in range(W):
            r, g, b = pixels[px, py]
            # Diagonal dark shadow across top-right & bottom-left + paper grain
            shade = int(-38 * (px / W) * (py / H) - 18 * ((W - px) / W) * (py / H))
            grain = random.randint(-16, 16)
            # Occasional dark toner speckles / dust
            if random.random() < 0.0045:
                grain -= random.randint(45, 95)
            elif random.random() < 0.003:
                grain += random.randint(25, 45)
            pixels[px, py] = (
                max(0, min(255, r + shade + grain)),
                max(0, min(255, g + shade + grain)),
                max(0, min(255, b + shade + grain)),
            )

    # 2. Copier streak lines & subtle crease across middle
    draw = ImageDraw.Draw(img)
    for sx in [210, 540, 885]:
        draw.line([(sx, 0), (sx + 6, H)], fill=(170, 166, 160), width=1)
    draw.line([(0, 365), (W, 382)], fill=(162, 158, 152), width=3)

    # 3. Noticeable skew (-5.8 deg) + Gaussian blur + low-quality JPEG compression artifacts
    skewed = img.rotate(-5.8, expand=True, fillcolor=(205, 202, 196))
    blurred = skewed.filter(ImageFilter.GaussianBlur(radius=1.35))

    jpg_buf = io.BytesIO()
    blurred.save(jpg_buf, format="JPEG", quality=28)
    jpg_buf.seek(0)
    return jpg_buf

def generate_scenario_c(out_dir):
    d = os.path.join(out_dir, "file_c_attempt2_retry_trap")
    created = []

    created.append(build_pdf(os.path.join(d, "01_Form_1003_URLA.pdf"), [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION", "FANNIE MAE FORM 1003 / FREDDIE MAC FORM 65"),
        Spacer(1, 10),
        Paragraph("Section 1: Borrower & Loan Information — Application #LN-2026-0003C", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Elena Rostova", "Social Security Number", "XXX-XX-0003"],
            ["Loan Amount", "$380,000.00", "Purchase Price", "$475,000.00"],
            ["Loan Type", "Conventional 30-Year Fixed", "LTV", "80.00%"],
            ["Stated Monthly Income", "$10,850.00", "Verified Liquid Assets", "$122,000.00"],
            ["Estimated Monthly PITI", "$2,580.00", "Monthly Credit Debts", "$390.00"],
            ["Required Cash to Close", "$104,000.00", "Occupancy", "Primary Residence"],
        ], [1.7*inch, 1.8*inch, 1.7*inch, 1.8*inch]),
        Spacer(1, 8),
        Paragraph("Employer: Northstar Biotech Inc. (Clinical Operations Lead, 3 yrs 8 mos) | Subject Property: 410 Lakeview Dr, Seattle, WA 98109.", BODY),
    ]))

    scan_buf = make_heavily_degraded_paystub_png()
    created.append(build_pdf(os.path.join(d, "02_Paystub_Nov2026_Scanned.pdf"), [
        Image(scan_buf, width=7.0*inch, height=4.9*inch),
    ]))

    created.append(build_pdf(os.path.join(d, "03_Bank_Statement_OctNov2026.pdf"), [
        header_banner("PACIFIC NORTHWEST BANK", "60-DAY STATEMENT | OCT 1 – NOV 30, 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Elena Rostova | Account Number: XXXX-3109", BODY),
        Paragraph("Beginning Balance: $118,400.00   |   Ending Balance: $122,000.00", H2),
        Spacer(1, 6),
        styled_table([
            ["Date", "Description", "Debit", "Credit", "Balance"],
            ["10/31/2026", "NORTHSTAR BIOTECH PAYROLL PPD", "", "$7,620.00", "$126,020.00"],
            ["11/01/2026", "SEATTLE APARTMENTS RENT", "-$2,450.00", "", "$123,570.00"],
            ["11/15/2026", "ACH TOYOTA FINANCIAL SERVICES", "-$390.00", "", "$123,180.00"],
            ["11/30/2026", "NORTHSTAR BIOTECH PAYROLL PPD", "", "$7,620.00", "$130,800.00"],
            ["11/30/2026", "CREDIT CARD & LIVING EXPENSES", "-$8,800.00", "", "$122,000.00"],
        ], [0.95*inch, 2.85*inch, 0.95*inch, 0.95*inch, 1.3*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "04_Purchase_Agreement_and_Title.pdf"), [
        header_banner("WASHINGTON RESIDENTIAL PURCHASE AGREEMENT", "PRELIMINARY TITLE COMMITMENT"),
        Spacer(1, 10),
        styled_table([
            ["Contract Term", "Detail"],
            ["Buyer", "Elena Rostova"],
            ["Property Address", "410 Lakeview Dr, Seattle, WA 98109"],
            ["Purchase Price", "$475,000.00"],
            ["Appraised Value", "$480,000.00"],
            ["Title Vesting", "Elena Rostova — Fee Simple (Clear Title)"],
        ], [2.6*inch, 4.4*inch]),
    ]))
    return created

# ==============================================================================
# SCENARIO D: Devon Sterling (Tier 3 Multi-Entity K-1) — 4 separate PDFs
# ==============================================================================
def generate_scenario_d(out_dir):
    d = os.path.join(out_dir, "file_d_tier3_k1_escalation")
    created = []

    created.append(build_pdf(os.path.join(d, "01_Form_1003_URLA.pdf"), [
        header_banner("UNIFORM RESIDENTIAL LOAN APPLICATION", "FANNIE MAE FORM 1003 / FREDDIE MAC FORM 65"),
        Spacer(1, 10),
        Paragraph("Section 1: Borrower & Loan Information — Application #LN-2026-0004D", H1),
        styled_table([
            ["Field", "Value", "Field", "Value"],
            ["Borrower Name", "Devon Sterling", "Social Security Number", "XXX-XX-0004"],
            ["Employment Status", "Self-Employed (>=25% Ownership)", "Entities Owned", "Sterling Holdings Corp; Sterling Venture Partners LP"],
            ["Loan Amount", "$920,000.00", "Purchase Price", "$1,250,000.00"],
            ["Loan Type", "Jumbo 30-Year Fixed", "LTV", "73.60%"],
            ["Stated Monthly Income", "$31,500.00", "Subject Property", "88 Harbor View Rd, Greenwich, CT 06830"],
        ], [1.7*inch, 1.8*inch, 1.7*inch, 1.8*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "02_2025_Schedule_K1_Form_1120S_Sterling_Holdings.pdf"), [
        header_banner("SCHEDULE K-1 (FORM 1120-S) — 2025", "SHAREHOLDER'S SHARE OF INCOME, DEDUCTIONS, CREDITS"),
        Spacer(1, 10),
        Paragraph("Part I: Corporation Information — Sterling Holdings Corp (EIN: 06-8841201)", H2),
        Paragraph("Part II: Shareholder Information — Devon Sterling | Ownership Percentage: 60.00%", BODY),
        Spacer(1, 8),
        styled_table([
            ["Box", "Description", "Amount"],
            ["1", "Ordinary business income (loss)", "$284,500.00"],
            ["2", "Net rental real estate income (loss)", "$0.00"],
            ["16 (Code D)", "Property distributions", "$140,000.00"],
            ["17 (Code V)", "Section 199A QBI / M-2 Shareholder Basis Adjustments", "Statement Attached"],
        ], [1.2*inch, 3.8*inch, 2.0*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "03_2025_Schedule_K1_Form_1065_Sterling_Ventures.pdf"), [
        header_banner("SCHEDULE K-1 (FORM 1065) — 2025", "PARTNER'S SHARE OF INCOME, DEDUCTIONS, CREDITS"),
        Spacer(1, 10),
        Paragraph("Part I: Partnership Information — Sterling Venture Partners LP (EIN: 06-9910334)", H2),
        Paragraph("Part II: Partner Information — Devon Sterling (General Partner) | Profit: 45% | Loss: 45% | Capital: 45%", BODY),
        Spacer(1, 8),
        styled_table([
            ["Box", "Description", "Amount"],
            ["1", "Ordinary business income (loss)", "-$38,200.00"],
            ["4a", "Guaranteed payments for services", "$95,000.00"],
            ["19 (Code A)", "Cash and marketable securities distributions", "$62,000.00"],
            ["20", "Other partner capital account & debt basis items", "Statement Attached"],
        ], [1.2*inch, 3.8*inch, 2.0*inch]),
    ]))

    created.append(build_pdf(os.path.join(d, "04_Business_Bank_Statement_Nov2026.pdf"), [
        header_banner("HARBOR COMMERCIAL BANK", "COMMERCIAL OPERATING ACCOUNT | NOV 2026"),
        Spacer(1, 10),
        Paragraph("Account Holder: Sterling Holdings Corp | Account: XXXX-9012 | Ending Balance: $412,850.00", BODY),
        Spacer(1, 8),
        styled_table([
            ["Date", "Description", "Debit", "Credit", "Balance"],
            ["11/03/2026", "CLIENT RETAINER WIRE — NORTHEAST LOGISTICS", "", "$68,000.00", "$435,850.00"],
            ["11/15/2026", "SHAREHOLDER DISTRIBUTION — D. STERLING", "-$15,000.00", "", "$420,850.00"],
            ["11/24/2026", "INTERCOMPANY TRANSFER — STERLING VENTURES LP", "-$8,000.00", "", "$412,850.00"],
        ], [0.95*inch, 2.85*inch, 0.95*inch, 0.95*inch, 1.3*inch]),
    ]))
    return created

if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    out = os.environ.get("FIXTURES_OUT_DIR", base)
    all_files = (
        generate_scenario_a(out)
        + generate_scenario_b(out)
        + generate_scenario_c(out)
        + generate_scenario_d(out)
    )
    print(f"Generated {len(all_files)} realistic PDFs:")
    for p in all_files:
        print(f"  {os.path.relpath(p, out)} ({os.path.getsize(p):,} bytes)")
