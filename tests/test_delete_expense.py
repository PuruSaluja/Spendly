"""Tests for deleting an expense (Step 9)."""

import re
import sqlite3
from datetime import date, timedelta
from html.parser import HTMLParser

import pytest

from database import db

SUCCESS = "Expense deleted."
CONFIRM = "return confirm('Delete this expense?')"
MISSING_ID = 9999

HOSTILE_VALUES = [
    "",
    "1 OR 1=1",
    "1; DROP TABLE expenses;--",
    "' OR '1'='1",
    "9" * 10_000,
]
HOSTILE_IDS = ["empty", "or_true", "drop_table", "quoted_or", "very_long"]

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


def all_users():
    return run_sql("SELECT * FROM users ORDER BY id")


def expenses_of(user_id):
    return run_sql("SELECT * FROM expenses WHERE user_id = ? ORDER BY id", (user_id,))


def insert_expense(user_id, amount, day, description, category="Food"):
    conn = db.get_db()
    try:
        with conn:
            return conn.execute(
                "INSERT INTO expenses "
                "(user_id, amount, category, date, description) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, amount, category, day, description),
            ).lastrowid
    finally:
        conn.close()


def without(rows, expense_id):
    return [row for row in rows if row["id"] != expense_id]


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
    """The id of the expense of Asha's that the tests delete."""
    return insert_expense(
        users["empty"], 12.5, days_ago(3), "Team lunch", category="Bills"
    )


@pytest.fixture
def theirs(users):
    """One of the demo user's expenses."""
    return expenses_of(users["demo"])[0]


# Page helpers


def days_ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def shown_date(day):
    """A stored date as the history table writes it."""
    return date.fromisoformat(day).strftime("%d %b %Y")


def url_of(expense_id):
    return f"/expenses/{expense_id}/delete"


def sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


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

    def class_text(self, name):
        return " ".join(
            squash(e["text"])
            for e in self.elements
            if name in e["attrs"].get("class", "").split()
        )

    def history_rows(self):
        """The cells of each data row of the table with the Actions column."""
        (table,) = [
            table
            for table in self.all("table")
            if any(squash(th["text"]) == "Actions" for th in self.inside(table, "th"))
        ]
        rows = [self.inside(tr, "td") for tr in self.inside(table, "tr")]
        return [cells for cells in rows if cells]

    def delete_forms(self):
        return [
            f
            for f in self.all("form")
            if re.fullmatch(r"/expenses/[^/]+/delete", f["attrs"].get("action", ""))
        ]

    def submit_buttons(self, form):
        return [
            e
            for e in self.inside(form, "button", "input")
            if e["attrs"].get("type", "submit" if e["tag"] == "button" else "text")
            == "submit"
        ]

    def label(self, button):
        if button["tag"] == "input":
            return squash(button["attrs"].get("value", ""))
        return squash(button["text"])

    def accessible_name(self, element):
        """aria-labelledby, then aria-label, then the element's own label."""
        ids = element["attrs"].get("aria-labelledby", "").split()
        if ids:
            parts = []
            for wanted in ids:
                (found,) = [e for e in self.elements if e["attrs"].get("id") == wanted]
                # A button that names itself contributes its own label.
                if found is element:
                    parts.append(self.label(found))
                else:
                    parts.append(squash(found["text"]))
            return " ".join(parts)
        return squash(element["attrs"].get("aria-label", "")) or self.label(element)


def get_html(client, path, **params):
    response = client.get(path, query_string=params)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def categories_shown(markup):
    return re.findall(r'<progress[^>]*aria-label="(\w+)"', markup)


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


def assert_deleted(client, expense_id, **request):
    """Post the delete, expect success and only that row to be gone."""
    before = all_expenses()
    assert any(row["id"] == expense_id for row in before)
    users_before = all_users()

    response = client.post(url_of(expense_id), **request)

    assert response.status_code == 302
    assert response.headers["Location"] == "/profile"
    assert all_expenses() == without(before, expense_id)
    assert all_users() == users_before


# delete_expense


def test_delete_expense_own_expense_removes_only_that_row(users, expense):
    insert_expense(users["empty"], 12.5, days_ago(3), "Team lunch", category="Bills")
    before = all_expenses()

    db.delete_expense(expense, users["empty"])

    assert all_expenses() == without(before, expense)
    assert len(all_expenses()) == len(before) - 1


@pytest.mark.parametrize("case", ["wrong_user", "missing_id"])
def test_delete_expense_without_a_matching_row_changes_nothing(users, expense, case):
    target = expense if case == "wrong_user" else MISSING_ID
    owner = users["demo"] if case == "wrong_user" else users["empty"]
    before = all_expenses()

    db.delete_expense(target, owner)

    assert all_expenses() == before


@pytest.mark.parametrize("bad", HOSTILE_VALUES, ids=HOSTILE_IDS)
@pytest.mark.parametrize("which", ["expense_id", "user_id"])
def test_delete_expense_hostile_id_changes_nothing(users, expense, which, bad):
    ids = {"expense_id": expense, "user_id": users["empty"]}
    ids[which] = bad
    before = all_expenses()

    db.delete_expense(**ids)

    assert all_expenses() == before


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_delete_expense_always_closes_the_connection(
    users, expense, monkeypatch, fails
):
    real_get_db = db.get_db
    before = all_expenses()
    opened = track_connections(monkeypatch)

    if fails:
        # SQLite cannot bind a plain object, so the delete itself raises.
        with pytest.raises(sqlite3.Error):
            db.delete_expense(object(), users["empty"])
    else:
        db.delete_expense(expense, users["empty"])

    monkeypatch.setattr(db, "get_db", real_get_db)
    assert_all_closed(opened)
    assert (all_expenses() == before) is fails


# Access


@pytest.mark.parametrize("target", ["existing", "missing"])
def test_delete_expense_signed_out_redirects_to_login(client, expense, target):
    before = all_expenses()

    response = client.post(url_of(expense if target == "existing" else MISSING_ID))

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


def test_delete_expense_after_logout_redirects_to_login(asha, expense):
    asha.get("/logout")
    before = all_expenses()

    response = asha.post(url_of(expense))

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert all_expenses() == before


def test_delete_expense_missing_session_user_clears_session_and_redirects(
    asha, expense
):
    with asha.session_transaction() as session:
        session["user_id"] = MISSING_ID
        session["leftover"] = "x"
    before = all_expenses()

    response = asha.post(url_of(expense))

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    with asha.session_transaction() as session:
        assert "user_id" not in session
        assert "leftover" not in session
    assert all_expenses() == before


# Methods other than POST


@pytest.mark.parametrize("visitor", ["signed_out", "owner", "other_user"])
def test_delete_expense_get_by_any_visitor_returns_405(client, expense, visitor):
    if visitor == "owner":
        sign_in(client, "asha@example.com", "secret123")
    elif visitor == "other_user":
        sign_in(client, "demo@spendly.com", "demo123")
    before = all_expenses()

    response = client.get(url_of(expense))

    assert response.status_code == 405
    assert all_expenses() == before


def test_delete_expense_get_missing_id_returns_405(asha):
    before = all_expenses()

    response = asha.get(url_of(MISSING_ID))

    assert response.status_code == 405
    assert all_expenses() == before


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_delete_expense_other_method_returns_405(asha, expense, method):
    before = all_expenses()

    response = getattr(asha, method)(url_of(expense))

    assert response.status_code == 405
    assert all_expenses() == before


# Another user's expense, and ids that do not exist


def test_delete_expense_of_another_user_returns_404(asha, theirs):
    before = all_expenses()

    response = asha.post(url_of(theirs["id"]))

    assert response.status_code == 404
    assert theirs["description"] not in response.get_data(as_text=True)
    assert all_expenses() == before


@pytest.mark.parametrize(
    "bad_id",
    [
        "0",
        str(MISSING_ID),
        "-1",
        "abc",
        "1 OR 1=1",
        "1;DROP TABLE expenses",
        "9" * 30,
        "x" * 2_000,
    ],
    ids=[
        "zero",
        "unused",
        "negative",
        "words",
        "or_true",
        "drop_table",
        "larger_than_sqlite_integer",
        "very_long",
    ],
)
def test_delete_expense_missing_id_returns_404(asha, expense, bad_id):
    before = all_expenses()

    response = asha.post(url_of(bad_id))

    assert response.status_code == 404
    assert all_expenses() == before


def test_delete_expense_other_users_and_missing_ids_look_the_same(asha, theirs):
    other = asha.post(url_of(theirs["id"]))
    missing = asha.post(url_of(MISSING_ID))

    assert other.status_code == missing.status_code == 404
    assert other.get_data() == missing.get_data()


def test_delete_expense_already_deleted_returns_404(asha, expense):
    assert_deleted(asha, expense)
    before = all_expenses()

    response = asha.post(url_of(expense))

    assert response.status_code == 404
    assert all_expenses() == before


# Deleting


def test_delete_expense_own_expense_removes_the_row(asha, users, expense):
    insert_expense(users["empty"], 12.5, days_ago(3), "Team lunch", category="Bills")

    assert_deleted(asha, expense)


@pytest.mark.parametrize(
    "description",
    [
        None,
        "",
        "x" * 10_000,
        "' OR '1'='1",
        "Lunch'); DROP TABLE expenses;--",
        "<script>alert(1)</script>",
    ],
    ids=["null", "empty", "very_long", "or_true", "drop_table", "script"],
)
def test_delete_expense_unusual_description_removes_only_that_row(
    asha, users, description
):
    expense_id = insert_expense(users["empty"], 1, days_ago(1), description)
    assert "<script>alert(1)</script>" not in get_html(asha, "/profile")

    assert_deleted(asha, expense_id)


def test_delete_expense_valid_post_flashes_success_category(asha, expense):
    asha.post(url_of(expense))

    with asha.session_transaction() as session:
        assert session["_flashes"] == [("success", SUCCESS)]


def test_delete_expense_valid_post_shows_success_message_once(asha, expense):
    response = asha.post(url_of(expense), follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/profile"
    markup = response.get_data(as_text=True)
    assert SUCCESS in Page(markup).class_text("profile-success")
    assert SUCCESS not in get_html(asha, "/profile")


def test_delete_expense_from_a_filtered_view_redirects_to_plain_profile(asha, expense):
    # assert_deleted requires the Location to be exactly /profile.
    assert_deleted(
        asha,
        expense,
        query_string={"date_from": days_ago(10), "date_to": days_ago(0)},
    )


# Ownership of the submitted data


@pytest.mark.parametrize("where", ["data", "query_string"])
def test_delete_expense_given_other_ids_deletes_only_the_url_expense(
    asha, users, expense, theirs, where
):
    spoofed = {
        "id": str(theirs["id"]),
        "expense_id": str(theirs["id"]),
        "user_id": str(users["demo"]),
    }

    assert_deleted(asha, expense, **{where: spoofed})


@pytest.mark.parametrize("where", ["data", "query_string"])
def test_delete_expense_given_owner_of_another_users_expense_returns_404(
    asha, users, theirs, where
):
    before = all_expenses()

    response = asha.post(
        url_of(theirs["id"]), **{where: {"user_id": str(users["demo"])}}
    )

    assert response.status_code == 404
    assert all_expenses() == before


@pytest.mark.parametrize("bad", HOSTILE_VALUES, ids=HOSTILE_IDS)
def test_delete_expense_hostile_form_fields_are_ignored(asha, expense, bad):
    assert_deleted(asha, expense, data={"id": bad, "user_id": bad})


def test_delete_expense_does_not_change_another_users_profile(asha, expense):
    asha.post(url_of(expense))
    other = asha.application.test_client()
    sign_in(other, "demo@spendly.com", "demo123")

    markup = get_html(other, "/profile")

    assert "₹373.54" in markup
    assert SUCCESS not in markup


# The Delete form on the profile


def test_view_profile_each_row_has_edit_and_a_delete_form(asha, users):
    ids = {
        name: insert_expense(users["empty"], amount, days_ago(age), name)
        for name, amount, age in (("first", 10, 3), ("second", 20, 2), ("third", 30, 1))
    }

    page = Page(get_html(asha, "/profile"))
    rows = page.history_rows()

    assert len(rows) == 3
    assert len(page.delete_forms()) == 3
    for cells in rows:
        (name,) = [squash(c["text"]) for c in cells if squash(c["text"]) in ids]
        # Both controls share one cell: the Actions cell.
        (actions,) = [c for c in cells if page.inside(c, "form")]
        (link,) = page.inside(actions, "a")
        assert squash(link["text"]) == "Edit"
        assert link["attrs"]["href"] == f"/expenses/{ids[name]}/edit"
        (form,) = page.inside(actions, "form")
        assert form["attrs"].get("method", "").lower() == "post"
        assert form["attrs"].get("action") == url_of(ids[name])
        (button,) = page.submit_buttons(form)
        assert page.label(button) == "Delete"


def test_view_profile_delete_form_asks_for_confirmation(asha, expense):
    (form,) = Page(get_html(asha, "/profile")).delete_forms()

    assert form["attrs"].get("onsubmit", "").rstrip("; ") == CONFIRM


def test_view_profile_delete_button_name_says_which_expense(asha, users):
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
    forms = page.delete_forms()

    assert sorted(f["attrs"]["action"] for f in forms) == sorted(wanted)
    names = []
    for form in forms:
        (button,) = page.submit_buttons(form)
        name = page.accessible_name(button)
        description, day_text, amount_text = wanted[form["attrs"]["action"]]
        assert "Delete" in name
        assert (description or "") in name
        assert day_text in name
        assert amount_text in name
        names.append(name)
    assert len(set(names)) == 3


def test_view_profile_has_delete_forms_only_for_own_expenses(asha, expense):
    page = Page(get_html(asha, "/profile"))

    assert [f["attrs"]["action"] for f in page.delete_forms()] == [url_of(expense)]


def test_view_profile_without_expenses_has_no_delete_forms(asha):
    assert Page(get_html(asha, "/profile")).delete_forms() == []


def test_view_profile_delete_form_submitted_removes_that_expense(asha, expense):
    (form,) = Page(get_html(asha, "/profile")).delete_forms()
    before = all_expenses()

    response = asha.post(form["attrs"]["action"])

    assert response.status_code == 302
    assert all_expenses() == without(before, expense)


def test_view_profile_with_delete_forms_has_no_inline_styles(asha, expense):
    markup = get_html(asha, "/profile")

    assert not re.search(r"<style\b|\sstyle=", markup)


# The profile after deleting


def test_delete_expense_updates_totals_history_and_breakdown(asha, users):
    insert_expense(users["empty"], 20, days_ago(4), "kept bill", "Bills")
    insert_expense(users["empty"], 10, days_ago(3), "kept food", "Food")
    doomed = insert_expense(users["empty"], 100, days_ago(1), "doomed", "Health")
    before = get_html(asha, "/profile")
    assert "₹130.00" in before
    assert '<span class="profile-value">Health</span>' in before

    assert_deleted(asha, doomed)
    markup = get_html(asha, "/profile")

    assert "₹30.00" in markup
    assert "₹130.00" not in markup
    assert "₹100.00" not in markup
    assert '<span class="profile-value">2</span>' in markup
    assert '<span class="profile-value">Bills</span>' in markup
    assert "doomed" not in markup
    assert ">kept bill</td>" in markup
    assert ">kept food</td>" in markup
    assert sorted(categories_shown(markup)) == ["Bills", "Food"]


def test_delete_expense_only_expense_shows_empty_messages(asha, expense):
    assert_deleted(asha, expense)

    markup = get_html(asha, "/profile")

    assert "₹0.00" in markup
    assert '<span class="profile-value">0</span>' in markup
    assert '<span class="profile-value">—</span>' in markup
    assert "No transactions yet." in markup
    assert "No spending to show yet." in markup
    assert "Team lunch" not in markup
    assert categories_shown(markup) == []
    assert Page(markup).delete_forms() == []
