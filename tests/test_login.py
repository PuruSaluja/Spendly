import pytest

from database import db

EMAIL = "asha@example.com"
PASSWORD = "secret123"
ERROR = b"Incorrect email or password."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    # Imported after patching: importing app creates and seeds the database.
    from app import app

    db.init_db()
    db.create_user("Asha Rao", EMAIL, PASSWORD)
    app.config["TESTING"] = True
    return app.test_client()


def sign_in(client, email=EMAIL, password=PASSWORD):
    return client.post("/login", data={"email": email, "password": password})


@pytest.mark.parametrize("email", [EMAIL, "  ASHA@Example.com "])
def test_sign_in_goes_to_profile_and_shows_name(client, email):
    response = sign_in(client, email=email)
    assert response.headers["Location"] == "/profile"

    page = client.get("/").data
    assert b"Asha Rao" in page
    assert b"Sign out" in page
    assert b"Create free account" not in page


@pytest.mark.parametrize(
    "email, password",
    [(EMAIL, "wrongpass"), ("nobody@example.com", PASSWORD), ("", "")],
)
def test_wrong_details_are_rejected(client, email, password):
    response = sign_in(client, email=email, password=password)

    assert response.status_code == 200
    assert ERROR in response.data
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_email_is_kept_but_password_is_not(client):
    response = sign_in(client, password="wrongpass")

    assert b'value="asha@example.com"' in response.data
    assert b"wrongpass" not in response.data


@pytest.mark.parametrize("path", ["/login", "/register"])
def test_signed_in_user_is_sent_to_profile(client, path):
    sign_in(client)

    assert client.get(path).headers["Location"] == "/profile"


def test_sign_out(client):
    sign_in(client)
    assert client.get("/logout").headers["Location"] == "/"

    page = client.get("/").data
    assert b"Sign in" in page
    assert b"Sign out" not in page
    assert b"Create free account" in page


def test_sign_out_when_not_signed_in(client):
    assert client.get("/logout").headers["Location"] == "/"


@pytest.mark.parametrize("path", ["/login", "/register"])
def test_auth_pages_are_not_cached(client, path):
    assert client.get(path).headers["Cache-Control"] == "no-store"
