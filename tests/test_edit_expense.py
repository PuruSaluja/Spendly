"""Tests for editing an expense (Step 8)."""

import re
import sqlite3
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

import pytest

from database import db
from database.queries import get_recent_transactions

CATEGORIES = (
    "Bills",
    "Shopping",
    "Food",
    "Health",
    "Entertainment",
    "Transport",
    "Other",
)

# The edit form uses the same checks, and so the same messages, as adding.
AMOUNT_ERROR = "Enter an amount from 0.01 to 10,000,000."
CATEGORY_ERROR = "Choose a category."
DATE_ERROR = "Enter a valid date that is not in the future."
DESCRIPTION_ERROR = "Description must be 200 characters or fewer."
ERRORS = (AMOUNT_ERROR, CATEGORY_ERROR, DATE_ERROR, DESCRIPTION_ERROR)
SUCCESS = "Expense updated."

CREATED_AT = "2020-01-01 00:00:00"
MISSING_ID = 9999

VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "track",
    "wbr",
}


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


def expense_row(expense_id):
    (row,) = run_sql("SELECT * FROM expenses WHERE id = ?", (expense_id,))
    return row


def insert_expense(user_id, amount, day, description, category="Food"):
    """Insert a row with an old created_at, so a rewrite of it would show."""
    conn = db.get_db()
    try:
        with conn:
            return conn.execute(
                "INSERT INTO expenses "
                "(user_id, amount, category, date, description, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, amount, category, day, description, CREATED_AT),
            ).lastrowid
    finally:
        conn.close()


# Fixtures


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


@pytest.fixture
def expense(users):
    """The id of the expense of Asha's that the tests edit."""
    return insert_expense(
        users["empty"], 12.5, days_ago(3), "Team lunch", category="Bills"
    )


@pytest.fixture
def theirs(users):
    """One of the demo user's expenses."""
    return expenses_of(users["demo"])[0]


# Page helpers


def today():
    return date.today().isoformat()


def days_ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def shown_date(day):
    """A stored date as the history table writes it."""
    return date.fromisoformat(day).strftime("%d %b %Y")


def url_of(expense_id):
    return f"/expenses/{expense_id}/edit"


def sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


def valid_form(**changes):
    form = {
        "amount": "45.75",
        "category": "Health",
        "date": days_ago(1),
        "description": "Pharmacy",
    }
    form.update(changes)
    return form


def squash(text):
    return " ".join(text.split())


class Page(HTMLParser):
    """Collect the elements of a page with their attributes, text and parents."""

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
            "parents": list(self.open),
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

    def inside(self, parent, *tags):
        return [
            e
            for e in self.elements
            if e["tag"] in tags and any(p is parent for p in e["parents"])
        ]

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
            e["attrs"].get("href") for e in self.all("a") if squash(e["text"]) == label
        ]

    def class_text(self, name):
        return " ".join(
            squash(e["text"])
            for e in self.elements
            if name in e["attrs"].get("class", "").split()
        )

    def history(self):
        """The table that has the Actions column."""
        tables = [
            table
            for table in self.all("table")
            if any(squash(th["text"]) == "Actions" for th in self.inside(table, "th"))
        ]
        assert len(tables) == 1, "expected one table with an Actions column"
        return tables[0]

    def history_rows(self):
        """The cells of each data row of the history table."""
        rows = [self.inside(tr, "td") for tr in self.inside(self.history(), "tr")]
        return [cells for cells in rows if cells]

    def accessible_name(self, element):
        """The name that aria-labelledby gives an element."""
        ids = element["attrs"].get("aria-labelledby", "").split()
        assert ids, "expected aria-labelledby"
        parts = []
        for wanted in ids:
            found = [e for e in self.elements if e["attrs"].get("id") == wanted]
            assert len(found) == 1, f"expected one element with id {wanted}"
            parts.append(squash(found[0]["text"]))
        return " ".join(parts)


def get_html(client, path, **params):
    response = client.get(path, query_string=params)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def categories_shown(markup):
    return re.findall(r'<progress[^>]*aria-label="(\w+)"', markup)


def edit_links(page):
    return [a for a in page.all("a") if squash(a["text"]) == "Edit"]


def assert_rejected(client, expense_id, form, message):
    """The form is shown again with exactly `message` and nothing changes."""
    before = all_expenses()

    response = client.post(url_of(expense_id), data=form)

    assert response.status_code == 200
    markup = response.get_data(as_text=True)
    assert message in markup
    assert sum(markup.count(error) for error in ERRORS) == 1
    assert SUCCESS not in markup
    assert all_expenses() == before
    return markup


def assert_updated(client, expense_id, form):
    """Post the form, expect success and return the changed row.

    Only the four editable fields of that one row may differ afterwards.
    """
    before = all_expenses()

    response = client.post(url_of(expense_id), data=form)

    assert response.status_code == 302
    assert response.headers["Location"] == "/profile"
    after = all_expenses()
    assert len(after) == len(before)
    assert [r for r in after if r["id"] != expense_id] == [
        r for r in before if r["id"] != expense_id
    ]
    old = next(r for r in before if r["id"] == expense_id)
    new = next(r for r in after if r["id"] == expense_id)
    for kept in ("id", "user_id", "created_at"):
        assert new[kept] == old[kept]
    return new


def track_connections(monkeypatch):
    opened = []
    real_get_db = db.get_db

    def recording_get_db():
        conn = real_get_db()
        opened.append(conn)
        return conn

    monkeypatch.setattr(db, "get_db", recording_get_db)
    return opened


def assert_all_closed(opened):
    assert opened
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


# get_expense


def test_get_expense_own_expense_returns_the_row(users, expense):
    row = db.get_expense(expense, users["empty"])

    assert dict(row) == {
        "id": expense,
        "amount": 12.5,
        "category": "Bills",
        "date": days_ago(3),
        "description": "Team lunch",
    }


def test_get_expense_wrong_user_returns_none(users, expense):
    assert db.get_expense(expense, users["demo"]) is None


def test_get_expense_missing_id_returns_none(users):
    assert db.get_expense(MISSING_ID, users["empty"]) is None


@pytest.mark.parametrize(
    "bad",
    ["", "1 OR 1=1", "1; DROP TABLE expenses;--", "' OR '1'='1", "9" * 10_000],
    ids=["empty", "or_true", "drop_table", "quoted_or", "very_long"],
)
@pytest.mark.parametrize("which", ["expense_id", "user_id"])
def test_get_expense_hostile_id_returns_none(users, expense, which, bad):
    ids = {"expense_id": expense, "user_id": users["empty"]}
    ids[which] = bad
    before = all_expenses()

    assert db.get_expense(**ids) is None
    assert all_expenses() == before


@pytest.mark.parametrize("found", [True, False], ids=["row", "none"])
def test_get_expense_after_return_has_closed_its_connection(
    users, expense, monkeypatch, found
):
    opened = track_connections(monkeypatch)

    db.get_expense(expense if found else MISSING_ID, users["empty"])

    assert_all_closed(opened)


# update_expense


def test_update_expense_own_expense_changes_only_the_four_fields(users, expense):
    others = [r for r in all_expenses() if r["id"] != expense]

    db.update_expense(expense, users["empty"], 99.0, "Shopping", "2024-02-29", "Shoes")

    assert expense_row(expense) == {
        "id": expense,
        "user_id": users["empty"],
        "amount": 99.0,
        "category": "Shopping",
        "date": "2024-02-29",
        "description": "Shoes",
        "created_at": CREATED_AT,
    }
    assert [r for r in all_expenses() if r["id"] != expense] == others


def test_update_expense_none_description_stores_null(users, expense):
    db.update_expense(expense, users["empty"], 99.0, "Food", "2024-02-29", None)

    assert expense_row(expense)["description"] is None


@pytest.mark.parametrize("case", ["wrong_user", "missing_id"])
def test_update_expense_without_a_matching_row_changes_nothing(users, expense, case):
    target = expense if case == "wrong_user" else MISSING_ID
    owner = users["demo"] if case == "wrong_user" else users["empty"]
    before = all_expenses()

    db.update_expense(target, owner, 99.0, "Food", "2024-02-29", "stolen")

    assert all_expenses() == before


@pytest.mark.parametrize(
    "bad",
    ["", "1 OR 1=1", "1; DROP TABLE expenses;--", "' OR '1'='1", "9" * 10_000],
    ids=["empty", "or_true", "drop_table", "quoted_or", "very_long"],
)
@pytest.mark.parametrize("which", ["expense_id", "user_id"])
def test_update_expense_hostile_id_changes_nothing(users, expense, which, bad):
    ids = {"expense_id": expense, "user_id": users["empty"]}
    ids[which] = bad
    before = all_expenses()

    db.update_expense(
        **ids, amount=99.0, category="Food", date="2024-02-29", description="x"
    )

    assert all_expenses() == before


@pytest.mark.parametrize(
    "text",
    ["", "x" * 10_000, "' OR '1'='1", "a', amount = 0 --"],
    ids=["empty", "very_long", "or_true", "extra_assignment"],
)
def test_update_expense_hostile_description_is_stored_as_text(users, expense, text):
    db.update_expense(expense, users["empty"], 99.0, "Food", "2024-02-29", text)

    row = expense_row(expense)
    assert row["description"] == text
    assert row["amount"] == 99.0


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_update_expense_always_closes_the_connection(
    users, expense, monkeypatch, fails
):
    real_get_db = db.get_db
    before = all_expenses()
    opened = track_connections(monkeypatch)
    args = (expense, users["empty"], 99.0, "Food", "2024-02-29")

    if fails:
        # SQLite cannot bind a plain object, so the update itself raises.
        with pytest.raises(sqlite3.Error):
            db.update_expense(*args, object())
    else:
        db.update_expense(*args, "ok")

    monkeypatch.setattr(db, "get_db", real_get_db)
    assert_all_closed(opened)
    assert (all_expenses() == before) is fails


# get_recent_transactions


@pytest.mark.parametrize("filtered", [False, True], ids=["all_time", "date_range"])
def test_get_recent_transactions_user_with_expenses_includes_each_id(users, filtered):
    ids = {
        "older": insert_expense(users["empty"], 10, days_ago(5), "older"),
        "newer": insert_expense(users["empty"], 20, days_ago(1), "newer"),
    }
    bounds = {"date_from": days_ago(10), "date_to": today()} if filtered else {}

    rows = get_recent_transactions(users["empty"], **bounds)

    assert {row["description"]: row["id"] for row in rows} == ids


# Access


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("target", ["existing", "missing"])
def test_edit_expense_signed_out_redirects_to_login(client, expense, method, target):
    url = url_of(expense if target == "existing" else MISSING_ID)
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(client, method)(url, data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


def test_view_first_expense_signed_out_lands_on_login_page(client):
    response = client.get("/expenses/1/edit", follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/login"


@pytest.mark.parametrize("method", ["get", "post"])
def test_edit_expense_after_logout_redirects_to_login(asha, expense, method):
    asha.get("/logout")
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(url_of(expense), data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
def test_edit_expense_missing_session_user_clears_session_and_redirects(
    asha, expense, method
):
    with asha.session_transaction() as session:
        session["user_id"] = MISSING_ID
        session["leftover"] = "x"
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(url_of(expense), data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    with asha.session_transaction() as session:
        assert "user_id" not in session
        assert "leftover" not in session
    assert all_expenses() == before


# Another user's expense, and ids that do not exist


@pytest.mark.parametrize(
    "method, changes",
    [("get", None), ("post", {}), ("post", {"amount": "0"})],
    ids=["get", "valid_post", "invalid_post"],
)
def test_edit_expense_of_another_user_returns_404(asha, theirs, method, changes):
    before = all_expenses()
    data = None if changes is None else valid_form(**changes)

    response = getattr(asha, method)(url_of(theirs["id"]), data=data)

    assert response.status_code == 404
    assert theirs["description"] not in response.get_data(as_text=True)
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize(
    "bad_id",
    ["0", str(MISSING_ID), "-1", "abc", "1 OR 1=1", "1;DROP TABLE expenses"],
    ids=["zero", "unused", "negative", "words", "or_true", "drop_table"],
)
def test_edit_expense_missing_id_returns_404(asha, expense, method, bad_id):
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(url_of(bad_id), data=data)

    assert response.status_code == 404
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
def test_edit_expense_very_large_id_returns_404(asha, expense, method):
    # Larger than SQLite's biggest integer: still just an id that does not exist.
    before = all_expenses()
    data = valid_form() if method == "post" else None

    response = getattr(asha, method)(url_of("9" * 30), data=data)

    assert response.status_code == 404
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["get", "post"])
def test_edit_expense_other_users_and_missing_ids_look_the_same(asha, theirs, method):
    data = valid_form() if method == "post" else None

    other = getattr(asha, method)(url_of(theirs["id"]), data=data)
    missing = getattr(asha, method)(url_of(MISSING_ID), data=data)

    assert other.status_code == missing.status_code == 404
    assert other.get_data() == missing.get_data()


# The filled form


def test_view_form_own_expense_shows_current_values(asha, expense):
    page = Page(get_html(asha, url_of(expense)))

    assert page.value("amount") == "12.50"
    assert page.selected_category() == "Bills"
    assert page.value("date") == days_ago(3)
    assert page.value("description") == "Team lunch"


@pytest.mark.parametrize(
    "amount, shown",
    [(40, "40.00"), (0.01, "0.01"), (7.1, "7.10"), (10_000_000, "10000000.00")],
)
def test_view_form_amount_is_shown_with_two_decimals(asha, users, amount, shown):
    expense_id = insert_expense(users["empty"], amount, days_ago(1), "a")

    page = Page(get_html(asha, url_of(expense_id)))

    assert page.value("amount") == shown


@pytest.mark.parametrize("category", CATEGORIES)
def test_view_form_stored_category_is_selected(asha, users, category):
    expense_id = insert_expense(users["empty"], 1, days_ago(1), "a", category)

    page = Page(get_html(asha, url_of(expense_id)))

    assert page.selected_category() == category


def test_view_form_null_description_is_empty(asha, users):
    expense_id = insert_expense(users["empty"], 1, days_ago(1), None)

    markup = get_html(asha, url_of(expense_id))

    assert Page(markup).value("description") == ""
    assert "None" not in markup


@pytest.mark.parametrize(
    "description",
    ["x" * 200, 'say "hi" & <script>alert(1)</script>', "' OR '1'='1"],
    ids=["200_characters", "html", "or_true"],
)
def test_view_form_unusual_description_is_shown_safely(asha, users, description):
    expense_id = insert_expense(users["empty"], 1, days_ago(1), description)

    markup = get_html(asha, url_of(expense_id))

    assert Page(markup).value("description") == description
    assert "<script>alert(1)</script>" not in markup


def test_view_form_has_same_fields_and_limits_as_adding(asha, expense):
    page = Page(get_html(asha, url_of(expense)))

    amount = page.field("amount")["attrs"]
    assert amount["type"] == "number"
    assert amount["min"] == "0.01"
    assert amount["max"] == "10000000"
    assert amount["step"] == "0.01"
    assert "required" in amount

    assert page.field("category")["tag"] == "select"
    assert "required" in page.field("category")["attrs"]
    values = [o["attrs"].get("value", "") for o in page.all("option")]
    assert sorted(v for v in values if v) == sorted(CATEGORIES)

    day = page.field("date")["attrs"]
    assert day["type"] == "date"
    assert day["max"] == today()
    assert "required" in day

    description = page.field("description")["attrs"]
    assert description.get("type", "text") == "text"
    assert description["maxlength"] == "200"
    assert "required" not in description


def test_view_form_has_title_save_button_and_cancel_link(asha, expense):
    page = Page(get_html(asha, url_of(expense)))
    headings = [squash(e["text"]) for e in page.all("h1") + page.all("title")]

    assert any("Edit expense" in heading for heading in headings)
    assert "Save changes" in [squash(b["text"]) for b in page.all("button")]
    assert page.links("Cancel") == ["/profile"]


def test_view_form_posts_to_the_same_expense(asha, expense):
    page = Page(get_html(asha, url_of(expense)))

    forms = [
        f for f in page.all("form") if f["attrs"].get("method", "").lower() == "post"
    ]

    assert len(forms) == 1
    assert forms[0]["attrs"].get("action") == url_of(expense)


def test_view_form_uses_base_layout_and_add_expense_styles(asha, expense):
    markup = get_html(asha, url_of(expense))
    stylesheets = [e["attrs"].get("href", "") for e in Page(markup).all("link")]

    assert 'class="nav-user">Asha Rao</a>' in markup
    assert any("css/add_expense.css" in href for href in stylesheets)
    assert not any(error in markup for error in ERRORS)
    assert not re.search(r"<style\b|\sstyle=", markup)


def test_view_form_leaves_the_expense_unchanged(asha, expense):
    before = all_expenses()

    get_html(asha, url_of(expense))

    assert all_expenses() == before


@pytest.mark.parametrize(
    "method, form",
    [("get", None), ("post", {"amount": ""})],
    ids=["filled_form", "error_form"],
)
def test_view_form_signed_in_is_not_cached(asha, expense, method, form):
    response = getattr(asha, method)(url_of(expense), data=form)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


# Saving


def test_edit_expense_valid_data_updates_the_row(asha, expense):
    row = assert_updated(asha, expense, valid_form())

    assert row["amount"] == 45.75
    assert row["category"] == "Health"
    assert row["date"] == days_ago(1)
    assert row["description"] == "Pharmacy"


def test_edit_expense_valid_data_flashes_success_category(asha, expense):
    asha.post(url_of(expense), data=valid_form())

    with asha.session_transaction() as session:
        assert session["_flashes"] == [("success", SUCCESS)]


def test_edit_expense_valid_data_shows_success_message_once(asha, expense):
    response = asha.post(url_of(expense), data=valid_form(), follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/profile"
    assert response.request.query_string == b""
    markup = response.get_data(as_text=True)
    assert SUCCESS in Page(markup).class_text("profile-success")
    assert SUCCESS not in get_html(asha, "/profile")


@pytest.mark.parametrize("description", ["Team lunch", None], ids=["text", "null"])
def test_edit_expense_saved_without_changes_stays_the_same(asha, users, description):
    expense_id = insert_expense(users["empty"], 40, days_ago(3), description)
    page = Page(get_html(asha, url_of(expense_id)))
    form = {
        "amount": page.value("amount"),
        "category": page.selected_category(),
        "date": page.value("date"),
        "description": page.value("description"),
    }
    before = expense_row(expense_id)

    assert assert_updated(asha, expense_id, form) == before


@pytest.mark.parametrize(
    "description", ["", "   ", None], ids=["empty", "spaces", "missing"]
)
def test_edit_expense_without_description_stores_null(asha, expense, description):
    form = valid_form(description=description)
    if description is None:
        del form["description"]

    row = assert_updated(asha, expense, form)

    assert row["description"] is None
    markup = get_html(asha, "/profile")
    assert "Team lunch" not in markup
    assert "None" not in markup


def test_edit_expense_padded_values_are_stripped(asha, expense):
    form = {
        "amount": "  45.75  ",
        "category": "  Health  ",
        "date": f"  {days_ago(1)}  ",
        "description": "  Pharmacy  ",
    }

    row = assert_updated(asha, expense, form)

    assert (row["amount"], row["category"], row["date"], row["description"]) == (
        45.75,
        "Health",
        days_ago(1),
        "Pharmacy",
    )


@pytest.mark.parametrize("category", CATEGORIES)
def test_edit_expense_each_category_is_accepted(asha, expense, category):
    row = assert_updated(asha, expense, valid_form(category=category))

    assert row["category"] == category


@pytest.mark.parametrize(
    "typed, stored",
    [
        ("0.01", 0.01),
        ("0.006", 0.01),
        ("12.346", 12.35),
        ("1e3", 1000),
        ("10000000", 10_000_000),
    ],
)
def test_edit_expense_valid_amount_is_stored_rounded(asha, expense, typed, stored):
    row = assert_updated(asha, expense, valid_form(amount=typed))

    assert row["amount"] == stored


@pytest.mark.parametrize(
    "typed, stored",
    [
        (today(), today()),
        ("2000-01-01", "2000-01-01"),
        ("2024-02-29", "2024-02-29"),
        (f"{date.today().year - 1}-1-5", f"{date.today().year - 1}-01-05"),
    ],
    ids=["today", "old", "leap_day", "unpadded"],
)
def test_edit_expense_valid_date_is_stored_as_iso(asha, expense, typed, stored):
    row = assert_updated(asha, expense, valid_form(date=typed))

    assert row["date"] == stored


@pytest.mark.parametrize(
    "description",
    [
        "x" * 200,
        "' OR '1'='1",
        "Lunch'); DROP TABLE expenses;--",
        "a', user_id = 1 --",
        "<script>alert(1)</script>",
        "Chai और समोसा",
    ],
    ids=["exactly_200", "or_true", "drop_table", "set_owner", "script", "unicode"],
)
def test_edit_expense_unusual_description_is_stored_as_text(asha, expense, description):
    row = assert_updated(asha, expense, valid_form(description=description))

    assert row["description"] == description
    assert "<script>alert(1)</script>" not in get_html(asha, "/profile")


# Validation


@pytest.mark.parametrize(
    "amount",
    [
        "",
        "   ",
        "0",
        "0.004",
        "-5",
        "abc",
        "1,000",
        "nan",
        "inf",
        "-inf",
        "1e309",
        "10000000.01",
        "10000001",
        "x" * 10_000,
        "' OR '1'='1",
        "1; DROP TABLE expenses;--",
    ],
    ids=[
        "empty",
        "spaces",
        "zero",
        "rounds_to_zero",
        "negative",
        "words",
        "comma",
        "nan",
        "inf",
        "negative_inf",
        "overflow",
        "just_over_max",
        "over_max",
        "very_long",
        "or_true",
        "drop_table",
    ],
)
def test_edit_expense_bad_amount_shows_error_and_changes_nothing(asha, expense, amount):
    assert_rejected(asha, expense, valid_form(amount=amount), AMOUNT_ERROR)


@pytest.mark.parametrize(
    "category",
    [
        "",
        "   ",
        "food",
        "Groceries",
        "x" * 10_000,
        "' OR '1'='1",
        "Food'; DROP TABLE expenses;--",
        "<script>alert(1)</script>",
    ],
    ids=[
        "empty",
        "spaces",
        "lower_case",
        "unknown",
        "very_long",
        "or_true",
        "drop_table",
        "script",
    ],
)
def test_edit_expense_bad_category_shows_error_and_changes_nothing(
    asha, expense, category
):
    markup = assert_rejected(
        asha, expense, valid_form(category=category), CATEGORY_ERROR
    )

    assert "<script>alert(1)</script>" not in markup


@pytest.mark.parametrize(
    "day",
    [
        "",
        "   ",
        "not-a-date",
        "2025-02-29",
        "2026-13-01",
        "01-12-2025",
        "2025-12-01 10:00:00",
        days_ago(-1),
        "9999-12-31",
        "x" * 10_000,
        "' OR '1'='1",
        "2025-12-01'; DROP TABLE expenses;--",
        "<script>alert(1)</script>",
    ],
    ids=[
        "empty",
        "spaces",
        "words",
        "not_leap_year",
        "impossible_month",
        "day_first",
        "with_time",
        "tomorrow",
        "far_future",
        "very_long",
        "or_true",
        "drop_table",
        "script",
    ],
)
def test_edit_expense_bad_date_shows_error_and_changes_nothing(asha, expense, day):
    markup = assert_rejected(asha, expense, valid_form(date=day), DATE_ERROR)

    assert "<script>alert(1)</script>" not in markup


@pytest.mark.parametrize(
    "description",
    ["x" * 201, "x" * 10_000, "' OR '1'='1" * 50],
    ids=["201", "very_long", "long_injection"],
)
def test_edit_expense_long_description_shows_error_and_changes_nothing(
    asha, expense, description
):
    assert_rejected(
        asha, expense, valid_form(description=description), DESCRIPTION_ERROR
    )


@pytest.mark.parametrize(
    "field, message",
    [
        ("amount", AMOUNT_ERROR),
        ("category", CATEGORY_ERROR),
        ("date", DATE_ERROR),
    ],
)
def test_edit_expense_missing_required_field_shows_error(asha, expense, field, message):
    form = valid_form()
    del form[field]

    assert_rejected(asha, expense, form, message)


def test_edit_expense_every_field_bad_shows_one_error(asha, expense):
    form = valid_form(amount="0", category="", date="", description="x" * 201)

    assert_rejected(asha, expense, form, AMOUNT_ERROR)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"amount": "-5"}, AMOUNT_ERROR),
        ({"amount": "abc"}, AMOUNT_ERROR),
        ({"amount": ""}, AMOUNT_ERROR),
        ({"category": ""}, CATEGORY_ERROR),
        ({"date": days_ago(-1)}, DATE_ERROR),
        ({"date": "not-a-date"}, DATE_ERROR),
        ({"description": "x" * 201}, DESCRIPTION_ERROR),
        ({"amount": "0", "description": ""}, AMOUNT_ERROR),
        ({"amount": "0", "description": 'say "hi" <b>'}, AMOUNT_ERROR),
    ],
    ids=[
        "negative_amount",
        "word_amount",
        "empty_amount",
        "no_category",
        "future_date",
        "word_date",
        "long_description",
        "cleared_description",
        "quoted_description",
    ],
)
def test_edit_expense_after_error_keeps_typed_values(asha, expense, changes, message):
    form = valid_form(**changes)

    page = Page(assert_rejected(asha, expense, form, message))

    assert page.value("amount") == form["amount"]
    assert page.selected_category() == form["category"]
    assert page.value("date") == form["date"]
    assert page.value("description") == form["description"]


def test_edit_expense_after_error_can_still_save_to_same_expense(asha, expense):
    markup = assert_rejected(asha, expense, valid_form(amount="0"), AMOUNT_ERROR)
    page = Page(markup)
    actions = [
        f["attrs"].get("action")
        for f in page.all("form")
        if f["attrs"].get("method", "").lower() == "post"
    ]

    assert actions == [url_of(expense)]
    assert page.links("Cancel") == ["/profile"]


# Ownership of the submitted data


@pytest.mark.parametrize("where", ["form", "query_string"])
def test_edit_expense_given_other_ids_updates_only_the_url_expense(
    asha, users, expense, theirs, where
):
    spoofed = {
        "id": str(theirs["id"]),
        "expense_id": str(theirs["id"]),
        "user_id": str(users["demo"]),
        "created_at": "1999-01-01 00:00:00",
    }
    form = valid_form()
    query = {}
    if where == "form":
        form.update(spoofed)
    else:
        query = spoofed

    response = asha.post(url_of(expense), data=form, query_string=query)

    assert response.status_code == 302
    row = expense_row(expense)
    assert row["description"] == "Pharmacy"
    assert row["user_id"] == users["empty"]
    assert row["created_at"] == CREATED_AT
    assert expense_row(theirs["id"]) == theirs


def test_edit_expense_is_not_visible_to_another_user(asha, expense):
    asha.post(url_of(expense), data=valid_form(description="asha-only"))
    other = asha.application.test_client()
    sign_in(other, "demo@spendly.com", "demo123")

    markup = get_html(other, "/profile")

    assert "asha-only" not in markup
    assert "₹45.75" not in markup
    assert "₹373.54" in markup
    assert SUCCESS not in markup
    assert other.get(url_of(expense)).status_code == 404


# The Actions column on the profile


def test_view_profile_history_has_actions_column_with_table_roles(asha, expense):
    page = Page(get_html(asha, "/profile"))
    table = page.history()
    headers = page.inside(table, "th")
    (actions,) = [th for th in headers if squash(th["text"]) == "Actions"]

    assert actions["attrs"].get("role") == "columnheader"
    for cells in page.history_rows():
        assert len(cells) == len(headers)
        assert all(cell["attrs"].get("role") == "cell" for cell in cells)


def test_view_profile_each_row_links_to_its_own_edit_form(asha, users):
    ids = {
        name: insert_expense(users["empty"], amount, days_ago(age), name)
        for name, amount, age in (("first", 10, 3), ("second", 20, 2), ("third", 30, 1))
    }
    page = Page(get_html(asha, "/profile"))
    rows = page.history_rows()

    assert len(rows) == 3
    assert len(edit_links(page)) == 3
    for cells in rows:
        (name,) = [squash(c["text"]) for c in cells if squash(c["text"]) in ids]
        links = [a for c in cells for a in page.inside(c, "a")]
        assert [squash(a["text"]) for a in links] == ["Edit"]
        href = links[0]["attrs"]["href"]
        assert href == url_of(ids[name])
        assert Page(get_html(asha, href)).value("description") == name


def test_view_profile_edit_link_name_says_which_expense(asha, users):
    day = days_ago(3)
    # The first two rows differ only in amount, the third has no description.
    wanted = {
        url_of(insert_expense(users["empty"], amount, day, description)): (
            description,
            shown_date(day),
            f"₹{amount:,.2f}",
        )
        for amount, description in ((12.5, "Lunch"), (80, "Lunch"), (7, None))
    }
    page = Page(get_html(asha, "/profile"))
    links = edit_links(page)

    assert sorted(a["attrs"]["href"] for a in links) == sorted(wanted)
    names = []
    for link in links:
        own_id = link["attrs"].get("id")
        assert own_id in link["attrs"].get("aria-labelledby", "").split()
        name = page.accessible_name(link)
        description, day_text, amount_text = wanted[link["attrs"]["href"]]
        assert "Edit" in name
        assert (description or "") in name
        assert day_text in name
        assert amount_text in name
        names.append(name)
    assert len(set(names)) == 3


def test_view_profile_links_only_to_own_expenses(asha, users, expense):
    page = Page(get_html(asha, "/profile"))

    assert [a["attrs"]["href"] for a in edit_links(page)] == [url_of(expense)]


def test_view_profile_without_expenses_has_no_edit_links(asha):
    assert edit_links(Page(get_html(asha, "/profile"))) == []


def test_view_profile_older_expense_is_edited_through_a_date_range(asha, users):
    for _ in range(10):
        insert_expense(users["empty"], 10, days_ago(1), "newer")
    old = insert_expense(users["empty"], 5, days_ago(30), "older")

    unfiltered = Page(get_html(asha, "/profile"))
    filtered = Page(
        get_html(asha, "/profile", date_from=days_ago(31), date_to=days_ago(29))
    )

    assert len(edit_links(unfiltered)) == 10
    assert url_of(old) not in [a["attrs"]["href"] for a in edit_links(unfiltered)]
    assert [a["attrs"]["href"] for a in edit_links(filtered)] == [url_of(old)]
    assert Page(get_html(asha, url_of(old))).value("description") == "older"


# The new values on the profile


def test_edit_expense_updates_totals_history_and_breakdown(asha, users):
    insert_expense(users["empty"], 20, days_ago(4), "kept", "Bills")
    changed = insert_expense(users["empty"], 10, days_ago(3), "before", "Food")

    asha.post(
        url_of(changed),
        data=valid_form(amount="100", category="Health", description="after"),
    )
    markup = get_html(asha, "/profile")

    assert "₹120.00" in markup
    assert "₹100.00" in markup
    assert "₹10.00" not in markup
    assert '<span class="profile-value">2</span>' in markup
    assert '<span class="profile-value">Health</span>' in markup
    assert ">after</td>" in markup
    assert ">kept</td>" in markup
    assert ">before</td>" not in markup
    assert shown_date(days_ago(1)) in markup
    assert shown_date(days_ago(3)) not in markup
    assert sorted(categories_shown(markup)) == ["Bills", "Health"]
