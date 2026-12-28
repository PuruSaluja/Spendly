import re

import pytest

from database import db
from database.queries import (
    get_category_breakdown,
    get_recent_transactions,
    get_summary_stats,
    get_user_by_id,
)


@pytest.fixture
def users(tmp_path, monkeypatch):
    """A temporary database with the demo user and a user with no expenses."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    db.seed_db()
    empty_id = db.create_user("Asha Rao", "asha@example.com", "secret123")
    demo_id = db.verify_user("demo@spendly.com", "demo123")["id"]
    return {"demo": demo_id, "empty": empty_id}


@pytest.fixture
def client(users):
    # Imported after patching: importing app creates and seeds the database.
    from app import app

    app.config["TESTING"] = True
    return app.test_client()


def run_sql(sql, params=()):
    conn = db.get_db()
    try:
        with conn:
            conn.execute(sql, params)
    finally:
        conn.close()


def add_expense(user_id, amount, day, description, category="Food"):
    run_sql(
        "INSERT INTO expenses (user_id, amount, category, date, description) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, amount, category, day, description),
    )


# User details

def test_user_details(users):
    run_sql(
        "UPDATE users SET created_at = ? WHERE id = ?",
        ("2026-01-15 10:00:00", users["demo"]),
    )

    assert get_user_by_id(users["demo"]) == {
        "name": "Demo User",
        "email": "demo@spendly.com",
        "member_since": "January 2026",
        "initials": "DU",
    }


@pytest.mark.parametrize("name, initials", [("cher", "C"), ("Mary Jane Watson", "MW")])
def test_user_initials(users, name, initials):
    run_sql("UPDATE users SET name = ? WHERE id = ?", (name, users["empty"]))

    assert get_user_by_id(users["empty"])["initials"] == initials


def test_user_missing(users):
    assert get_user_by_id(9999) is None


# Summary stats

def test_stats_for_demo_user(users):
    stats = get_summary_stats(users["demo"])

    assert stats["total_spent"] == pytest.approx(373.54)
    assert stats["transaction_count"] == 8
    assert stats["top_category"] == "Bills"


def test_stats_with_no_expenses(users):
    assert get_summary_stats(users["empty"]) == {
        "total_spent": 0,
        "transaction_count": 0,
        "top_category": "—",
    }


def test_stats_tie_goes_to_first_name(users):
    add_expense(users["empty"], 50, "2026-12-01", "a", "Shopping")
    add_expense(users["empty"], 50, "2026-12-02", "b", "Bills")

    assert get_summary_stats(users["empty"])["top_category"] == "Bills"


def test_stats_and_breakdown_agree_on_a_tie(users):
    # 0.1 + 0.2 is not exactly 0.3 in floating point, but the totals are equal.
    add_expense(users["empty"], 0.3, "2026-12-01", "a", "Bills")
    add_expense(users["empty"], 0.1, "2026-12-02", "b", "Food")
    add_expense(users["empty"], 0.2, "2026-12-03", "c", "Food")

    assert get_summary_stats(users["empty"])["top_category"] == "Bills"
    assert get_category_breakdown(users["empty"])[0]["name"] == "Bills"


# Transaction history

def test_transactions_are_newest_first_and_formatted(users):
    add_expense(users["empty"], 10, "2026-12-07", "older")
    add_expense(users["empty"], 20, "2026-12-22", "newer")
    add_expense(users["empty"], 30, "2026-12-22", "newest entry")

    rows = get_recent_transactions(users["empty"])

    assert [row["description"] for row in rows] == ["newest entry", "newer", "older"]
    assert rows[2] == {
        "date": "07 Dec 2026",
        "description": "older",
        "category": "Food",
        "amount": 10,
    }


def test_transactions_are_limited(users):
    for day in range(1, 13):
        add_expense(users["empty"], day, f"2026-12-{day:02d}", "x")

    assert len(get_recent_transactions(users["empty"])) == 10
    assert len(get_recent_transactions(users["empty"], limit=3)) == 3


def test_transactions_without_description_are_blank(users):
    add_expense(users["empty"], 10, "2026-12-07", None)

    assert get_recent_transactions(users["empty"])[0]["description"] == ""


def test_transactions_with_no_expenses(users):
    assert get_recent_transactions(users["empty"]) == []


# Category breakdown

def test_breakdown_for_demo_user(users):
    rows = get_category_breakdown(users["demo"])

    assert [row["name"] for row in rows] == [
        "Bills", "Shopping", "Food", "Health", "Entertainment", "Transport", "Other",
    ]
    assert [row["percent"] for row in rows] == [31, 24, 19, 10, 7, 5, 4]
    assert rows[0]["amount"] == pytest.approx(120)


def test_breakdown_percentages_add_up_when_rounding_falls_short(users):
    for category in ("Bills", "Food", "Health"):
        add_expense(users["empty"], 10, "2026-12-01", "x", category)

    rows = get_category_breakdown(users["empty"])

    assert [row["percent"] for row in rows] == [34, 33, 33]


def test_breakdown_with_no_expenses(users):
    assert get_category_breakdown(users["empty"]) == []


# The page

def sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


def test_route_signed_out(client):
    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_route_missing_user_is_signed_out(client):
    with client.session_transaction() as session:
        session["user_id"] = 9999

    response = client.get("/profile")

    assert response.headers["Location"] == "/login"
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_route_demo_user(client):
    sign_in(client, "demo@spendly.com", "demo123")
    response = client.get("/profile")
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '<h1 class="profile-name">Demo User</h1>' in page
    assert "demo@spendly.com" in page
    assert "₹373.54" in page
    assert '<span class="profile-value">8</span>' in page
    assert '<span class="profile-value">Bills</span>' in page
    assert page.count('<td role="cell" class="profile-date">') == 8
    assert re.findall(r'<progress[^>]*aria-label="(\w+)"', page) == [
        "Bills", "Shopping", "Food", "Health", "Entertainment", "Transport", "Other",
    ]


def test_route_lists_newest_first(client, users):
    add_expense(users["empty"], 10, "2026-12-07", "older")
    add_expense(users["empty"], 20, "2026-12-22", "newer")
    sign_in(client, "asha@example.com", "secret123")
    page = client.get("/profile").get_data(as_text=True)

    assert page.index(">newer</td>") < page.index(">older</td>")


@pytest.mark.parametrize("expenses, badge", [(10, "10"), (12, "10 of 12")])
def test_route_history_badge_shows_hidden_rows(client, users, expenses, badge):
    for day in range(1, expenses + 1):
        add_expense(users["empty"], 10, f"2026-12-{day:02d}", "x")
    sign_in(client, "asha@example.com", "secret123")
    page = client.get("/profile").get_data(as_text=True)
    text = " ".join(page.split())

    assert f'<span class="profile-count">{badge}</span>' in text


def test_route_new_user_sees_nothing_from_others(client):
    sign_in(client, "asha@example.com", "secret123")
    page = client.get("/profile").get_data(as_text=True)

    assert "₹0.00" in page
    assert '<span class="profile-value">0</span>' in page
    assert "No transactions yet." in page
    assert "No spending to show yet." in page
    assert "Electricity bill" not in page
