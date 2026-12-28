"""Tests for the date filter on the profile page (Step 6)."""

import calendar
import html
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from database import db
from database.queries import (
    get_category_breakdown,
    get_recent_transactions,
    get_summary_stats,
)

ERROR = "Start date must be before end date."
PRESETS = ("This Month", "Last 3 Months", "Last 6 Months", "All Time")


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


@pytest.fixture
def asha(client):
    """A client signed in as the user who starts with no expenses."""
    sign_in(client, "asha@example.com", "secret123")
    return client


# Database helpers

def add_expense(user_id, amount, day, description, category="Food"):
    conn = db.get_db()
    try:
        with conn:
            conn.execute(
                "INSERT INTO expenses (user_id, amount, category, date, description) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, amount, category, day.isoformat(), description),
            )
    finally:
        conn.close()


def all_expenses():
    conn = db.get_db()
    try:
        rows = conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        return [tuple(row) for row in rows]
    finally:
        conn.close()


# Date helpers

def months_before(day, months):
    """The same day `months` earlier, clamped to the end of that month."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def days_ago(days):
    return date.today() - timedelta(days=days)


# Page helpers

def sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


def get_page(client, **params):
    response = client.get("/profile", query_string=params)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def preset_links(page):
    """Map each preset label to (href, every other attribute of its link)."""
    links = {}
    for attributes, inner in re.findall(r"<a\b([^>]*)>(.*?)</a>", page, re.DOTALL):
        label = " ".join(re.sub(r"<[^>]+>", " ", inner).split())
        if label not in PRESETS:
            continue
        href = re.search(r'\bhref="([^"]*)"', attributes).group(1)
        rest = re.sub(r'\bhref="[^"]*"', "", attributes)
        links[label] = (html.unescape(href), " ".join(rest.split()))
    return links


def preset_href(client, label):
    return preset_links(get_page(client))[label][0]


def date_inputs(page):
    """Map the name of each date input to its value ("" if it has none)."""
    values = {}
    for tag in re.findall(r"<input\b[^>]*>", page):
        if 'type="date"' not in tag:
            continue
        name = re.search(r'\bname="([^"]*)"', tag).group(1)
        value = re.search(r'\bvalue="([^"]*)"', tag)
        values[name] = value.group(1) if value else ""
    return values


def categories_shown(page):
    return re.findall(r'<progress[^>]*aria-label="(\w+)"', page)


def assert_page_shows(page, included, excluded=()):
    """All three sections cover exactly `included`.

    Rows are (amount, category, description). Each category is used once in
    `included`, and no excluded amount equals an included amount or total.
    """
    total = sum(amount for amount, _, _ in included)
    assert f"₹{total:,.2f}" in page
    assert f'<span class="profile-value">{len(included)}</span>' in page

    if included:
        top = max(included)[1]
        assert f'<span class="profile-value">{top}</span>' in page
    else:
        assert '<span class="profile-value">—</span>' in page
        # The wording depends on whether a filter is applied.
        assert "No transactions yet." in page or "No transactions in this period." in page
        assert "No spending to show yet." in page or "No spending in this period." in page

    for amount, _, description in included:
        assert f">{description}</td>" in page
        assert f"₹{amount:,.2f}" in page

    for amount, _, description in excluded:
        assert f">{description}</td>" not in page
        assert f"₹{amount:,.2f}" not in page

    assert sorted(categories_shown(page)) == sorted(row[1] for row in included)
    assert "$" not in page
    assert "£" not in page


def add_rows(user_id, dated_rows):
    """Insert (day, amount, category, description) rows."""
    for day, amount, category, description in dated_rows:
        add_expense(user_id, amount, day, description, category)


def rows_only(dated_rows):
    return [row[1:] for row in dated_rows]


@pytest.fixture
def spread(users):
    """Expenses for Asha: two in a past window, two outside it."""
    start, end = days_ago(60), days_ago(30)
    inside = [
        (start, 100, "Food", "on-start"),
        (end, 20, "Bills", "on-end"),
    ]
    outside = [
        (start - timedelta(days=1), 4000, "Health", "day-before"),
        (end + timedelta(days=1), 8000, "Shopping", "day-after"),
    ]
    add_rows(users["empty"], inside + outside)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "inside": rows_only(inside),
        "outside": rows_only(outside),
        "all": rows_only(inside + outside),
    }


# Query helpers

def test_query_helpers_with_range_include_both_bounds(users, spread):
    user_id = users["empty"]
    bounds = {"date_from": spread["start"], "date_to": spread["end"]}

    assert get_summary_stats(user_id, **bounds) == {
        "total_spent": 120,
        "transaction_count": 2,
        "top_category": "Food",
    }
    rows = get_recent_transactions(user_id, **bounds)
    assert [row["description"] for row in rows] == ["on-end", "on-start"]
    breakdown = get_category_breakdown(user_id, **bounds)
    assert [(row["name"], row["amount"]) for row in breakdown] == [
        ("Food", 100),
        ("Bills", 20),
    ]
    assert sum(row["percent"] for row in breakdown) == 100


@pytest.mark.parametrize("given", [{}, {"date_from": 0}, {"date_to": 0}])
def test_query_helpers_without_both_bounds_are_unfiltered(users, spread, given):
    # A lone bound of 45 days ago would drop rows if it were applied.
    bounds = {key: days_ago(45).isoformat() for key in given}
    user_id = users["empty"]

    assert get_summary_stats(user_id, **bounds)["total_spent"] == 12120
    assert len(get_recent_transactions(user_id, **bounds)) == 4
    assert len(get_category_breakdown(user_id, **bounds)) == 4


def test_query_transactions_with_range_keeps_order_and_limit(users):
    for age in (5, 12, 1, 9, 3, 11, 2, 8, 4, 10, 7, 6):
        add_expense(users["empty"], 1, days_ago(age), str(age))
    add_expense(users["empty"], 1, date.today(), "outside")
    bounds = {
        "date_from": days_ago(12).isoformat(),
        "date_to": days_ago(1).isoformat(),
    }

    default = get_recent_transactions(users["empty"], **bounds)
    limited = get_recent_transactions(users["empty"], limit=3, **bounds)

    assert [row["description"] for row in default] == [str(n) for n in range(1, 11)]
    assert [row["description"] for row in limited] == ["1", "2", "3"]


def test_query_breakdown_with_range_recalculates_percentages(users):
    for category in ("Bills", "Food", "Health"):
        add_expense(users["empty"], 10, days_ago(5), "x", category)
    add_expense(users["empty"], 970, days_ago(50), "old", "Shopping")

    rows = get_category_breakdown(
        users["empty"],
        date_from=days_ago(10).isoformat(),
        date_to=date.today().isoformat(),
    )

    assert sorted(row["percent"] for row in rows) == [33, 33, 34]


@pytest.mark.parametrize(
    "text",
    ["", "x" * 10_000, "' OR '1'='1", "2026-01-01'; DROP TABLE expenses;--"],
    ids=["empty", "very_long", "or_true", "drop_table"],
)
def test_query_helpers_with_hostile_bounds_treat_them_as_data(users, spread, text):
    before = all_expenses()
    bounds = {"date_from": text, "date_to": text}

    assert get_summary_stats(users["empty"], **bounds)["transaction_count"] == 0
    assert get_recent_transactions(users["empty"], **bounds) == []
    assert get_category_breakdown(users["empty"], **bounds) == []
    assert all_expenses() == before


# Unfiltered view

def test_route_without_params_shows_same_data_as_before(client):
    sign_in(client, "demo@spendly.com", "demo123")

    page = get_page(client)

    assert "₹373.54" in page
    assert '<span class="profile-value">8</span>' in page
    assert '<span class="profile-value">Bills</span>' in page
    assert page.count('<td role="cell" class="profile-date">') == 8
    assert len(categories_shown(page)) == 7
    assert ERROR not in page


def test_route_without_params_includes_old_and_future_expenses(asha, users):
    rows = [
        (months_before(date.today(), 36), 100, "Food", "long-ago"),
        (date.today() + timedelta(days=40), 20, "Bills", "future"),
    ]
    add_rows(users["empty"], rows)

    page = get_page(asha)

    assert_page_shows(page, rows_only(rows))
    assert date_inputs(page) == {"date_from": "", "date_to": ""}


# Filter bar

def test_route_filter_bar_is_above_summary_stats(asha):
    page = get_page(asha)

    links = preset_links(page)
    assert set(links) == set(PRESETS)
    first_stat = page.index('<span class="profile-value">')
    for label in PRESETS:
        assert page.index(label) < first_stat
    assert page.index('type="date"') < first_stat


def test_route_custom_form_submits_both_dates_to_profile_by_get(asha):
    page = get_page(asha)

    forms = [
        (attributes, body)
        for attributes, body in re.findall(r"<form\b([^>]*)>(.*?)</form>", page, re.DOTALL)
        if 'type="date"' in body
    ]
    assert len(forms) == 1
    attributes, body = forms[0]
    assert set(date_inputs(body)) == {"date_from", "date_to"}
    assert "Apply" in body
    assert 'method="post"' not in attributes.lower()
    action = re.search(r'\baction="([^"]*)"', attributes)
    assert action is None or action.group(1) in ("", "/profile")


def test_route_all_time_link_is_clean_profile_url(asha):
    assert preset_href(asha, "All Time") == "/profile"


@pytest.mark.parametrize(
    "label, months", [("Last 3 Months", 3), ("Last 6 Months", 6)]
)
def test_route_rolling_preset_link_spans_months_ending_today(asha, label, months):
    url = urlsplit(preset_href(asha, label))

    assert url.path == "/profile"
    assert parse_qs(url.query) == {
        "date_from": [months_before(date.today(), months).isoformat()],
        "date_to": [date.today().isoformat()],
    }


def test_route_this_month_link_starts_on_the_first(asha):
    today = date.today()
    url = urlsplit(preset_href(asha, "This Month"))
    query = parse_qs(url.query)
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])

    assert url.path == "/profile"
    assert set(query) == {"date_from", "date_to"}
    assert query["date_from"] == [today.replace(day=1).isoformat()]
    # The spec does not say whether the month runs to today or to its last day.
    assert query["date_to"][0] in {today.isoformat(), month_end.isoformat()}


# Presets

def test_route_this_month_shows_only_the_current_month(asha, users):
    first = date.today().replace(day=1)
    next_first = (first + timedelta(days=32)).replace(day=1)
    inside = [
        (first, 100, "Food", "first-of-month"),
        (date.today(), 20, "Bills", "today"),
    ]
    outside = [
        (first - timedelta(days=1), 4000, "Health", "last-month"),
        (next_first, 8000, "Shopping", "next-month"),
    ]
    add_rows(users["empty"], inside + outside)

    page = asha.get(preset_href(asha, "This Month")).get_data(as_text=True)

    assert_page_shows(page, rows_only(inside), rows_only(outside))


@pytest.mark.parametrize(
    "label, months", [("Last 3 Months", 3), ("Last 6 Months", 6)]
)
def test_route_rolling_preset_shows_only_its_window(asha, users, label, months):
    start = months_before(date.today(), months)
    inside = [
        (start, 100, "Food", "window-start"),
        (date.today(), 20, "Bills", "today"),
    ]
    outside = [
        (start - timedelta(days=1), 4000, "Health", "too-old"),
        (date.today() + timedelta(days=1), 8000, "Shopping", "tomorrow"),
    ]
    add_rows(users["empty"], inside + outside)

    page = asha.get(preset_href(asha, label)).get_data(as_text=True)

    assert_page_shows(page, rows_only(inside), rows_only(outside))


def test_route_all_time_after_a_filter_shows_everything(asha, spread):
    filtered = get_page(asha, date_from=spread["start"], date_to=spread["end"])

    response = asha.get(preset_links(filtered)["All Time"][0])

    assert response.status_code == 200
    assert_page_shows(response.get_data(as_text=True), spread["all"])


# Custom range

def test_route_custom_range_filters_all_sections(asha, spread):
    before = all_expenses()

    page = get_page(asha, date_from=spread["start"], date_to=spread["end"])

    assert_page_shows(page, spread["inside"], spread["outside"])
    assert date_inputs(page) == {
        "date_from": spread["start"],
        "date_to": spread["end"],
    }
    assert ERROR not in page
    assert all_expenses() == before


def test_route_same_start_and_end_shows_that_day(asha, users):
    inside = [(days_ago(10), 100, "Food", "that-day")]
    outside = [
        (days_ago(11), 4000, "Health", "day-before"),
        (days_ago(9), 8000, "Shopping", "day-after"),
    ]
    add_rows(users["empty"], inside + outside)
    day = days_ago(10).isoformat()

    page = get_page(asha, date_from=day, date_to=day)

    assert_page_shows(page, rows_only(inside), rows_only(outside))
    assert ERROR not in page


def test_route_unpadded_dates_are_accepted_and_normalised(asha, users):
    year = date.today().year - 1
    start, end = date(year, 1, 5), date(year, 2, 9)
    inside = [
        (start, 100, "Food", "on-start"),
        (end, 20, "Bills", "on-end"),
    ]
    outside = [
        (start - timedelta(days=1), 4000, "Health", "day-before"),
        (end + timedelta(days=1), 8000, "Shopping", "day-after"),
    ]
    add_rows(users["empty"], inside + outside)

    page = get_page(asha, date_from=f"{year}-1-5", date_to=f"{year}-2-9")

    assert_page_shows(page, rows_only(inside), rows_only(outside))
    assert date_inputs(page) == {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
    }
    assert ERROR not in page


def test_route_filtered_history_badge_counts_only_the_range(asha, users):
    for age in range(1, 13):
        add_expense(users["empty"], 10, days_ago(age), "inside")
    add_expense(users["empty"], 10, days_ago(40), "outside")

    page = get_page(
        asha,
        date_from=days_ago(12).isoformat(),
        date_to=days_ago(1).isoformat(),
    )

    assert '<span class="profile-count">10 of 12</span>' in " ".join(page.split())
    assert '<span class="profile-value">12</span>' in page
    assert "₹120.00" in page


# Empty ranges

def test_route_range_with_no_expenses_shows_empty_state(asha, spread):
    page = get_page(
        asha,
        date_from=days_ago(400).isoformat(),
        date_to=days_ago(300).isoformat(),
    )

    assert_page_shows(page, [], spread["all"])
    assert "₹0.00" in page
    assert "No transactions in this period." in page
    assert "No spending in this period." in page


def test_route_no_expenses_without_filter_keeps_the_plain_messages(asha):
    page = get_page(asha)

    assert "No transactions yet." in page
    assert "No spending to show yet." in page
    assert "in this period" not in page


@pytest.mark.parametrize("label", PRESETS)
def test_route_preset_for_user_without_expenses_shows_empty_state(asha, label):
    response = asha.get(preset_href(asha, label))

    assert response.status_code == 200
    assert_page_shows(response.get_data(as_text=True), [])


# Fallbacks to All Time

def test_route_start_after_end_flashes_error_and_shows_everything(asha, spread):
    before = all_expenses()

    page = get_page(asha, date_from=spread["end"], date_to=spread["start"])

    assert ERROR in page
    assert_page_shows(page, spread["all"])
    assert date_inputs(page) == {"date_from": "", "date_to": ""}
    assert all_expenses() == before
    assert ERROR not in get_page(asha)


@pytest.mark.parametrize("given", ["date_from", "date_to"])
def test_route_single_date_shows_everything_without_message(asha, spread, given):
    page = get_page(asha, **{given: days_ago(45).isoformat()})

    assert_page_shows(page, spread["all"])
    assert ERROR not in page


@pytest.mark.parametrize("target", ["date_from", "date_to", "both"])
@pytest.mark.parametrize(
    "bad",
    [
        "",
        "not-a-date",
        "2026-02-30",
        "2026-13-01",
        "01-12-2026",
        "2026/12/01",
        "2026-12-01 10:00:00",
        "x" * 10_000,
        "' OR '1'='1",
        "2026-12-01'; DROP TABLE expenses;--",
        "<script>alert(1)</script>",
    ],
    ids=[
        "empty",
        "words",
        "impossible_day",
        "impossible_month",
        "day_first",
        "slashes",
        "with_time",
        "very_long",
        "or_true",
        "drop_table",
        "script",
    ],
)
def test_route_malformed_date_shows_everything_without_message(asha, spread, target, bad):
    params = {"date_from": spread["start"], "date_to": spread["end"]}
    for key in params:
        if target in (key, "both"):
            params[key] = bad
    before = all_expenses()

    page = get_page(asha, **params)

    assert_page_shows(page, spread["all"])
    assert ERROR not in page
    assert "<script>alert(1)</script>" not in page
    assert all_expenses() == before


# Active state

def test_route_active_preset_is_highlighted(asha):
    hrefs = {label: link[0] for label, link in preset_links(get_page(asha)).items()}
    looks = {}
    for active in PRESETS:
        links = preset_links(asha.get(hrefs[active]).get_data(as_text=True))
        looks[active] = {label: link[1] for label, link in links.items()}

    for label in PRESETS:
        inactive = {looks[other][label] for other in PRESETS if other != label}
        assert len(inactive) == 1, f"{label} changes while another preset is active"
        assert looks[label][label] not in inactive, f"{label} is not highlighted"


def test_route_custom_range_highlights_no_preset(asha, spread):
    all_time = preset_links(get_page(asha))
    this_month = preset_links(
        asha.get(all_time["This Month"][0]).get_data(as_text=True)
    )

    custom = preset_links(
        get_page(asha, date_from=spread["start"], date_to=spread["end"])
    )

    for label in PRESETS:
        inactive = this_month if label == "All Time" else all_time
        assert custom[label][1] == inactive[label][1]


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "not-a-date", "date_to": "not-a-date"},
        {"date_from": "2000-01-01"},
        {"date_from": "2001-01-01", "date_to": "2000-01-01"},
    ],
    ids=["malformed", "single", "reversed"],
)
def test_route_fallback_highlights_all_time(asha, params):
    expected = preset_links(get_page(asha))

    links = preset_links(get_page(asha, **params))

    assert {k: v[1] for k, v in links.items()} == {k: v[1] for k, v in expected.items()}


# Access and isolation

@pytest.mark.parametrize(
    "params",
    [
        {},
        {"date_from": "2000-01-01", "date_to": "2999-12-31"},
        {"date_from": "2999-12-31", "date_to": "2000-01-01"},
        {"date_from": "not-a-date"},
    ],
)
def test_route_signed_out_with_filter_redirects_to_login(client, params):
    response = client.get("/profile", query_string=params)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert "₹" not in response.get_data(as_text=True)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"date_from": "1000-01-01", "date_to": "9999-12-31"},
        {"date_from": "9999-12-31", "date_to": "1000-01-01"},
        {"date_from": "' OR '1'='1", "date_to": "' OR '1'='1"},
        {"date_from": "1000-01-01", "date_to": "9999-12-31", "user_id": "{other}"},
        {"date_from": "1000-01-01", "date_to": "9999-12-31 OR 1=1"},
    ],
    ids=["none", "widest", "reversed", "injection", "other_user_id", "or_true"],
)
def test_route_any_range_never_shows_another_users_expenses(asha, users, params):
    mine = [(days_ago(3), 100, "Food", "mine")]
    theirs = [
        (days_ago(3), 4000, "Health", "theirs-recent"),
        (days_ago(100), 8000, "Shopping", "theirs-older"),
    ]
    add_rows(users["empty"], mine)
    add_rows(users["demo"], theirs)
    params = {key: value.format(other=users["demo"]) for key, value in params.items()}

    page = get_page(asha, **params)

    assert_page_shows(page, rows_only(mine), rows_only(theirs))
    assert "demo@spendly.com" not in page
    assert "Electricity bill" not in page


@pytest.mark.parametrize("label", PRESETS)
def test_route_any_preset_never_shows_another_users_expenses(asha, users, label):
    theirs = [(date.today(), 4000, "Health", "theirs-today")]
    add_rows(users["demo"], theirs)

    page = asha.get(preset_href(asha, label)).get_data(as_text=True)

    assert_page_shows(page, [], rows_only(theirs))
    assert "Electricity bill" not in page


# Styling rules

def test_route_filtered_page_has_no_inline_styles(asha, spread):
    page = get_page(asha, date_from=spread["start"], date_to=spread["end"])

    assert not re.search(r"<style\b|\sstyle=", page)


def test_profile_stylesheet_has_no_hardcoded_hex_colours():
    css = Path(__file__).parents[1] / "static" / "css" / "profile.css"

    # Only property values are checked, so id selectors are not mistaken for colours.
    values = re.findall(r":([^;{}]*)[;}]", css.read_text(encoding="utf-8"))

    assert not [value for value in values if re.search(r"#[0-9a-fA-F]{3,8}\b", value)]
