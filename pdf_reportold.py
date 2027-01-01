"""Build the tax report PDF from the dict returned by build_report()."""
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

EMPLOYEE = [("Name", "name"), ("PAN", "pan_no"), ("Shalarth ID", "shalarth_id"),
            ("School", "school"), ("Kendra", "kendra"),
            ("Designation", "designation"), ("GPF No", "gpf_no"),
            ("PRAN No", "pran_no"), ("Mobile", "mobile"), ("Email", "email")]

CALC = [("Total pay", "total_pay"), ("Medical sanction amount", "medical"),
        ("Total pay with medical", "total_with_medical"),
        ("Dividend", "dividend"), ("Interest", "interest"),
        ("Family pension", "family_pension"), ("Other income", "other_income"),
        ("Gross income", "gross"),
        ("Less: standard deduction", "less_stand_ded"),
        ("Less: NPS", "less_nps"), ("Total taxable income", "total_taxable"),
        ("Tax on total income", "tax_on_total_income"), ("Rebate", "rebate"),
        ("Marginal relief", "marginal_relief"),
        ("Tax after rebate", "tax_after_rebate"), ("Cess (4%)", "cess"),
        ("Total tax", "total_tax"), ("Salary TDS", "salary_tds"),
        ("Medical TDS", "medical_tds"), ("Total TDS", "tds"),
        ("Tax payable", "tax_payable"), ("TDS January", "tds_jan"),
        ("TDS February", "tds_feb")]

GRID = [("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "TOP")]
HEAD = [("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]

def mask_value(value):
    if not value:
        return ""

    value = str(value)

    if len(value) <= 4:
        return value

    return value[:2] + "XXXXXX" + value[-2:]
def make_pdf(report, money):
    """report: result of build_report(); money: the inr formatter."""
    # Continue with your existing PDF table code
    styles = getSampleStyleSheet()
    emp, totals, calc = report["employee"], report["totals"], report["calc"]

    def text(value):
        return Paragraph(escape(str("" if value is None else value)),
                         styles["BodyText"])

    def table(rows, widths, extra=()):
        t = Table(rows, colWidths=widths, repeatRows=1 if extra else 0)
        t.setStyle(TableStyle(GRID + list(extra)))
        return t

    months = [["Kendra", "Month", "Total pay", "HRA", "NPS", "Income tax"]]
    for m in report["months"]:
        months.append([text(m["kendra"]), text(m["month"])]
                      + [money(m[k]) for k in
                         ("total_pay", "hra", "nps", "income_tax")])
    months.append(["", "Total"] + [money(totals[k]) for k in
                                   ("total_pay", "hra", "nps", "income_tax")])

    story = [
        Paragraph("Income Tax Statement", styles["Title"]),
        table([[label, text(emp.get(key))] for label, key in EMPLOYEE],
              [120, 400]),
        Spacer(1, 12),
        table(months, [110, 90, 85, 75, 75, 85],
              HEAD + [("ALIGN", (2, 1), (-1, -1), "RIGHT"),
                      ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")]),
        Spacer(1, 12),
        table([["Particulars", "Amount (Rs.)"]]
              + [[label, money(calc[key])] for label, key in CALC],
              [340, 180], HEAD + [("ALIGN", (1, 1), (1, -1), "RIGHT")]),
    ]

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=36, rightMargin=36,
                      topMargin=36, bottomMargin=36,
                      title=str(emp.get("pan_no") or "")).build(story)
    buffer.seek(0)
    return buffer
