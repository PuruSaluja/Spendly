import ast
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from database import db, queries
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
    assert rows[2].pop("id") > 0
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
        "Bills",
        "Shopping",
        "Food",
        "Health",
        "Entertainment",
        "Transport",
        "Other",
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
        "Bills",
        "Shopping",
        "Food",
        "Health",
        "Entertainment",
        "Transport",
        "Other",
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


# Helpers for the checks below


def fetch_all(sql, params=()):
    conn = db.get_db()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def profile_page(client, email="asha@example.com", password="secret123"):
    sign_in(client, email, password)
    response = client.get("/profile")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def bar_values(page):
    return [
        int(re.search(r'\bvalue="(\d+)"', tag).group(1))
        for tag in re.findall(r"<progress[^>]*>", page)
    ]


HELPERS = [
    get_user_by_id,
    get_summary_stats,
    get_recent_transactions,
    get_category_breakdown,
]


# Query helper rules


@pytest.mark.parametrize("helper", HELPERS)
def test_query_helper_after_return_has_closed_its_connection(
    users, monkeypatch, helper
):
    opened = []
    real_get_db = db.get_db

    def tracking_get_db():
        conn = real_get_db()
        opened.append(conn)
        return conn

    monkeypatch.setattr(db, "get_db", tracking_get_db)
    monkeypatch.setattr(queries, "get_db", tracking_get_db, raising=False)

    helper(users["demo"])

    assert opened
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


def test_query_module_imports_has_no_flask_dependency():
    tree = ast.parse(Path(queries.__file__).read_text(encoding="utf-8"))
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")

    assert not [name for name in modules if name.split(".")[0] == "flask"]


def test_insert_expense_for_missing_user_is_rejected_by_foreign_key(users):
    with pytest.raises(sqlite3.IntegrityError):
        add_expense(9999, 10, "2026-12-01", "orphan")

    assert fetch_all("SELECT * FROM expenses WHERE user_id = ?", (9999,)) == []


@pytest.mark.parametrize(
    "bad_id",
    ["", "1 OR 1=1", "1; DROP TABLE expenses;--", "' OR '1'='1", "9" * 10_000],
)
def test_query_helpers_with_hostile_user_id_return_nothing(users, bad_id):
    assert get_user_by_id(bad_id) is None
    assert get_summary_stats(bad_id) == {
        "total_spent": 0,
        "transaction_count": 0,
        "top_category": "—",
    }
    assert get_recent_transactions(bad_id) == []
    assert get_category_breakdown(bad_id) == []
    assert len(fetch_all("SELECT * FROM expenses")) == 8


# User details


@pytest.mark.parametrize(
    "created_at, member_since",
    [
        ("2025-12-15 12:00:00", "December 2025"),
        ("2026-05-15 12:00:00", "May 2026"),
        ("2026-09-09 09:09:09", "September 2026"),
    ],
)
def test_get_user_member_since_is_month_and_year_of_created_at(
    users, created_at, member_since
):
    run_sql(
        "UPDATE users SET created_at = ? WHERE id = ?", (created_at, users["empty"])
    )

    assert get_user_by_id(users["empty"])["member_since"] == member_since


@pytest.mark.parametrize(
    "created_at",
    # One end of a month catches time zones ahead of UTC, the other behind.
    ["2025-12-31 23:59:59", "2026-01-01 00:00:00"],
)
def test_get_user_member_since_converts_utc_to_local_time(users, created_at):
    run_sql(
        "UPDATE users SET created_at = ? WHERE id = ?",
        (created_at, users["empty"]),
    )
    utc_time = datetime.fromisoformat(created_at).replace(tzinfo=timezone.utc)
    local = utc_time.astimezone()

    member_since = get_user_by_id(users["empty"])["member_since"]

    assert member_since == local.strftime("%B %Y")


def test_get_user_initials_with_extra_spaces_uses_first_and_last_word(users):
    run_sql(
        "UPDATE users SET name = ? WHERE id = ?",
        ("  mary   jane   watson  ", users["empty"]),
    )

    assert get_user_by_id(users["empty"])["initials"] == "MW"


# Totals, history and breakdown


def test_get_stats_with_more_than_ten_expenses_counts_all_of_them(users):
    for day in range(1, 13):
        add_expense(users["empty"], 10, f"2026-12-{day:02d}", "x")

    stats = get_summary_stats(users["empty"])

    assert stats["transaction_count"] == 12
    assert stats["total_spent"] == pytest.approx(120)


def test_get_transactions_over_the_limit_keeps_the_newest_by_date(users):
    # Inserted out of date order, so insertion order cannot pass by accident.
    for day in (5, 12, 1, 9, 3, 11, 2, 8, 4, 10, 7, 6):
        add_expense(users["empty"], day, f"2026-12-{day:02d}", str(day))

    rows = get_recent_transactions(users["empty"])

    assert [row["description"] for row in rows] == [
        str(day) for day in range(12, 2, -1)
    ]


def test_get_transactions_across_years_are_ordered_by_real_date(users):
    add_expense(users["empty"], 1, "2025-12-31", "last year")
    add_expense(users["empty"], 1, "2026-02-01", "february")
    add_expense(users["empty"], 1, "2026-01-15", "january")

    rows = get_recent_transactions(users["empty"])

    assert [row["date"] for row in rows] == [
        "01 Feb 2026",
        "15 Jan 2026",
        "31 Dec 2025",
    ]


@pytest.mark.parametrize(
    "amounts, percents",
    [
        ({"Bills": 50}, [100]),
        # Rounds to 33, 33, 33: the largest category takes the missing 1.
        ({"Bills": 334, "Food": 333, "Health": 333}, [34, 33, 33]),
        # Rounds to 41, 30, 30: the largest category gives up the extra 1.
        ({"Bills": 406, "Food": 297, "Health": 297}, [40, 30, 30]),
    ],
)
def test_get_breakdown_with_rounding_remainder_adjusts_the_largest(
    users, amounts, percents
):
    for category, amount in amounts.items():
        add_expense(users["empty"], amount, "2026-12-01", "x", category)

    rows = get_category_breakdown(users["empty"])

    # The order of equal amounts is not specified, so only the largest is pinned.
    assert rows[0]["name"] == "Bills"
    assert {row["name"]: row["percent"] for row in rows} == dict(zip(amounts, percents))
    assert all(type(row["percent"]) is int for row in rows)
    assert all(set(row) == {"name", "amount", "percent"} for row in rows)


def test_get_breakdown_with_six_equal_categories_sums_to_100(users):
    for category in ("Bills", "Food", "Health", "Other", "Shopping", "Transport"):
        add_expense(users["empty"], 10, "2026-12-01", "x", category)

    percents = [row["percent"] for row in get_category_breakdown(users["empty"])]

    # Each rounds to 17 (102 in total), so one of them absorbs -2.
    assert sorted(percents) == [15, 17, 17, 17, 17, 17]


def test_get_breakdown_with_repeated_category_adds_its_amounts(users):
    add_expense(users["empty"], 40, "2026-12-01", "a", "Food")
    add_expense(users["empty"], 35, "2026-12-02", "b", "Food")
    add_expense(users["empty"], 25, "2026-12-03", "c", "Bills")

    rows = get_category_breakdown(users["empty"])

    assert [(row["name"], row["amount"], row["percent"]) for row in rows] == [
        ("Food", 75, 75),
        ("Bills", 25, 25),
    ]


def test_query_helpers_with_two_users_return_only_their_own_data(users):
    add_expense(users["empty"], 999, "2026-12-30", "asha only", "Other")

    assert get_summary_stats(users["empty"]) == {
        "total_spent": 999,
        "transaction_count": 1,
        "top_category": "Other",
    }
    assert [row["description"] for row in get_recent_transactions(users["empty"])] == [
        "asha only"
    ]
    assert [row["amount"] for row in get_category_breakdown(users["empty"])] == [999]
    assert get_summary_stats(users["demo"])["total_spent"] == pytest.approx(373.54)
    assert get_summary_stats(users["demo"])["transaction_count"] == 8
    assert "asha only" not in [
        row["description"] for row in get_recent_transactions(users["demo"])
    ]


# Route: session


def test_route_missing_user_clears_whole_session_without_looping(client):
    with client.session_transaction() as session:
        session["user_id"] = 9999
        session["leftover"] = "x"

    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    with client.session_transaction() as session:
        assert dict(session) == {}
    assert client.get("/login").status_code == 200


def test_route_user_deleted_after_sign_in_is_redirected_to_login(client, users):
    sign_in(client, "asha@example.com", "secret123")
    run_sql("DELETE FROM users WHERE id = ?", (users["empty"],))

    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_route_after_sign_out_is_redirected_to_login(client):
    sign_in(client, "demo@spendly.com", "demo123")
    client.get("/logout")

    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


# Route: what the page shows


def test_route_demo_user_shows_initials(client):
    page = profile_page(client, "demo@spendly.com", "demo123")

    assert re.search(r">\s*DU\s*<", page)


def test_route_shows_member_since_from_created_at(client, users):
    run_sql(
        "UPDATE users SET created_at = ? WHERE id = ?",
        ("2024-03-05 10:00:00", users["empty"]),
    )

    assert "March 2024" in profile_page(client)


def test_route_demo_user_lists_eight_dates_newest_first(client, users):
    stored = fetch_all(
        "SELECT date FROM expenses WHERE user_id = ? ORDER BY date DESC",
        (users["demo"],),
    )
    expected = [
        datetime.strptime(row["date"], "%Y-%m-%d").strftime("%d %b %Y")
        for row in stored
    ]

    page = profile_page(client, "demo@spendly.com", "demo123")

    assert len(expected) == 8
    assert re.findall(r"\b\d{2} [A-Z][a-z]{2} \d{4}\b", page) == expected


def test_route_demo_user_shows_every_amount_in_rupees(client, users):
    amounts = [
        row["amount"]
        for row in fetch_all(
            "SELECT amount FROM expenses WHERE user_id = ?", (users["demo"],)
        )
    ]
    amounts += [
        row["total"]
        for row in fetch_all(
            "SELECT SUM(amount) AS total FROM expenses WHERE user_id = ? GROUP BY category",
            (users["demo"],),
        )
    ]

    page = profile_page(client, "demo@spendly.com", "demo123")

    for amount in amounts:
        assert f"₹{amount:,.2f}" in page
    assert "$" not in page
    assert "£" not in page


def test_route_demo_user_percentages_sum_to_100(client):
    values = bar_values(profile_page(client, "demo@spendly.com", "demo123"))

    assert len(values) == 7
    assert sum(values) == 100


def test_route_newly_registered_user_sees_empty_profile(client):
    client.post(
        "/register",
        data={
            "name": "Ravi Kumar",
            "email": "ravi@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
        },
    )
    (row,) = fetch_all("SELECT id FROM users WHERE email = ?", ("ravi@example.com",))

    page = profile_page(client, "ravi@example.com", "secret123")

    assert "Ravi Kumar" in page
    assert "ravi@example.com" in page
    assert "₹0.00" in page
    assert '<span class="profile-value">0</span>' in page
    assert '<span class="profile-value">—</span>' in page
    assert page.count('<td role="cell" class="profile-date">') == 0
    assert bar_values(page) == []
    assert fetch_all("SELECT * FROM expenses WHERE user_id = ?", (row["id"],)) == []


@pytest.mark.parametrize(
    "query", ["", "?user_id={demo}", "?id={demo}", "?user_id=1+OR+1%3D1"]
)
def test_route_with_another_users_id_in_query_shows_only_own_data(client, users, query):
    add_expense(users["empty"], 42, "2026-12-01", "asha only")
    sign_in(client, "asha@example.com", "secret123")

    response = client.get("/profile" + query.format(demo=users["demo"]))
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "asha only" in page
    assert "₹42.00" in page
    assert '<span class="profile-value">1</span>' in page
    assert "demo@spendly.com" not in page
    assert "Electricity bill" not in page
    assert "₹373.54" not in page


@pytest.mark.parametrize(
    "text",
    ["", "x" * 10_000, "'; DROP TABLE expenses;--", "<script>alert(1)</script>"],
    ids=["empty", "very_long", "sql_injection", "html"],
)
def test_route_with_unusual_description_shows_it_safely(client, users, text):
    add_expense(users["empty"], 10, "2026-12-01", text)

    page = profile_page(client)

    assert "₹10.00" in page
    assert "<script>alert(1)</script>" not in page
    if text.startswith("x"):
        assert text in page
    if "DROP TABLE" in text:
        assert "DROP TABLE expenses;--" in page
    assert len(fetch_all("SELECT * FROM expenses")) == 9


@pytest.mark.parametrize(
    "name",
    ["x" * 10_000, "Robert'); DROP TABLE users;--", "<script>alert(1)</script>"],
    ids=["very_long", "sql_injection", "html"],
)
def test_route_with_unusual_name_loads_safely(client, users, name):
    run_sql("UPDATE users SET name = ? WHERE id = ?", (name, users["empty"]))

    page = profile_page(client)

    assert "<script>alert(1)</script>" not in page
    assert get_user_by_id(users["empty"])["name"] == name
    assert len(fetch_all("SELECT * FROM users")) == 2
