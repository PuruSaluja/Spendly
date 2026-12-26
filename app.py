import os
import secrets

from flask import Flask, redirect, render_template, request, session, url_for

from database.db import (  # noqa: F401
    create_user,
    get_db,
    init_db,
    seed_db,
    verify_user,
)

app = Flask(__name__)
# Without SECRET_KEY set, a restart signs everyone out.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

with app.app_context():
    init_db()
    seed_db()


# ------------------------------------------------------------------ #
# Routes                                                              #
# ------------------------------------------------------------------ #

@app.after_request
def no_store_private_pages(response):
    # Makes the Back button ask the server again instead of showing a saved
    # copy of a sign-in form or of a signed-out user's profile.
    if request.endpoint in ("login", "register", "profile"):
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


# ------------------------------------------------------------------ #
# Placeholder routes                  #
# ------------------------------------------------------------------ #

@app.route("/profile")
def profile():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    # Sample data for the page design; not read from the database yet.
    user = {
        "initials": "DU",
        "name": "Demo User",
        "email": "demo@spendly.com",
        "member_since": "December 2026",
    }
    stats = {"total_spent": 5920.00, "transaction_count": 6, "top_category": "Shopping"}
    transactions = [
        {"date": "22 Dec 2026", "description": "Grocery run", "category": "Food", "amount": 850.00},
        {"date": "18 Dec 2026", "description": "Electricity bill", "category": "Bills", "amount": 1450.00},
        {"date": "15 Dec 2026", "description": "Metro card recharge", "category": "Transport", "amount": 500.00},
        {"date": "11 Dec 2026", "description": "Pharmacy", "category": "Health", "amount": 320.00},
        {"date": "07 Dec 2026", "description": "Movie tickets", "category": "Entertainment", "amount": 600.00},
        {"date": "03 Dec 2026", "description": "Running shoes", "category": "Shopping", "amount": 2200.00},
    ]
    categories = [
        {"name": "Shopping", "amount": 2200.00, "percent": 37},
        {"name": "Bills", "amount": 1450.00, "percent": 24},
        {"name": "Food", "amount": 850.00, "percent": 14},
        {"name": "Entertainment", "amount": 600.00, "percent": 10},
        {"name": "Transport", "amount": 500.00, "percent": 8},
        {"name": "Health", "amount": 320.00, "percent": 5},
    ]
    return render_template(
        "profile.html",
        user=user,
        stats=stats,
        transactions=transactions,
        categories=categories,
    )


@app.route("/expenses/add")
def add_expense():
    return "Add expense — coming soon"


@app.route("/expenses/<int:id>/edit")
def edit_expense(id):
    return "Edit expense — coming soon"


@app.route("/expenses/<int:id>/delete")
def delete_expense(id):
    return "Delete expense — coming soon"


if __name__ == "__main__":
    app.run(debug=True, port=5001)
