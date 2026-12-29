"""Tests for adding an expense (Step 7)."""

import re
import sqlite3
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest

from database import db

URL = "/expenses/add"
CATEGORIES = (
    "Bills", "Shopping", "Food", "Health", "Entertainment", "Transport", "Other",
)

AMOUNT_ERROR = "Enter an amount from 0.01 to 10,000,000."
CATEGORY_ERROR = "Choose a category."
DATE_ERROR = "Enter a valid date that is not in the future."
DESCRIPTION_ERROR = "Description must be 200 characters or fewer."
ERRORS = (AMOUNT_ERROR, CATEGORY_ERROR, DATE_ERROR, DESCRIPTION_ERROR)
SUCCESS = "Expense added."
FILTER_ERROR = "Start date must be before end date."

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "source", "track", "wbr",
}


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

def run_sql(sql, params=()):
    conn = db.get_db()
    try:
        with conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def all_expenses():
    return run_sql("SELECT * FROM expenses ORDER BY id")


def expenses_of(user_id):
    return run_sql("SELECT * FROM expenses WHERE user_id = ? ORDER BY id", (user_id,))


def insert_expense(user_id, amount, day, description, category="Food"):
    run_sql(
        "INSERT INTO expenses (user_id, amount, category, date, description) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, amount, category, day, description),
    )


# Page helpers

def today():
    return date.today().isoformat()


def days_ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


def valid_form(**changes):
    form = {
        "amount": "12.50",
        "category": "Food",
        "date": today(),
        "description": "Lunch",
    }
    form.update(changes)
    return form


class Page(HTMLParser):
    """Collect the elements of a page with their attributes and text."""

    def __init__(self, markup):
        super().__init__()
        self.elements = []
        self.open = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        element = {
            "tag": tag,
            "attrs": {name: value or "" for name, value in attrs},
            "text": "",
        }
        self.elements.append(element)
        if tag not in VOID_TAGS:
            self.open.append(element)

    def handle_endtag(self, tag):
        for index in range(len(self.open) - 1, -1, -1):
            if self.open[index]["tag"] == tag:
                del self.open[index:]
                return

    def handle_data(self, data):
        for element in self.open:
            element["text"] += data

    def all(self, tag):
        return [e for e in self.elements if e["tag"] == tag]

    def field(self, name):
        found = [e for e in self.elements if e["attrs"].get("name") == name]
        assert len(found) == 1, f"expected one field named {name}"
        return found[0]

    def value(self, name):
        return self.field(name)["attrs"].get("value", "")

    def selected_category(self):
        chosen = [
            e["attrs"].get("value", "")
            for e in self.all("option")
            if "selected" in e["attrs"]
        ]
        assert len(chosen) <= 1
        return chosen[0] if chosen else ""

    def links(self, label):
        return [
            e["attrs"].get("href")
            for e in self.all("a")
            if " ".join(e["text"].split()) == label
        ]

    def class_text(self, name):
        return " ".join(
            " ".join(e["text"].split())
            for e in self.elements
            if name in e["attrs"].get("class", "").split()
        )


def get_html(client, path, **params):
    response = client.get(path, query_string=params)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def categories_shown(markup):
    return re.findall(r'<progress[^>]*aria-label="(\w+)"', markup)


def assert_rejected(client, form, message):
    """The form is shown again with exactly `message` and nothing is saved."""
    before = all_expenses()

    response = client.post(URL, data=form)

    assert response.status_code == 200
    markup = response.get_data(as_text=True)
    assert message in markup
    assert sum(markup.count(error) for error in ERRORS) == 1
    assert SUCCESS not in markup
    assert all_expenses() == before
    return markup


def assert_saved(client, users, form):
    """Post the form, expect success and return the one new row."""
    before = all_expenses()

    response = client.post(URL, data=form)

    assert response.status_code == 302
    assert response.headers["Location"] == "/profile"
    after = all_expenses()
    assert after[:-1] == before
    assert len(after) == len(before) + 1
    assert after[-1]["user_id"] == users["empty"]
    return after[-1]


# Access

@pytest.mark.parametrize("method", ["get", "post"])
def test_add_expense_signed_out_redirects_to_login(client, method):
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(client, method)(URL, data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


def test_view_form_signed_out_lands_on_login_page(client):
    response = client.get(URL, follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/login"


def test_add_expense_signed_out_with_user_id_field_saves_nothing(client, users):
    before = all_expenses()

    response = client.post(URL, data=valid_form(user_id=str(users["demo"])))

    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
def test_add_expense_after_logout_redirects_to_login(asha, method):
    asha.get("/logout")
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(URL, data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("case", ["unknown_id", "deleted_user"])
def test_add_expense_missing_session_user_clears_session_and_redirects(
    asha, users, method, case
):
    if case == "unknown_id":
        with asha.session_transaction() as session:
            session["user_id"] = 9999
    else:
        run_sql("DELETE FROM users WHERE id = ?", (users["empty"],))
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(URL, data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    with asha.session_transaction() as session:
        assert "user_id" not in session
    assert all_expenses() == before


# Profile link

def test_view_profile_signed_in_has_add_expense_link_to_form(asha):
    links = Page(get_html(asha, "/profile")).links("Add expense")

    assert links == [URL]
    assert asha.get(links[0]).status_code == 200


# The empty form

def test_view_form_signed_in_shows_base_layout_without_errors(asha):
    markup = get_html(asha, URL)

    assert 'class="nav-user">Asha Rao</a>' in markup
    assert not any(error in markup for error in ERRORS)
    assert not re.search(r"<style\b|\sstyle=", markup)


def test_view_form_posts_to_add_expense(asha):
    forms = Page(get_html(asha, URL)).all("form")
    posting = [
        f for f in forms if f["attrs"].get("method", "").lower() == "post"
    ]

    assert len(posting) == 1
    assert posting[0]["attrs"].get("action", "") in ("", URL)


def test_view_form_amount_field_has_number_limits(asha):
    attrs = Page(get_html(asha, URL)).field("amount")["attrs"]

    assert attrs["type"] == "number"
    assert attrs["min"] == "0.01"
    assert attrs["max"] == "10000000"
    assert attrs["step"] == "0.01"
    assert "required" in attrs
    assert attrs.get("value", "") == ""


def test_view_form_category_list_has_empty_option_then_all_seven(asha):
    page = Page(get_html(asha, URL))
    options = page.all("option")

    assert page.field("category")["tag"] == "select"
    assert "required" in page.field("category")["attrs"]
    assert options[0]["attrs"].get("value") == ""
    assert options[0]["text"].strip() == "Choose a category"
    values = [o["attrs"].get("value", o["text"].strip()) for o in options[1:]]
    assert sorted(values) == sorted(CATEGORIES)
    assert page.selected_category() == ""


def test_view_form_date_is_today_and_cannot_be_later(asha):
    attrs = Page(get_html(asha, URL)).field("date")["attrs"]

    assert attrs["type"] == "date"
    assert attrs["value"] == today()
    assert attrs["max"] == today()
    assert "required" in attrs


def test_view_form_description_is_optional_text_up_to_200(asha):
    markup = get_html(asha, URL)
    attrs = Page(markup).field("description")["attrs"]

    assert attrs.get("type", "text") == "text"
    assert attrs["maxlength"] == "200"
    assert "required" not in attrs
    assert attrs.get("value", "") == ""
    assert "optional" in markup.lower()


def test_view_form_has_submit_button_and_cancel_link(asha):
    page = Page(get_html(asha, URL))
    submits = [
        " ".join(b["text"].split())
        for b in page.all("button")
        if b["attrs"].get("type", "submit") == "submit"
    ] + [
        i["attrs"].get("value")
        for i in page.all("input")
        if i["attrs"].get("type") == "submit"
    ]

    assert "Add expense" in submits
    assert page.links("Cancel") == ["/profile"]


@pytest.mark.parametrize(
    "method, form",
    [("get", None), ("post", {"amount": ""})],
    ids=["empty_form", "error_form"],
)
def test_view_form_signed_in_is_not_cached(asha, method, form):
    response = getattr(asha, method)(URL, data=form)

    assert response.headers["Cache-Control"] == "no-store"


# Saving

def test_add_expense_valid_input_saves_the_row(asha, users):
    row = assert_saved(asha, users, valid_form())

    assert row["amount"] == 12.5
    assert row["category"] == "Food"
    assert row["date"] == today()
    assert row["description"] == "Lunch"


def test_add_expense_valid_input_flashes_success_category(asha):
    asha.post(URL, data=valid_form())

    with asha.session_transaction() as session:
        assert session["_flashes"] == [("success", SUCCESS)]


def test_add_expense_valid_input_shows_success_message_once(asha):
    response = asha.post(URL, data=valid_form(), follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/profile"
    assert response.request.query_string == b""
    markup = response.get_data(as_text=True)
    page = Page(markup)
    assert SUCCESS in page.class_text("profile-success")
    assert SUCCESS not in page.class_text("profile-filter-error")
    assert not re.search(r"<style\b|\sstyle=", markup)
    assert SUCCESS not in get_html(asha, "/profile")


def test_view_profile_reversed_dates_keeps_the_filter_error_style(asha):
    page = Page(
        get_html(asha, "/profile", date_from=days_ago(1), date_to=days_ago(5))
    )

    assert FILTER_ERROR in page.class_text("profile-filter-error")
    assert FILTER_ERROR not in page.class_text("profile-success")


@pytest.mark.parametrize("category", CATEGORIES)
def test_add_expense_each_category_is_accepted(asha, users, category):
    row = assert_saved(asha, users, valid_form(category=category))

    assert row["category"] == category


@pytest.mark.parametrize(
    "typed, stored",
    [
        ("0.01", 0.01),
        ("0.006", 0.01),
        ("12", 12),
        ("12.344", 12.34),
        ("12.346", 12.35),
        ("1e3", 1000),
        ("10000000", 10_000_000),
        ("10000000.004", 10_000_000),
    ],
)
def test_add_expense_valid_amount_is_stored_rounded(asha, users, typed, stored):
    row = assert_saved(asha, users, valid_form(amount=typed))

    assert row["amount"] == stored


@pytest.mark.parametrize(
    "typed, stored",
    [
        ("2000-01-01", "2000-01-01"),
        ("2024-02-29", "2024-02-29"),
        (f"{date.today().year - 1}-1-5", f"{date.today().year - 1}-01-05"),
    ],
    ids=["old", "leap_day", "unpadded"],
)
def test_add_expense_past_date_is_stored_as_iso(asha, users, typed, stored):
    row = assert_saved(asha, users, valid_form(date=typed))

    assert row["date"] == stored


def test_add_expense_padded_values_are_stripped(asha, users):
    form = {
        "amount": "  12.50  ",
        "category": "  Food  ",
        "date": f"  {today()}  ",
        "description": "  Lunch  ",
    }

    row = assert_saved(asha, users, form)

    assert (row["amount"], row["category"], row["date"], row["description"]) == (
        12.5, "Food", today(), "Lunch",
    )


@pytest.mark.parametrize("description", ["", "   ", None],
                         ids=["empty", "spaces", "missing"])
def test_add_expense_without_description_stores_null(asha, users, description):
    form = valid_form(description=description)
    if description is None:
        del form["description"]

    row = assert_saved(asha, users, form)

    assert row["description"] is None
    markup = get_html(asha, "/profile")
    assert "₹12.50" in markup
    assert "None" not in markup


@pytest.mark.parametrize(
    "description",
    ["x" * 200, "  " + "x" * 200 + "  "],
    ids=["exactly_200", "200_after_stripping"],
)
def test_add_expense_description_of_200_characters_is_saved(
    asha, users, description
):
    row = assert_saved(asha, users, valid_form(description=description))

    assert row["description"] == "x" * 200


@pytest.mark.parametrize(
    "description",
    [
        "' OR '1'='1",
        "Lunch'); DROP TABLE expenses;--",
        "<script>alert(1)</script>",
        "Chai और समोसा",
    ],
    ids=["or_true", "drop_table", "script", "unicode"],
)
def test_add_expense_hostile_description_is_stored_as_text(
    asha, users, description
):
    row = assert_saved(asha, users, valid_form(description=description))

    assert row["description"] == description
    assert "<script>alert(1)</script>" not in get_html(asha, "/profile")


# Validation

@pytest.mark.parametrize(
    "amount",
    [
        "", "   ", "0", "0.00", "0.004", "-0.01", "-5", "10000000.006",
        "10000000.01", "10000001", "abc", "12abc", "1,000", "nan", "NaN",
        "inf", "-inf", "Infinity", "1e309", "9" * 10_000, "x" * 10_000,
        "' OR '1'='1", "1; DROP TABLE expenses;--",
    ],
    ids=[
        "empty", "spaces", "zero", "zero_decimals", "rounds_to_zero",
        "negative_cent", "negative", "rounds_over_max", "just_over_max",
        "over_max", "words", "trailing_letters", "comma", "nan", "nan_mixed",
        "inf", "negative_inf", "infinity", "overflow", "very_long_digits",
        "very_long_text", "or_true", "drop_table",
    ],
)
def test_add_expense_bad_amount_shows_error_and_saves_nothing(asha, amount):
    assert_rejected(asha, valid_form(amount=amount), AMOUNT_ERROR)


@pytest.mark.parametrize(
    "category",
    [
        "", "   ", "food", "FOOD", "Groceries", "x" * 10_000, "' OR '1'='1",
        "Food'; DROP TABLE expenses;--", "<script>alert(1)</script>",
    ],
    ids=[
        "empty", "spaces", "lower_case", "upper_case", "unknown", "very_long",
        "or_true", "drop_table", "script",
    ],
)
def test_add_expense_bad_category_shows_error_and_saves_nothing(asha, category):
    markup = assert_rejected(asha, valid_form(category=category), CATEGORY_ERROR)

    assert "<script>alert(1)</script>" not in markup


@pytest.mark.parametrize(
    "day",
    [
        "", "   ", "not-a-date", "2026-02-30", "2025-02-29", "2026-13-01",
        "01-12-2025", "2025/12/01", "20251201", "2025-12-01 10:00:00",
        days_ago(-1), "9999-12-31", "x" * 10_000, "' OR '1'='1",
        "2025-12-01'; DROP TABLE expenses;--", "<script>alert(1)</script>",
    ],
    ids=[
        "empty", "spaces", "words", "impossible_day", "not_leap_year",
        "impossible_month", "day_first", "slashes", "no_separators",
        "with_time", "tomorrow", "far_future", "very_long", "or_true",
        "drop_table", "script",
    ],
)
def test_add_expense_bad_date_shows_error_and_saves_nothing(asha, day):
    markup = assert_rejected(asha, valid_form(date=day), DATE_ERROR)

    assert "<script>alert(1)</script>" not in markup


@pytest.mark.parametrize(
    "description",
    ["x" * 201, "x" * 10_000, "' OR '1'='1" * 50],
    ids=["201", "very_long", "long_injection"],
)
def test_add_expense_long_description_shows_error_and_saves_nothing(
    asha, description
):
    assert_rejected(
        asha, valid_form(description=description), DESCRIPTION_ERROR
    )


@pytest.mark.parametrize(
    "field, message",
    [
        ("amount", AMOUNT_ERROR),
        ("category", CATEGORY_ERROR),
        ("date", DATE_ERROR),
    ],
)
def test_add_expense_missing_required_field_shows_error(asha, field, message):
    form = valid_form()
    del form[field]

    assert_rejected(asha, form, message)


@pytest.mark.parametrize(
    "changes, message",
    [
        (
            {"amount": "0", "category": "", "date": "", "description": "x" * 201},
            AMOUNT_ERROR,
        ),
        (
            {"category": "", "date": "", "description": "x" * 201},
            CATEGORY_ERROR,
        ),
        ({"date": "", "description": "x" * 201}, DATE_ERROR),
    ],
    ids=["amount_first", "category_second", "date_third"],
)
def test_add_expense_several_bad_fields_shows_first_error_only(
    asha, changes, message
):
    assert_rejected(asha, valid_form(**changes), message)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"amount": "-5"}, AMOUNT_ERROR),
        ({"amount": "abc"}, AMOUNT_ERROR),
        ({"category": ""}, CATEGORY_ERROR),
        ({"date": days_ago(-1)}, DATE_ERROR),
        ({"date": "not-a-date"}, DATE_ERROR),
        ({"description": "x" * 201}, DESCRIPTION_ERROR),
        ({"amount": "0", "description": 'say "hi" <b>'}, AMOUNT_ERROR),
    ],
    ids=[
        "negative_amount", "word_amount", "no_category", "future_date",
        "word_date", "long_description", "quoted_description",
    ],
)
def test_add_expense_after_error_keeps_typed_values(asha, changes, message):
    form = valid_form(date=days_ago(3), description="Team lunch")
    form.update(changes)

    page = Page(assert_rejected(asha, form, message))

    assert page.value("amount") == form["amount"]
    assert page.selected_category() == form["category"]
    assert page.value("date") == form["date"]
    assert page.value("description") == form["description"]


# The new expense on the profile

def test_add_expense_updates_totals_history_and_breakdown(asha):
    asha.post(URL, data=valid_form(amount="100", description="new-food"))
    asha.post(
        URL,
        data=valid_form(amount="20.50", category="Bills", description="new-bill"),
    )

    markup = get_html(asha, "/profile")

    assert "₹120.50" in markup
    assert '<span class="profile-value">2</span>' in markup
    assert '<span class="profile-value">Food</span>' in markup
    assert ">new-food</td>" in markup
    assert ">new-bill</td>" in markup
    assert sorted(categories_shown(markup)) == ["Bills", "Food"]


def test_add_expense_older_than_ten_newest_counts_but_is_not_listed(asha, users):
    for _ in range(10):
        insert_expense(users["empty"], 10, days_ago(1), "newer")

    asha.post(
        URL,
        data=valid_form(
            amount="5", category="Health", date=days_ago(30), description="older"
        ),
    )

    markup = get_html(asha, "/profile")
    assert "₹105.00" in markup
    assert '<span class="profile-value">11</span>' in markup
    assert "Health" in categories_shown(markup)
    assert ">older</td>" not in markup


@pytest.mark.parametrize(
    "start, end, listed",
    [(50, 30, True), (20, 0, False)],
    ids=["inside_range", "outside_range"],
)
def test_add_expense_new_row_respects_date_filter(asha, start, end, listed):
    asha.post(URL, data=valid_form(date=days_ago(40), description="dated"))

    markup = get_html(
        asha, "/profile", date_from=days_ago(start), date_to=days_ago(end)
    )

    assert (">dated</td>" in markup) is listed


# Ownership

@pytest.mark.parametrize("where", ["form", "query_string"])
def test_add_expense_given_another_user_id_saves_for_signed_in_user(
    asha, users, where
):
    theirs = expenses_of(users["demo"])
    form = valid_form()
    url = URL
    if where == "form":
        form["user_id"] = str(users["demo"])
    else:
        url = f"{URL}?user_id={users['demo']}"

    response = asha.post(url, data=form)

    assert response.status_code == 302
    assert len(expenses_of(users["empty"])) == 1
    assert expenses_of(users["demo"]) == theirs


def test_add_expense_is_not_visible_to_another_user(asha):
    asha.post(URL, data=valid_form(description="asha-only"))
    other = asha.application.test_client()
    sign_in(other, "demo@spendly.com", "demo123")

    markup = get_html(other, "/profile")

    assert "asha-only" not in markup
    assert "₹12.50" not in markup
    assert "₹373.54" in markup
    assert SUCCESS not in markup


# create_expense

def test_create_expense_valid_values_inserts_row_and_returns_id(users):
    before = all_expenses()

    first = db.create_expense(users["empty"], 9.99, "Food", "2026-01-05", "a")
    second = db.create_expense(users["empty"], 1, "Bills", "2026-01-06", None)

    assert first != second
    assert len(all_expenses()) == len(before) + 2
    rows = {row["id"]: row for row in expenses_of(users["empty"])}
    assert rows[first]["amount"] == 9.99
    assert rows[first]["category"] == "Food"
    assert rows[first]["date"] == "2026-01-05"
    assert rows[first]["description"] == "a"
    assert rows[second]["description"] is None


@pytest.mark.parametrize("known_user", [True, False], ids=["success", "failure"])
def test_create_expense_always_closes_the_connection(
    users, monkeypatch, known_user
):
    real_get_db = db.get_db
    opened = []

    def recording_get_db():
        conn = real_get_db()
        opened.append(conn)
        return conn

    before = all_expenses()
    monkeypatch.setattr(db, "get_db", recording_get_db)
    args = (9.99, "Food", "2026-01-05", "a")

    if known_user:
        db.create_expense(users["empty"], *args)
    else:
        # The foreign key on user_id rejects an owner that does not exist.
        with pytest.raises(sqlite3.IntegrityError):
            db.create_expense(9999, *args)

    monkeypatch.setattr(db, "get_db", real_get_db)
    assert opened
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    assert len(all_expenses()) == len(before) + int(known_user)


# Styling rules

@pytest.mark.parametrize("name", ["add_expense.css", "profile.css"])
def test_view_stylesheet_has_no_hardcoded_hex_colours(name):
    css = Path(__file__).parents[1] / "static" / "css" / name

    # Only property values are checked, so id selectors are not mistaken for colours.
    values = re.findall(r":([^;{}]*)[;}]", css.read_text(encoding="utf-8"))

    assert not [v for v in values if re.search(r"#[0-9a-fA-F]{3,8}\b", v)]
