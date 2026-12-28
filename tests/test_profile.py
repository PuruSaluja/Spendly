import pytest

from database import db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    # Imported after patching: importing app creates and seeds the database.
    from app import app

    db.init_db()
    db.create_user("Asha Rao", "asha@example.com", "secret123")
    app.config["TESTING"] = True
    return app.test_client()


def sign_in(client):
    client.post("/login", data={"email": "asha@example.com", "password": "secret123"})


def test_signed_out_visitor_is_sent_to_login(client):
    response = client.get("/profile")

    assert response.headers["Location"] == "/login"


def test_signed_in_user_sees_all_sections(client):
    sign_in(client)
    response = client.get("/profile")

    assert response.status_code == 200
    for text in (b"Member since", b"Total spent", b"Transaction history",
                 b"Spending by category"):
        assert text in response.data


def test_name_in_top_bar_links_to_profile(client):
    sign_in(client)

    assert b'<a href="/profile" class="nav-user">Asha Rao</a>' in client.get("/").data


def test_profile_is_not_cached(client):
    sign_in(client)

    assert client.get("/profile").headers["Cache-Control"] == "no-store"


def add_expenses():
    conn = db.get_db()
    with conn:
        conn.executemany(
            "INSERT INTO expenses (user_id, amount, category, date, description) "
            "SELECT id, ?, ?, ?, ? FROM users WHERE email = ?",
            [
                (750, "Shopping", "2026-12-03", "Shoes", "asha@example.com"),
                (250, "Food", "2026-12-07", "Groceries", "asha@example.com"),
            ],
        )
    conn.close()


def test_profile_shows_user_and_totals(client):
    add_expenses()
    sign_in(client)
    page = client.get("/profile").get_data(as_text=True)
    for text in ("Asha Rao", "asha@example.com", "₹1,000.00", "Top category", '<span class="profile-value">Shopping</span>', "Sign out"):
        assert text in page


def test_profile_lists_rows_and_bars(client):
    add_expenses()
    sign_in(client)
    page = client.get("/profile").get_data(as_text=True)
    assert page.count('<td role="cell" class="profile-date">') == 2
    assert page.count("<progress") == 2
    assert 'value="75"' in page


def test_profile_uses_its_own_stylesheet_without_inline_styles(client):
    sign_in(client)
    page = client.get("/profile").get_data(as_text=True)
    assert "css/profile.css" in page
    assert "style=" not in page


def test_profile_empty_messages(client):
    from flask import render_template

    from app import app

    user = {"initials": "AR", "name": "Asha Rao", "email": "asha@example.com", "member_since": "December 2026"}
    stats = {"total_spent": 0, "transaction_count": 0, "top_category": "—"}
    with app.test_request_context("/profile"):
        page = render_template("profile.html", user=user, stats=stats, transactions=[], categories=[])
    assert "No transactions yet." in page
    assert "No spending to show yet." in page
