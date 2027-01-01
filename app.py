"""Tax2627 - employee income-tax lookup (Flask).

Database assumptions:
- `tax` contains one row per employee/month and has `shalarth_id`, `pan_no`,
  `total_pay`, `hra`, `nps_empr_cont`, `income_tax`, `month`, etc.
- `medical` has a `pan` column, as in the previous application.
- `tax_summary` has the columns listed in SUMMARY_FROM_TAX and SUMMARY_CALC.
- connection.get_connection() returns a PyMySQL connection.
"""

import hmac
import math
import os
import re
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import pymysql
from pymysql.cursors import DictCursor
from flask import (
    Flask, abort, redirect, render_template, request,
    send_file, session, url_for
)

from connection import get_connection
from pdf_report import make_pdf


# ------------------------------------------------------------------ settings
APP_PASSWORD = os.environ.get("APP_PASSWORD", "Tax-2627")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)


# ---------------------------------------------------------------- tax rules
STANDARD_DEDUCTION = 75000
SLABS = [
    (400000, 0),
    (800000, 5),
    (1200000, 10),
    (1600000, 15),
    (2000000, 20),
    (2400000, 25),
    (None, 30),
]
REBATE_MAX_TAX = 60000
REBATE_INCOME_LIMIT = 1200000
RELIEF_UPPER = 1270500
CESS_PERCENT = 4

SUMMARY_FROM_TAX = [
    "kendra", "shalarth_id", "name", "school", "designation",
    "gpf_no", "pran_no", "pan_no", "adhar_no", "mobile", "email",
]
SUMMARY_CALC = [
    "total_pay", "dividend", "interest", "family_pension",
    "other_income", "gross", "less_stand_ded", "less_nps",
    "total_taxable", "tax_on_total_income", "rebate",
    "tax_after_rebate", "cess", "total_tax", "tds", "tax_payable",
    "tds_jan", "tds_feb",
]


# ---------------------------------------------------------------- utilities
def to_int(value):
    """Convert an int, Decimal, numeric string or None to a whole number."""
    try:
        return int(Decimal(str(value or 0)))
    except (InvalidOperation, ValueError, TypeError):
        return 0


def clean_shalarth_id(raw):
    """Normalize and validate the Shalarth ID entered by the user."""
    value = (raw or "").strip().upper()
    # Permit letters, digits, hyphen and slash; adjust if your IDs use other characters.
    return value if re.fullmatch(r"[A-Z0-9/-]{1,30}", value) else ""


def parse_amount(raw):
    raw = (raw or "").strip()
    if not raw:
        return 0
    if not re.fullmatch(r"\d{1,12}", raw):
        raise ValueError("Enter a valid whole-number amount.")
    return int(raw)


def slab_tax(income):
    tax = 0
    lower = 0

    for upper, rate in SLABS:
        if income <= lower:
            break
        top = income if upper is None else min(income, upper)
        tax += (top - lower) * rate // 100
        if upper is None:
            break
        lower = upper

    return tax


def compute(
    total_pay, total_nps, salary_tds, dividend, interest,
    family_pension, medical=0, medical_tds=0
):
    total_with_medical = total_pay + medical
    total_tds = salary_tds + medical_tds
    other_income = dividend + interest + family_pension
    gross = total_with_medical + other_income
    taxable = max(0, gross - STANDARD_DEDUCTION - total_nps)

    tax = slab_tax(taxable)
    rebate = (
        0
        if tax > REBATE_MAX_TAX or taxable > REBATE_INCOME_LIMIT
        else tax
    )

    if REBATE_INCOME_LIMIT < taxable <= RELIEF_UPPER:
        relief = max(0, tax - (taxable - REBATE_INCOME_LIMIT))
    else:
        relief = 0

    after_rebate = max(0, tax - rebate - relief)
    cess = after_rebate * CESS_PERCENT // 100
    total_tax = after_rebate + cess
    payable = total_tax - total_tds
    installment = math.ceil(payable / 200) * 100 if payable > 0 else 0

    return {
        "total_pay": total_pay,
        "medical": medical,
        "medical_tds": medical_tds,
        "total_with_medical": total_with_medical,
        "dividend": dividend,
        "interest": interest,
        "family_pension": family_pension,
        "other_income": other_income,
        "gross": gross,
        "less_stand_ded": STANDARD_DEDUCTION,
        "less_nps": total_nps,
        "total_taxable": taxable,
        "tax_on_total_income": tax,
        "rebate": rebate,
        "marginal_relief": relief,
        "tax_after_rebate": after_rebate,
        "cess": cess,
        "total_tax": total_tax,
        "salary_tds": salary_tds,
        "tds": total_tds,
        "tax_payable": payable,
        "tds_jan": installment,
        "tds_feb": installment,
    }


# ---------------------------------------------------------------- database
def build_report(conn, shalarth_id, overrides=None):
    """Build a report using Shalarth ID as the employee lookup key.

    The medical table in the previous app was linked by PAN, so its query
    continues to use the PAN belonging to the matched employee.
    """
    with conn.cursor(DictCursor) as cur:
        cur.execute(
            """
            SELECT *
            FROM tax
            WHERE UPPER(TRIM(shalarth_id)) = %s
            ORDER BY id
            """,
            (shalarth_id.upper(),),
        )
        rows = cur.fetchall()

        if not rows:
            return None

        employee_pan = (rows[0].get("pan_no") or "").strip().upper()

        saved = {}
        if employee_pan:
            cur.execute(
                """
                SELECT dividend, interest, family_pension
                FROM tax_summary
                WHERE UPPER(pan_no) = %s
                LIMIT 1
                """,
                (employee_pan,),
            )
            saved = cur.fetchone() or {}

            cur.execute(
                """
                SELECT
                    COALESCE(SUM(sanction_amount), 0) AS sanction_amount,
                    COALESCE(SUM(tds), 0) AS tds
                FROM medical
                WHERE UPPER(pan) = %s
                """,
                (employee_pan,),
            )
            medical = cur.fetchone() or {}
        else:
            medical = {}

    other = overrides if overrides is not None else saved

    months = [
        {
            "kendra": row.get("kendra"),
            "month": row.get("month"),
            "total_pay": to_int(row.get("total_pay")),
            "hra": to_int(row.get("hra")),
            "nps": to_int(row.get("nps_empr_cont")),
            "income_tax": to_int(row.get("income_tax")),
        }
        for row in rows
    ]

    totals = {
        key: sum(month[key] for month in months)
        for key in ("total_pay", "hra", "nps", "income_tax")
    }

    calc = compute(
        totals["total_pay"],
        totals["nps"],
        totals["income_tax"],
        to_int(other.get("dividend")),
        to_int(other.get("interest")),
        to_int(other.get("family_pension")),
        to_int(medical.get("sanction_amount")),
        to_int(medical.get("tds")),
    )

    save_summary(conn, rows[0], calc)
    return {
        "employee": rows[0],
        "months": months,
        "totals": totals,
        "calc": calc,
    }


def save_summary(conn, first_row, calc):
    """Save or replace the employee's tax_summary row."""
    columns = SUMMARY_FROM_TAX + SUMMARY_CALC
    values = [first_row.get(column) for column in SUMMARY_FROM_TAX]
    values += [calc[column] for column in SUMMARY_CALC]

    sql = (
        f"INSERT INTO tax_summary ({', '.join(columns)}) "
        f"VALUES ({', '.join(['%s'] * len(columns))})"
    )

    employee_pan = (first_row.get("pan_no") or "").strip()

    try:
        with conn.cursor() as cur:
            if employee_pan:
                cur.execute(
                    "DELETE FROM tax_summary WHERE UPPER(pan_no) = UPPER(%s)",
                    (employee_pan,),
                )
            else:
                cur.execute(
                    "DELETE FROM tax_summary WHERE UPPER(shalarth_id) = UPPER(%s)",
                    (first_row.get("shalarth_id") or "",),
                )
            cur.execute(sql, values)

        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ---------------------------------------------------------------- formatting
@app.template_filter("inr")
def inr(value):
    """Format an integer using Indian digit grouping."""
    number = to_int(value)
    sign = "-" if number < 0 else ""
    digits = str(abs(number))

    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])

    return sign + digits


def render_page(shalarth_id="", report=None, message=None, kind="error"):
    return render_template(
        "index.html",
        shalarth_id=shalarth_id,
        report=report,
        message=message,
        kind=kind,
    )


def lookup(shalarth_id, overrides=None, notice=None):
    if not shalarth_id:
        return render_page(message="Enter a valid Shalarth ID.")

    conn = None
    try:
        conn = get_connection()
        report = build_report(conn, shalarth_id, overrides)
    except pymysql.MySQLError:
        app.logger.exception("Database error while looking up Shalarth ID")
        return render_page(
            shalarth_id,
            message="Could not complete the request. Please try again.",
        )
    finally:
        if conn:
            conn.close()

    if report is None:
        return render_page(
            shalarth_id,
            message="Employee not found for this Shalarth ID.",
        )

    return render_page(shalarth_id, report, notice, "ok")


# ---------------------------------------------------------------- security
@app.before_request
def guard():
    if request.endpoint == "static":
        return None

    if request.endpoint != "login" and not session.get("auth"):
        return redirect(url_for("login"))

    if request.method == "POST":
        sent = request.form.get("csrf", "").encode()
        expected = session.get("csrf", "").encode()
        if not expected or not hmac.compare_digest(expected, sent):
            abort(400)

    return None


@app.context_processor
def inject_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf_token": session["csrf"]}


@app.after_request
def add_security_headers(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


# ---------------------------------------------------------------- routes
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None

    if request.method == "POST":
        given = request.form.get("password", "").encode()
        if hmac.compare_digest(given, APP_PASSWORD.encode()):
            session.clear()
            session["auth"] = True
            session["csrf"] = secrets.token_hex(16)
            session.permanent = True
            return redirect(url_for("index"))
        error = "Wrong password."

    return render_template("login.html", error=error)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
def index():
    return render_page()


@app.post("/search")
def search():
    shalarth_id = clean_shalarth_id(request.form.get("shalarth_id"))
    return lookup(shalarth_id)


@app.post("/update")
def update():
    shalarth_id = clean_shalarth_id(request.form.get("shalarth_id"))

    try:
        overrides = {
            key: parse_amount(request.form.get(key))
            for key in ("dividend", "interest", "family_pension")
        }
    except ValueError:
        return lookup(shalarth_id, notice="Enter valid whole-number amounts.")

    return lookup(shalarth_id, overrides, "Saved and updated.")


@app.post("/pdf")
def pdf():
    shalarth_id = clean_shalarth_id(request.form.get("shalarth_id"))
    if not shalarth_id:
        return render_page(message="Enter a valid Shalarth ID.")

    conn = None
    try:
        conn = get_connection()
        report = build_report(conn, shalarth_id)
    except pymysql.MySQLError:
        app.logger.exception("Database error while creating PDF")
        return render_page(
            shalarth_id,
            message="Could not create the PDF. Please try again.",
        )
    finally:
        if conn:
            conn.close()

    if report is None:
        return render_page(
            shalarth_id,
            message="Employee not found for this Shalarth ID.",
        )

    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", shalarth_id)
    return send_file(
        make_pdf(report, inr),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Income_Tax_Statement_{safe_id}.pdf",
    )


@app.errorhandler(400)
def bad_request(error):
    return "Bad Request - Please refresh the page and try again.", 400


if __name__ == "__main__":
    app.run(debug=False)
