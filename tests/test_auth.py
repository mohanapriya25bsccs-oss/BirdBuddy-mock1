import os

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-that-is-not-for-production")

import pytest

from app import User, create_app, db
from werkzeug.security import check_password_hash, generate_password_hash


@pytest.fixture
def app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-only-secret-key",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
            "WTF_CSRF_ENABLED": False,
        }
    )
    with app.app_context():
        db.create_all()
        db.session.add(
            User(
                email="bird@example.com",
                password_hash=generate_password_hash("a-strong-test-password"),
            )
        )
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def test_login_page_has_form_and_password_reveal(client):
    response = client.get("/login")

    assert response.status_code == 200
    assert b'name="email"' in response.data
    assert b'name="password"' in response.data
    assert b"data-password-toggle" in response.data


def test_invalid_login_shows_generic_error_without_authenticating(client):
    response = client.post(
        "/login",
        data={"email": "bird@example.com", "password": "wrong-password"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"We couldn&#39;t sign you in with those details." in response.data
    assert b"Sign out" not in response.data


def test_login_requires_valid_fields(client):
    response = client.post("/login", data={"email": "not-an-email", "password": ""})

    assert response.status_code == 200
    assert b"Enter a valid email address." in response.data
    assert b"Enter your password." in response.data


def test_login_rejects_missing_csrf_token(client, app):
    app.config["WTF_CSRF_ENABLED"] = True

    response = client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    assert response.status_code == 400


def test_create_user_command_stores_a_password_hash(app):
    result = app.test_cli_runner().invoke(
        args=["create-user"],
        input="new@example.com\nanother-strong-password\nanother-strong-password\n",
    )

    assert result.exit_code == 0
    with app.app_context():
        user = db.session.execute(
            db.select(User).where(User.email == "new@example.com")
        ).scalar_one()

    assert user.password_hash != "another-strong-password"
    assert check_password_hash(user.password_hash, "another-strong-password")


def test_successful_login_sets_secure_session_and_allows_logout(client):
    response = client.post(
        "/login",
        data={"email": "BIRD@example.com", "password": "a-strong-test-password"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b"bird@example.com" in dashboard.data

    signed_out = client.post("/logout", follow_redirects=True)
    assert signed_out.status_code == 200
    assert b"You have been signed out." in signed_out.data
    assert client.get("/dashboard").status_code == 302
