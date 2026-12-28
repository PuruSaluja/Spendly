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


@app.route("/profile")
def profile():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    user = get_user_by_id(session["user_id"])
    if user is None:
        # Clearing first stops /login sending the visitor straight back here.
        session.clear()
        return redirect(url_for("login"))

    transactions = get_recent_transactions(session["user_id"])
    stats = get_summary_stats(session["user_id"])
    categories = get_category_breakdown(session["user_id"])

    return render_template(
        "profile.html",
        user=user,
        stats=stats,
        transactions=transactions,
        categories=categories,
    )


# ------------------------------------------------------------------ #
# Placeholder routes                  #
# ------------------------------------------------------------------ #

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
    # Debug mode can run code from the browser, so it is off unless asked for.
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=5001)
