"""Tax2627 - employee income-tax lookup (Flask version of the Kivy app).

Environment variables
    APP_PASSWORD   required  password for the login page
    SECRET_KEY     required in production: long random string that signs the
                   session cookie (without it every gunicorn worker invents its
                   own key and logins keep breaking)
    COOKIE_SECURE  set to 1 when the site is served over HTTPS
    DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME   see connection.py
"""
import hmac
import os
import math
import re
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import pymysql


from flask import (Flask, abort, redirect, render_template, request,
                   send_file, session, url_for)

from pdf_report import make_pdf
from connection import get_connection


APP_PASSWORD = "Tax2627"
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
a = 5+7


# ---------------------------------------------------------------- tax rules
STANDARD_DEDUCTION = 75000
SLABS = [  # (upper limit of slab, rate in %)
    (400000, 0), (800000, 5), (1200000, 10), (1600000, 15),
    (2000000, 20), (2400000, 25), (None, 30),
]
REBATE_MAX_TAX = 60000          # rebate u/s 87A applies if tax <= this ...
REBATE_INCOME_LIMIT = 1200000   # ... and taxable income <= this
RELIEF_UPPER = 1270500          # marginal relief applies up to this income
CESS_PERCENT = 4

# tax_summary columns copied from the employee's row in `tax`
SUMMARY_FROM_TAX = ["kendra", "shalarth_id", "name", "school", "designation",
                    "gpf_no", "pran_no", "pan_no", "adhar_no", "mobile", "email"]
# tax_summary columns computed here (keys of compute()'s result)
SUMMARY_CALC = ["total_pay", "dividend", "interest", "family_pension",
                "other_income", "gross", "less_stand_ded", "less_nps",
                "total_taxable", "tax_on_total_income", "rebate",
                "tax_after_rebate", "cess", "total_tax", "tds", "tax_payable",
                "tds_jan", "tds_feb"]


def to_int(value):
    """Whole-number value from an int, Decimal, '123.00', None ... (else 0)."""
    try:
        return int(Decimal(str(value or 0)))
    except (InvalidOperation, ValueError):
        return 0


def slab_tax(income):
    tax, lower = 0, 0
    for upper, rate in SLABS:
        if income <= lower:
            break
        top = income if upper is None else min(income, upper)
        tax += (top - lower) * rate // 100
        lower = upper
    return tax


def compute(total_pay, total_nps, salary_tds, dividend, interest, family_pension,
            medical=0, medical_tds=0):
    total_with_medical = total_pay + medical          # Total pay + sanction amount
    total_tds = salary_tds + medical_tds              # salary TDS + medical TDS
    other_income = dividend + interest + family_pension
    gross = total_with_medical + other_income
    taxable = max(0, gross - STANDARD_DEDUCTION - total_nps)
    tax = slab_tax(taxable)
    rebate = 0 if (tax > REBATE_MAX_TAX or taxable > REBATE_INCOME_LIMIT) else tax
    if REBATE_INCOME_LIMIT < taxable <= RELIEF_UPPER:
        relief = tax - (taxable - REBATE_INCOME_LIMIT)
    else:
        relief = 0
    after_rebate = tax - rebate - relief
    cess = after_rebate * CESS_PERCENT // 100
    total_tax = after_rebate + cess
    payable = total_tax - total_tds
    #installment = (payable // 200) * 100 if payable > 0 else 0   # half, rounded down to 100
    installment = math.ceil(payable / 200) * 100 if payable > 0 else 0
    return {
        "total_pay": total_pay,
        "medical": medical, "medical_tds": medical_tds,
        "total_with_medical": total_with_medical,
        "dividend": dividend, "interest": interest,
        "family_pension": family_pension, "other_income": other_income,
        "gross": gross, "less_stand_ded": STANDARD_DEDUCTION,
        "less_nps": total_nps, "total_taxable": taxable,
        "tax_on_total_income": tax, "rebate": rebate, "marginal_relief": relief,
        "tax_after_rebate": after_rebate, "cess": cess, "total_tax": total_tax,
        "salary_tds": salary_tds, "tds": total_tds, "tax_payable": payable,
        "tds_jan": installment, "tds_feb": installment,
    }


# ----------------------------------------------------------------- database
def build_report(conn, pan, overrides=None):
    """Load the employee, compute the tax, store the summary row.
    `overrides` = {'dividend':..,'interest':..,'family_pension':..} from the
    form; otherwise the saved values are used. Returns None if PAN not found."""
    with conn.cursor(pymysql.cursors.DictCursor) as cur:
        cur.execute("SELECT * FROM tax WHERE UPPER(pan_no) = %s ORDER BY id", (pan,))
        rows = cur.fetchall()
        if not rows:
            return None
        cur.execute("SELECT dividend, interest, family_pension FROM tax_summary "
                    "WHERE UPPER(pan_no) = %s LIMIT 1", (pan,))
        saved = cur.fetchone() or {}
        # totals of sanction_amount and tds from the medical table for this PAN
        cur.execute("SELECT COALESCE(SUM(sanction_amount), 0) AS sanction_amount, "
                    "COALESCE(SUM(tds), 0) AS tds "
                    "FROM medical WHERE UPPER(pan) = %s", (pan,))
        med = cur.fetchone() or {}

    other = overrides if overrides is not None else saved
    months = [{
        "kendra": r.get("kendra"), "month": r.get("month"),
        "total_pay": to_int(r.get("total_pay")), "hra": to_int(r.get("hra")),
        "nps": to_int(r.get("nps_empr_cont")),
        "income_tax": to_int(r.get("income_tax")),
    } for r in rows]
    totals = {k: sum(m[k] for m in months)
              for k in ("total_pay", "hra", "nps", "income_tax")}
    calc = compute(totals["total_pay"], totals["nps"], totals["income_tax"],
                   to_int(other.get("dividend")), to_int(other.get("interest")),
                   to_int(other.get("family_pension")),
                   to_int(med.get("sanction_amount")), to_int(med.get("tds")))

    save_summary(conn, rows[0], calc)
    return {"employee": rows[0], "months": months, "totals": totals, "calc": calc}


def save_summary(conn, first_row, calc):
    """Replace the tax_summary row. Delete + insert share ONE transaction, so
    a failure in between can never leave the employee without a summary."""
    cols = SUMMARY_FROM_TAX + SUMMARY_CALC
    values = ([first_row.get(c) for c in SUMMARY_FROM_TAX]
              + [calc[c] for c in SUMMARY_CALC])
    sql = (f"INSERT INTO tax_summary ({', '.join(cols)}) "
           f"VALUES ({', '.join(['%s'] * len(cols))})")
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("DELETE FROM tax_summary WHERE UPPER(pan_no) = UPPER(%s)",
                        (first_row["pan_no"],))
            cur.execute(sql, values)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ------------------------------------------------------------------ helpers
def clean_pan(raw):
    pan = (raw or "").strip().upper()
    return pan if re.fullmatch(r"[A-Z0-9]{1,20}", pan) else ""


def parse_amount(raw):
    raw = (raw or "").strip()
    if raw == "":
        return 0
    if not re.fullmatch(r"\d{1,12}", raw):
        raise ValueError(raw)
    return int(raw)


@app.template_filter("inr")
def inr(value):
    """12345678 -> 1,23,45,678 (Indian digit grouping)."""
    n = int(value)
    sign, s = ("-" if n < 0 else ""), str(abs(n))
    if len(s) > 3:
        head, tail, parts = s[:-3], s[-3:], []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return sign + s


def render(pan="", report=None, message=None, kind="error"):
    return render_template("index.html", pan=pan, report=report,
                           message=message, kind=kind)


def lookup(pan, overrides=None, notice=None):
    if not pan:
        return render(message="Enter a valid PAN number.")
    conn = None
    try:
        conn = get_connection()
        report = build_report(conn, pan, overrides)
    except pymysql.MySQLError:
        app.logger.exception("Database error")
        return render(pan, message="Could not complete the request. "
                                   "Please try again in a moment.")
    finally:
        if conn:
            conn.close()
    if report is None:
        return render(pan, message="Employee not found.")
    return render(pan, report, notice, "ok")


# ----------------------------------------------------------------- security
@app.before_request
def guard():
    if request.endpoint == "static":
        return None
    if request.endpoint != "login" and not session.get("auth"):
        return redirect(url_for("login"))
    if request.method == "POST":
        sent = request.form.get("csrf", "").encode()
        if not hmac.compare_digest(session.get("csrf", "").encode(), sent):
            abort(400)
    return None


@app.context_processor
def inject_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf_token": session["csrf"]}


@app.after_request
def headers(resp):
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store"   # pages hold personal data
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


# ------------------------------------------------------------------- routes
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        given = request.form.get("password", "").encode()
        if hmac.compare_digest(given, APP_PASSWORD.encode()):
            session.clear()
            session["auth"] = True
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
    return render()


@app.post("/search")
def search():
    return lookup(clean_pan(request.form.get("pan")))


@app.post("/update")
def update():
    pan = clean_pan(request.form.get("pan"))
    try:
        overrides = {k: parse_amount(request.form.get(k))
                     for k in ("dividend", "interest", "family_pension")}
    except ValueError:
        return lookup(pan)          # shows saved values; user can retry
    return lookup(pan, overrides, "Saved.")

@app.post("/pdf")
def pdf():
    pan = clean_pan(request.form.get("pan"))
    if not pan:
        return render(message="Enter a valid PAN number.")
    conn = None
    try:
        conn = get_connection()
        report = build_report(conn, pan)     # uses the saved values
    except pymysql.MySQLError:
        app.logger.exception("Database error")
        return render(pan, message="Could not create the PDF. Please try again.")
    finally:
        if conn:
            conn.close()
    if report is None:
        return render(pan, message="Employee not found.")
    return send_file(make_pdf(report, inr), mimetype="application/pdf",
                     as_attachment=True, download_name=f"Income_Tax_Statement_{pan}.pdf")

@app.errorhandler(400)
def bad_request(error):
    print("400 ERROR:", error)
    print("URL:", request.url)
    print("METHOD:", request.method)
    print("FORM DATA:", request.form)

    return "Bad Request - Please check server logs.", 400

if __name__ == "__main__":
    app.run(debug=False)
