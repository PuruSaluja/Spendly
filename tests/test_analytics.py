from html.parser import HTMLParser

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


class NavLinks(HTMLParser):
    """Collect the attributes of every link inside a <nav> element."""

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "nav":
            self.depth += 1
        elif tag == "a" and self.depth:
            self.links.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag == "nav" and self.depth:
            self.depth -= 1


def analytics_links(response):
    parser = NavLinks()
    parser.feed(response.get_data(as_text=True))
    return [link for link in parser.links if link.get("href") == "/analytics"]


def is_marked_active(link):
    return "is-active" in (link.get("class") or "").split()


def test_view_analytics_signed_in_shows_coming_soon(client):
    sign_in(client)
    response = client.get("/analytics")

    assert response.status_code == 200
    assert "coming soon" in response.get_data(as_text=True).lower()


def test_view_analytics_signed_out_redirects_to_login(client):
    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_view_analytics_after_logout_redirects_to_login(client):
    sign_in(client)
    client.get("/logout")
    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_view_analytics_unknown_session_user_redirects_to_login(client):
    with client.session_transaction() as session:
        session["user_id"] = 9999
    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_view_analytics_deleted_user_redirects_to_login(client):
    sign_in(client)
    conn = db.get_db()
    with conn:
        conn.execute("DELETE FROM users WHERE email = ?", ("asha@example.com",))
    conn.close()

    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_view_analytics_unknown_session_user_lands_on_login_without_looping(client):
    with client.session_transaction() as session:
        session["user_id"] = 9999
    response = client.get("/analytics", follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/login"
    assert analytics_links(response) == []


@pytest.mark.parametrize("path", ["/", "/login", "/register"])
def test_view_navbar_signed_out_hides_analytics_link(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert analytics_links(response) == []


@pytest.mark.parametrize("path", ["/", "/profile"])
def test_view_navbar_signed_in_shows_inactive_analytics_link(client, path):
    sign_in(client)
    response = client.get(path)

    assert response.status_code == 200
    links = analytics_links(response)
    assert len(links) == 1
    assert not is_marked_active(links[0])
    assert "aria-current" not in links[0]


def test_view_navbar_on_analytics_marks_link_active(client):
    sign_in(client)
    links = analytics_links(client.get("/analytics"))

    assert len(links) == 1
    assert is_marked_active(links[0])
    assert links[0].get("aria-current") == "page"


def test_view_analytics_signed_in_is_not_cached(client):
    sign_in(client)

    assert client.get("/analytics").headers["Cache-Control"] == "no-store"
