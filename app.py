import calendar
import math
import os
import secrets
from datetime import date, datetime

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from database.db import (  # noqa: F401
    CATEGORIES,
    create_expense,
    create_user,
    delete_expense as remove_expense,
    get_db,
    get_expense,
    init_db,
    seed_db,
    update_expense,
    verify_user,
)
from database.queries import (
    get_category_breakdown,
    get_recent_transactions,
    get_summary_stats,
    get_user_by_id,
)

app = Flask(__name__)
# Without SECRET_KEY set, a restart signs everyone out.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

with app.app_context():
    init_db()
    seed_db()


# ------------------------------------------------------------------ #
# Date filter                                                         #
# ------------------------------------------------------------------ #


def parse_date(value):
    """Return value as a YYYY-MM-DD string, or None if it is not a date."""
    try:
        # isoformat() pads "2026-1-5", which would compare wrongly as text.
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def read_date_range(args):
    """Return (date_from, date_to), or (None, None) for all time."""
    date_from = parse_date(args.get("date_from", ""))
    date_to = parse_date(args.get("date_to", ""))
    if date_from is None or date_to is None:
        return None, None
    if date_from > date_to:
        flash("Start date must be before end date.")
        return None, None
    return date_from, date_to


def months_before(day, months):
    """Return the same day some months earlier, or that month's last day."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def build_presets(today, date_from, date_to):
    """Return the quick ranges, marking the one that is applied."""
    end = today.isoformat()
    last_day = calendar.monthrange(today.year, today.month)[1]
    month_start = today.replace(day=1).isoformat()
    month_end = today.replace(day=last_day).isoformat()
    ranges = [
        ("This Month", month_start, month_end),
        ("Last 3 Months", months_before(today, 3).isoformat(), end),
        ("Last 6 Months", months_before(today, 6).isoformat(), end),
        ("All Time", None, None),
    ]
    return [
        {
            "label": label,
            "date_from": start,
            "date_to": stop,
            "active": (start, stop) == (date_from, date_to),
        }
        for label, start, stop in ranges
    ]


# ------------------------------------------------------------------ #
# Expense form                                                        #
# ------------------------------------------------------------------ #


def read_expense_form(form, today):
    """Return (values, None) for a valid expense, or (None, error message)."""
    amount_error = "Enter an amount from 0.01 to 10,000,000."
    try:
        amount = float(form["amount"])
    except ValueError:
        return None, amount_error
    # float() also accepts "nan" and "inf".
    if not math.isfinite(amount):
        return None, amount_error
    amount = round(amount, 2)
    if not 0.01 <= amount <= 10_000_000:
        return None, amount_error

    if form["category"] not in CATEGORIES:
        return None, "Choose a category."

    day = parse_date(form["date"])
    if day is None or day > today:
        return None, "Enter a valid date that is not in the future."

    if len(form["description"]) > 200:
        return None, "Description must be 200 characters or fewer."

    values = {
        "amount": amount,
        "category": form["category"],
        "date": day,
        "description": form["description"] or None,
    }
    return values, None


# ------------------------------------------------------------------ #
# Routes                                                              #
# ------------------------------------------------------------------ #


@app.after_request
def no_store_private_pages(response):
    # Makes the Back button ask the server again instead of showing a saved
    # copy of a sign-in form or of a signed-out user's profile.
    private = ("login", "register", "profile", "analytics")
    if request.endpoint in private + ("add_expense", "edit_expense"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("profile"))

    if request.method == "GET":
        return render_template("register.html")

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not name or not email or not password or not confirm_password:
        error = "All fields are required."
    elif len(password) < 8:
        error = "Password must be at least 8 characters."
    elif password != confirm_password:
        error = "Passwords do not match."
    elif create_user(name, email, password) is None:
        error = "An account with that email already exists."
    else:
        return redirect(url_for("login", registered=1))

    return render_template("register.html", error=error, name=name, email=email)


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("profile"))

    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    user = verify_user(email, password)

    if user is None:
        return render_template(
            "login.html", error="Incorrect email or password.", email=email
        )

    session.clear()
    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    return redirect(url_for("profile"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing"))


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


@app.route("/profile")
def profile():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    user = get_user_by_id(session["user_id"])
    if user is None:
        # Clearing first stops /login sending the visitor straight back here.
        session.clear()
        return redirect(url_for("login"))

    date_from, date_to = read_date_range(request.args)
    period = {"date_from": date_from, "date_to": date_to}
    presets = build_presets(date.today(), date_from, date_to)

    transactions = get_recent_transactions(session["user_id"], **period)
    stats = get_summary_stats(session["user_id"], **period)
    categories = get_category_breakdown(session["user_id"], **period)

    return render_template(
        "profile.html",
        user=user,
        stats=stats,
        transactions=transactions,
        categories=categories,
        presets=presets,
        date_from=date_from,
        date_to=date_to,
    )


@app.route("/analytics")
def analytics():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    if get_user_by_id(session["user_id"]) is None:
        session.clear()
        return redirect(url_for("login"))

    return render_template("analytics.html")


@app.route("/expenses/add", methods=["GET", "POST"])
def add_expense():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    if get_user_by_id(session["user_id"]) is None:
        session.clear()
        return redirect(url_for("login"))

    today = date.today().isoformat()
    form = {"date": today}
    error = None

    if request.method == "POST":
        fields = ("amount", "category", "date", "description")
        form = {name: request.form.get(name, "").strip() for name in fields}
        values, error = read_expense_form(form, today)
        if error is None:
            create_expense(session["user_id"], **values)
            flash("Expense added.", "success")
            return redirect(url_for("profile"))

    return render_template(
        "add_expense.html",
        categories=CATEGORIES,
        today=today,
        form=form,
        error=error,
    )


@app.route("/expenses/<int:id>/edit", methods=["GET", "POST"])
def edit_expense(id):
    if not session.get("user_id"):
        return redirect(url_for("login"))

    if get_user_by_id(session["user_id"]) is None:
        session.clear()
        return redirect(url_for("login"))

    # Someone else's expense looks the same as a missing one.
    expense = get_expense(id, session["user_id"])
    if expense is None:
        abort(404)

    today = date.today().isoformat()
    form = {
        "amount": f"{expense['amount']:.2f}",
        "category": expense["category"],
        "date": expense["date"],
        "description": expense["description"] or "",
    }
    error = None

    if request.method == "POST":
        fields = ("amount", "category", "date", "description")
        form = {name: request.form.get(name, "").strip() for name in fields}
        values, error = read_expense_form(form, today)
        if error is None:
            update_expense(id, session["user_id"], **values)
            flash("Expense updated.", "success")
            return redirect(url_for("profile"))

    return render_template(
        "edit_expense.html",
        expense_id=id,
        categories=CATEGORIES,
        today=today,
        form=form,
        error=error,
    )


@app.route("/expenses/<int:id>/delete", methods=["POST"])
def delete_expense(id):
    if not session.get("user_id"):
        return redirect(url_for("login"))

    if get_user_by_id(session["user_id"]) is None:
        session.clear()
        return redirect(url_for("login"))

    # Someone else's expense looks the same as a missing one.
    if get_expense(id, session["user_id"]) is None:
        abort(404)

    remove_expense(id, session["user_id"])
    flash("Expense deleted.", "success")
    return redirect(url_for("profile"))


if __name__ == "__main__":
    # Debug mode can run code from the browser, so it is off unless asked for.
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=5001)
