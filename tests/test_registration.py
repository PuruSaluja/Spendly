import pytest
from werkzeug.security import check_password_hash

from database import db

VALID = {"name": "Asha Rao", "email": "asha@example.com", "password": "secret123",
         "confirm_password": "secret123"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    # Imported after patching: importing app creates and seeds the database.
    from app import app

    db.init_db()
    app.config["TESTING"] = True
    return app.test_client()


def find_users(email):
    conn = db.get_db()
    try:
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchall()
    finally:
        conn.close()


def test_page_loads(client):
    assert client.get("/register").status_code == 200


def test_success_redirects_and_shows_message(client):
    response = client.post("/register", data=VALID, follow_redirects=True)

    assert response.request.path == "/login"
    assert b"Account created. Please sign in." in response.data


def test_user_is_saved_with_hashed_password(client):
    client.post("/register", data=VALID)
    (user,) = find_users(VALID["email"])

    assert user["password_hash"] != VALID["password"]
    assert check_password_hash(user["password_hash"], VALID["password"])


def test_duplicate_email_in_another_case_is_rejected(client):
    client.post("/register", data=VALID)
    response = client.post(
        "/register", data={**VALID, "email": "  ASHA@Example.com "}
    )

    assert b"already exists" in response.data
    assert len(find_users(VALID["email"])) == 1


@pytest.mark.parametrize(
    "change, message",
    [
        ({"password": "short12", "confirm_password": "short12"}, b"at least 8 characters"),
        ({"name": "   "}, b"All fields are required."),
        ({"email": "   "}, b"All fields are required."),
        ({"password": ""}, b"All fields are required."),
        ({"confirm_password": ""}, b"All fields are required."),
        ({"confirm_password": "secret124"}, b"Passwords do not match."),
    ],
)
def test_invalid_input_adds_no_user(client, change, message):
    response = client.post("/register", data={**VALID, **change})

    assert response.status_code == 200
    assert message in response.data
    assert find_users(VALID["email"]) == []


def test_form_is_refilled_without_password(client):
    response = client.post("/register", data={**VALID, "password": "short12", "confirm_password": "short12"})

    assert b'value="Asha Rao"' in response.data
    assert b'value="asha@example.com"' in response.data
    assert b"short12" not in response.data


def test_password_of_exactly_eight_characters_is_accepted(client):
    client.post("/register", data={**VALID, "password": "eight888", "confirm_password": "eight888"})

    assert len(find_users(VALID["email"])) == 1


def test_login_page_has_no_message_on_a_normal_visit(client):
    assert b"Account created" not in client.get("/login").data
