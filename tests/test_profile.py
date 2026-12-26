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
