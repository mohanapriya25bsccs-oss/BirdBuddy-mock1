from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
import time
import wave
from urllib.parse import parse_qs

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-that-is-not-for-production")

import pytest
import numpy as np
from PIL import Image
from itsdangerous import URLSafeTimedSerializer

import app as birdbuddy_app
from app import (
    AppNotification,
    BirdAudioIdentificationError,
    BirdFavorite,
    BirdGeoEstimationError,
    BirdIdentificationError,
    BirdProfile,
    NearbyPlacesError,
    MAX_AUDIO_SIZE,
    MAX_PHOTO_SIZE,
    Sighting,
    User,
    WikipediaDetailsError,
    create_app,
    db,
)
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
    app.instance_path = str(tmp_path / "instance")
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
    with app.app_context():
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
    assert b'href="/signup"' in response.data
    assert b'href="/forgot-password"' in response.data


def test_homepage_has_navigation_and_responsive_feature_cards(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"BirdBuddy" in response.data
    assert b'aria-label="Main navigation"' in response.data
    assert b'data-nav-toggle' in response.data
    assert b'href="/signup"' in response.data
    assert b'href="/login"' in response.data
    assert b"Spot the familiar." in response.data
    assert b"Get to know your guests." in response.data
    assert b"Welcome a little more wild." in response.data


def test_authenticated_navigation_connects_all_main_app_pages(client):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b'aria-label="Account navigation"' in response.data
    for path in (
        "/dashboard",
        "/birds",
        "/favorites",
        "/identification-history",
        "/notifications",
        "/profile",
        "/migration-estimates",
        "/nearby-places",
        "/",
    ):
        assert f'href="{path}"'.encode() in response.data
    assert b'action="/logout"' in response.data
    assert b'data-install-app' in response.data


def test_pwa_manifest_service_worker_and_icons_are_available(client):
    homepage = client.get("/")
    manifest_response = client.get("/static/manifest.webmanifest")
    manifest = json.loads(manifest_response.get_data(as_text=True))

    assert b'rel="manifest"' in homepage.data
    assert manifest["name"] == "BirdBuddy"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    icon_sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert icon_sizes == {"192x192", "512x512"}
    for icon in manifest["icons"]:
        icon_response = client.get(icon["src"])
        assert icon_response.status_code == 200
        expected_size = int(icon["sizes"].split("x")[0])
        with Image.open(BytesIO(icon_response.data)) as icon_image:
            assert icon_image.size == (expected_size, expected_size)
    apple_icon = client.get("/static/icons/apple-touch-icon.png")
    favicon = client.get("/static/icons/favicon-32.png")
    with Image.open(BytesIO(apple_icon.data)) as icon_image:
        assert icon_image.size == (180, 180)
    with Image.open(BytesIO(favicon.data)) as icon_image:
        assert icon_image.size == (32, 32)
    assert client.get("/static/offline.html").status_code == 200

    service_worker = client.get("/service-worker.js")
    assert service_worker.status_code == 200
    assert service_worker.headers["Service-Worker-Allowed"] == "/"
    assert b"birdbuddy-shell-v1" in service_worker.data
    assert b"/static/offline.html" in service_worker.data


def test_signup_page_has_all_account_fields(client):
    response = client.get("/signup")

    assert response.status_code == 200
    assert b'name="name"' in response.data
    assert b'name="email"' in response.data
    assert b'name="password"' in response.data


def test_signup_validates_name_email_and_password(client):
    response = client.post(
        "/signup",
        data={"name": "  ", "email": "not-an-email", "password": "short"},
    )

    assert response.status_code == 200
    assert b"Enter your name." in response.data
    assert b"Enter a valid email address." in response.data
    assert b"Use a password between 12 and 256 characters." in response.data


def test_signup_rejects_duplicate_email_case_insensitively(client, app):
    response = client.post(
        "/signup",
        data={
            "name": "Another Bird Lover",
            "email": "BIRD@EXAMPLE.COM",
            "password": "another-strong-password",
        },
    )

    assert response.status_code == 200
    assert b"An account with that email already exists." in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(User.id))) == 1


def test_signup_creates_hashed_account_and_signs_user_in(client, app):
    response = client.post(
        "/signup",
        data={
            "name": "  New Bird Lover  ",
            "email": "NEW@EXAMPLE.COM",
            "password": "another-strong-password",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")
    dashboard = client.get("/dashboard")
    assert b"Welcome back, New Bird Lover." in dashboard.data

    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.email == "new@example.com"))
        assert user is not None
        assert user.password_hash != "another-strong-password"
        assert check_password_hash(user.password_hash, "another-strong-password")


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


def test_production_requires_a_strong_secret_and_sets_secure_headers_and_cookie():
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        create_app({"SECRET_KEY": "weak", "APP_ENV": "production"})

    production_app = create_app(
        {
            "SECRET_KEY": "a" * 64,
            "APP_ENV": "production",
            "MAIL_SERVER": "smtp.example.test",
            "MAIL_DEFAULT_SENDER": "BirdBuddy <no-reply@example.test>",
            "PUBLIC_BASE_URL": "https://birds.example.test",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        }
    )
    client = production_app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["session-check"] = "active"

    cookie = client.get_cookie("session")
    response = client.get("/")

    assert cookie.secure is True
    assert cookie.http_only is True
    assert cookie.same_site == "Lax"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_create_user_command_stores_a_password_hash(app):
    result = app.test_cli_runner().invoke(
        args=["create-user"],
        input="New Bird Lover\nnew@example.com\nanother-strong-password\nanother-strong-password\n",
    )

    assert result.exit_code == 0
    with app.app_context():
        user = db.session.execute(
            db.select(User).where(User.email == "new@example.com")
        ).scalar_one()

    assert user.name == "New Bird Lover"
    assert user.password_hash != "another-strong-password"
    assert check_password_hash(user.password_hash, "another-strong-password")


def test_init_db_adds_name_to_an_existing_user_table(app):
    with app.app_context():
        db.drop_all()
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                'CREATE TABLE "user" ('
                "id INTEGER PRIMARY KEY, "
                "email VARCHAR(254) NOT NULL UNIQUE, "
                "password_hash VARCHAR(256) NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
            connection.exec_driver_sql(
                'INSERT INTO "user" (id, email, password_hash, created_at) '
                "VALUES (1, 'legacy@example.com', 'old-hash', '2026-01-01 00:00:00')"
            )
            connection.exec_driver_sql(
                'CREATE TABLE "sighting" ('
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL, "
                "species VARCHAR(100), "
                "notes VARCHAR(500) NOT NULL, "
                "observed_at DATETIME NOT NULL)"
            )
            connection.exec_driver_sql(
                'INSERT INTO "sighting" (id, user_id, species, notes, observed_at) '
                "VALUES (1, 1, 'Robin', '', '2026-01-01 00:00:00')"
            )

    result = app.test_cli_runner().invoke(args=["init-db"])

    assert result.exit_code == 0
    with app.app_context():
        user = db.session.get(User, 1)
        assert user is not None
        assert user.name == "legacy"
        assert len(user.password_reset_nonce) == 64
        sighting = db.session.get(Sighting, 1)
        assert sighting is not None
        assert sighting.photo_filename is None
        assert sighting.audio_filename is None
        assert sighting.identification_label is None
        assert sighting.audio_detections is None
        assert sighting.latitude is None
        assert sighting.longitude is None
        assert sighting.confidence_score is None
        assert sighting.scientific_name is None
        assert sighting.user.email == "legacy@example.com"
        assert db.session.get(User, 1).sightings == [sighting]
        foreign_keys = birdbuddy_app.inspect(db.engine).get_foreign_keys("sighting")
        assert any(
            foreign_key["constrained_columns"] == ["user_id"]
            and foreign_key["referred_table"] == "user"
            and foreign_key["referred_columns"] == ["id"]
            for foreign_key in foreign_keys
        )
        with db.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_init_db_preserves_orphan_sightings_and_refuses_unsafe_upgrade(app):
    with app.app_context():
        db.drop_all()
        connection = db.engine.raw_connection()
        try:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute(
                'CREATE TABLE "user" ('
                "id INTEGER PRIMARY KEY, "
                "email VARCHAR(254) NOT NULL UNIQUE, "
                "password_hash VARCHAR(256) NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
            connection.execute(
                'INSERT INTO "user" (id, email, password_hash, created_at) '
                "VALUES (1, 'legacy@example.com', 'old-hash', '2026-01-01 00:00:00')"
            )
            connection.execute(
                'CREATE TABLE "sighting" ('
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL, "
                "species VARCHAR(100), "
                "notes VARCHAR(500) NOT NULL, "
                "observed_at DATETIME NOT NULL)"
            )
            connection.execute(
                'INSERT INTO "sighting" (id, user_id, species, notes, observed_at) '
                "VALUES (5, 999, 'Robin', '', '2026-01-01 00:00:00')"
            )
            connection.commit()
        finally:
            connection.close()

    result = app.test_cli_runner().invoke(args=["init-db"])

    assert result.exit_code != 0
    assert "reference a missing user record" in result.output
    with app.app_context():
        row = db.session.execute(
            db.select(Sighting.id, Sighting.user_id, Sighting.species)
        ).one()
        assert row == (5, 999, "Robin")
        assert not birdbuddy_app.inspect(db.engine).get_foreign_keys("sighting")


def test_forgot_password_sends_link_without_revealing_account_existence(client, app, monkeypatch):
    sent_messages = []

    class SMTPStub:
        def __init__(self, host, port, timeout):
            assert host == "smtp.example.test"
            assert port == 587
            assert timeout == 10

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def starttls(self, context):
            assert context is not None

        def send_message(self, message):
            sent_messages.append(message)
            return {}

    monkeypatch.setattr("app.smtplib.SMTP", SMTPStub)
    app.config.update(
        MAIL_SERVER="smtp.example.test",
        MAIL_DEFAULT_SENDER="BirdBuddy <no-reply@example.test>",
        MAIL_USE_TLS=True,
        MAIL_USE_SSL=False,
        PUBLIC_BASE_URL="https://birds.example.test",
    )

    unknown_response = client.post(
        "/forgot-password",
        data={"email": "missing@example.test"},
        follow_redirects=True,
    )
    known_response = client.post(
        "/forgot-password",
        data={"email": "BIRD@example.com"},
        follow_redirects=True,
    )

    generic_notice = b"If an account matches that email, password reset instructions will be sent."
    assert generic_notice in unknown_response.data
    assert generic_notice in known_response.data
    assert len(sent_messages) == 1
    reset_link = re.search(
        r"https://birds\.example\.test/reset-password/(\S+)",
        sent_messages[0].get_content(),
    )
    assert reset_link is not None
    assert client.get(f"/reset-password/{reset_link.group(1)}").status_code == 200


def test_forgot_password_reports_missing_mail_configuration_for_any_email(client):
    known_response = client.post("/forgot-password", data={"email": "bird@example.com"})
    unknown_response = client.post("/forgot-password", data={"email": "missing@example.com"})

    assert known_response.status_code == 503
    assert unknown_response.status_code == 503
    assert b"Password reset email is not configured." in known_response.data
    assert b"Password reset email is not configured." in unknown_response.data


def _token_for_user(app):
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.email == "bird@example.com"))
        serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="birdbuddy-password-reset")
        return serializer.dumps({"user_id": user.id, "nonce": user.password_reset_nonce})


def test_password_reset_link_is_single_use_and_updates_password(client, app):
    token = _token_for_user(app)
    reset_response = client.post(
        f"/reset-password/{token}",
        data={
            "password": "brand-new-strong-password",
            "confirm_password": "brand-new-strong-password",
        },
        follow_redirects=True,
    )

    assert reset_response.status_code == 200
    assert b"Your password has been updated." in reset_response.data
    assert client.get(f"/reset-password/{token}").status_code == 400

    login_response = client.post(
        "/login",
        data={"email": "bird@example.com", "password": "brand-new-strong-password"},
    )
    assert login_response.status_code == 302


def test_password_reset_rejects_mismatched_passwords(client, app):
    token = _token_for_user(app)

    response = client.post(
        f"/reset-password/{token}",
        data={
            "password": "brand-new-strong-password",
            "confirm_password": "different-strong-password",
        },
    )

    assert response.status_code == 200
    assert b"The passwords do not match." in response.data
    assert client.get(f"/reset-password/{token}").status_code == 200


def test_password_reset_link_expires(client, app):
    token = _token_for_user(app)
    app.config["PASSWORD_RESET_MAX_AGE"] = 1
    time.sleep(2)

    response = client.get(f"/reset-password/{token}")

    assert response.status_code == 400
    assert b"expired or already been used" in response.data


def test_dashboard_shows_empty_states_for_new_user(client):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b"No sightings recorded yet." in response.data
    assert b"No species identified yet." in response.data
    assert b"Your journal is waiting." in response.data
    assert b'data-photo-preview' in response.data
    assert b'name="gallery_photo"' in response.data
    assert b'name="camera_photo"' in response.data
    assert b'name="gallery_audio"' in response.data
    assert b'name="recorded_audio"' in response.data
    assert b'data-max-seconds="30"' in response.data
    assert b'data-audio-preview' in response.data
    assert b'capture="environment"' in response.data
    assert b'name="observed_on"' in response.data
    assert b'type="date"' in response.data
    assert b'href="/notifications"' in response.data
    notifications = client.get("/notifications")
    assert notifications.status_code == 200
    assert b"You\xe2\x80\x99re all caught up" in notifications.data


def test_dashboard_counts_distinct_species_and_logs_real_sightings(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    sightings = [
        {"species": " Northern Cardinal ", "notes": "At the feeder.", "observed_on": "2026-06-02"},
        {"species": "northern cardinal", "notes": "Back again.", "observed_on": "2026-06-02"},
        {"species": "", "notes": "A quick flutter.", "observed_on": "2026-06-02"},
    ]
    for sighting in sightings:
        response = client.post("/sightings", data=sighting)
        assert response.status_code == 302

    dashboard = client.get("/dashboard")

    assert b'<p class="stat-value">3</p>' in dashboard.data
    assert b'<p class="stat-value">1</p>' in dashboard.data
    assert b"No sightings recorded yet." not in dashboard.data
    assert b"Northern Cardinal" in dashboard.data
    assert b"Unidentified bird" in dashboard.data
    assert b"At the feeder." in dashboard.data

    with app.app_context():
        records = db.session.scalars(
            db.select(Sighting).order_by(Sighting.id)
        ).all()
        assert len(records) == 3
        assert all(record.user_id == 1 for record in records)
        assert all(record.observed_at.date().isoformat() == "2026-06-02" for record in records)
        assert records[0].species == "Northern Cardinal"
        assert records[2].species is None


def test_sighting_creates_a_private_birdwatching_notification(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={"species": "American Robin", "observed_on": "2026-06-02"},
    )

    assert response.status_code == 302
    with app.app_context():
        notifications = db.session.scalars(db.select(AppNotification)).all()
        assert len(notifications) == 1
        assert notifications[0].user_id == 1
        assert notifications[0].kind == "birdwatching"
        assert notifications[0].body == "American Robin sighting saved to your journal."
        assert notifications[0].dedupe_key == "birdwatching:sighting:1"


def test_favorites_are_related_to_their_owner_and_sqlite_enforces_the_foreign_key(app):
    with app.app_context():
        user = db.session.get(User, 1)
        favorite = BirdFavorite(
            user_id=user.id,
            species_key="american robin",
            common_name="American Robin",
        )
        db.session.add(favorite)
        db.session.commit()

        assert user.bird_favorites == [favorite]
        assert favorite.user is user

        db.session.add(
            BirdFavorite(
                user_id=999,
                species_key="invalid owner bird",
                common_name="Invalid Owner Bird",
            )
        )
        with pytest.raises(birdbuddy_app.IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.scalar(
            db.select(db.func.count(BirdFavorite.species_key))
        ) == 1


def test_notifications_are_private_and_mark_read_is_idempotent(client, app):
    with app.app_context():
        owner_notification = AppNotification(
            user_id=1,
            kind="birdwatching",
            title="Your private update",
            body="A private sighting update.",
            dedupe_key="test:owner",
        )
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        other_notification = AppNotification(
            user_id=other_user.id,
            kind="birdwatching",
            title="Another user's update",
            body="This update must remain private.",
            dedupe_key="test:other",
        )
        db.session.add_all([owner_notification, other_notification])
        db.session.commit()
        owner_notification_id = owner_notification.id
        other_notification_id = other_notification.id

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    page = client.get("/notifications")

    assert page.status_code == 200
    assert b"Your private update" in page.data
    assert b"Another user's update" not in page.data
    assert b"Mark as read" in page.data
    dashboard = client.get("/dashboard")
    assert b'aria-label="1 unread"' in dashboard.data
    assert client.post(
        f"/notifications/{other_notification_id}/read"
    ).status_code == 404
    assert client.post(
        f"/notifications/{owner_notification_id}/read"
    ).status_code == 302
    assert client.post(
        f"/notifications/{owner_notification_id}/read"
    ).status_code == 302
    with app.app_context():
        assert db.session.get(AppNotification, owner_notification_id).is_read is True
        assert db.session.get(AppNotification, other_notification_id).is_read is False
    assert b"notification-count" not in client.get("/dashboard").data


def test_sighting_log_requires_a_valid_observed_date(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={"species": "American Robin", "observed_on": ""},
    )

    assert response.status_code == 400
    assert b"Choose the date you saw this bird." in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Sighting.id))) == 0


def test_sighting_log_saves_manual_coordinates_only_for_the_owner(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.post(
        "/sightings",
        data={
            "species": "American Robin",
            "observed_on": "2026-06-02",
            "latitude": "37.7749",
            "longitude": "-122.4194",
        },
    )

    assert response.status_code == 302
    dashboard = client.get("/dashboard")
    assert b"Location: 37.774900, -122.419400" in dashboard.data
    with app.app_context():
        sighting = db.session.scalar(db.select(Sighting))
        assert sighting is not None
        assert sighting.user_id == 1
        assert sighting.latitude == pytest.approx(37.7749)
        assert sighting.longitude == pytest.approx(-122.4194)
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.commit()

    other_client = app.test_client()
    other_client.post(
        "/login",
        data={"email": "other@example.com", "password": "another-strong-password"},
    )
    assert b"37.774900" not in other_client.get("/dashboard").data


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        ("90.1", "20"),
        ("-91", "1"),
        ("20", "180.1"),
        ("4", ""),
        ("NaN", "3"),
        ("Infinity", "0"),
    ],
)
def test_sighting_log_rejects_invalid_coordinates(
    client, app, latitude, longitude
):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.post(
        "/sightings",
        data={
            "species": "American Robin",
            "observed_on": "2026-06-02",
            "latitude": latitude,
            "longitude": longitude,
        },
    )

    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Sighting.id))) == 0


def test_dashboard_only_shows_sightings_belonging_to_signed_in_user(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add(Sighting(user_id=other_user.id, species="Blue jay"))
        db.session.commit()

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    dashboard = client.get("/dashboard")

    assert b'<p class="stat-value">0</p>' in dashboard.data
    assert b"Blue jay" not in dashboard.data


def _png_photo():
    image = BytesIO()
    Image.new("RGB", (4, 3), color=(28, 92, 63)).save(image, format="PNG")
    image.seek(0)
    return image


def _wav_recording():
    recording = BytesIO()
    with wave.open(recording, "wb") as audio_file:
        audio_file.setnchannels(1)
        audio_file.setsampwidth(2)
        audio_file.setframerate(8000)
        audio_file.writeframes(b"\x00\x00" * 800)
    recording.seek(0)
    return recording


def _wikipedia_details():
    return {
        "scientific_name": "Cardinalis cardinalis",
        "description": "A bird native to North America.",
        "wikipedia_url": "https://en.wikipedia.org/wiki/Northern_cardinal",
        "wikidata_url": "https://www.wikidata.org/wiki/Q840",
        "warning": None,
    }


def test_sighting_photo_is_validated_stored_and_private(monkeypatch, client, app):
    monkeypatch.setattr(
        birdbuddy_app,
        "_identify_bird",
        lambda _photo: ("Northern Cardinal", 0.94),
    )
    monkeypatch.setattr(birdbuddy_app, "_fetch_wikipedia_details", lambda _label: _wikipedia_details())
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    upload_response = client.post(
        "/sightings",
        data={
            "species": "Robin",
            "notes": "On the fence.",
            "observed_on": "2026-05-14",
            "gallery_photo": (_png_photo(), "garden.png"),
        },
    )

    assert upload_response.status_code == 302
    with app.app_context():
        sighting = db.session.scalar(db.select(Sighting).where(Sighting.species == "Robin"))
        assert sighting is not None
        assert sighting.photo_filename.endswith(".png")
        assert sighting.identification_label == "Northern Cardinal"
        assert sighting.confidence_score == pytest.approx(0.94)
        assert sighting.scientific_name == "Cardinalis cardinalis"
        assert sighting.wikipedia_description == "A bird native to North America."
        assert sighting.wikipedia_url == "https://en.wikipedia.org/wiki/Northern_cardinal"
        sighting_id = sighting.id
        stored_photo = os.path.join(app.instance_path, "uploads", sighting.photo_filename)
        assert os.path.isfile(stored_photo)

    image_response = client.get(f"/sightings/{sighting_id}/photo")
    assert image_response.status_code == 200
    assert image_response.mimetype == "image/png"
    with Image.open(BytesIO(image_response.data)) as image:
        assert image.size == (4, 3)
    owner_dashboard = client.get("/dashboard")
    assert b"AI suggestion is Northern Cardinal" in owner_dashboard.data
    assert b"Your entered species was kept." in owner_dashboard.data

    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.commit()

    other_client = app.test_client()
    other_login = other_client.post(
        "/login",
        data={"email": "other@example.com", "password": "another-strong-password"},
    )
    assert other_login.status_code == 302
    other_dashboard = other_client.get("/dashboard")
    assert b"Welcome back, Other watcher." in other_dashboard.data
    assert other_client.get(f"/sightings/{sighting_id}/photo").status_code == 404


def test_audio_recording_upload_is_saved_playable_and_private(client, app, monkeypatch):
    monkeypatch.setattr(birdbuddy_app, "_identify_bird_audio", lambda _path: [])
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    upload_response = client.post(
        "/sightings",
        data={
            "gallery_audio": (_wav_recording(), "garden.wav"),
            "observed_on": "2026-05-14",
        },
    )

    assert upload_response.status_code == 302
    with app.app_context():
        sighting = db.session.scalar(
            db.select(Sighting).where(Sighting.audio_filename.is_not(None))
        )
        assert sighting is not None
        assert sighting.audio_filename.endswith(".wav")
        assert sighting.audio_detections == "[]"
        sighting_id = sighting.id
        audio_path = os.path.join(app.instance_path, "uploads", sighting.audio_filename)
        assert os.path.isfile(audio_path)

    audio_response = client.get(f"/sightings/{sighting_id}/audio")

    assert audio_response.status_code == 200
    assert audio_response.mimetype == "audio/wav"
    assert audio_response.data.startswith(b"RIFF")
    assert audio_response.headers["Cache-Control"] == "private, no-store"
    dashboard = client.get("/dashboard")
    assert f"/sightings/{sighting_id}/audio".encode() in dashboard.data
    assert b"Your bird sound recording has been saved." in dashboard.data
    assert b"BirdNET analyzed this recording but found no bird detections." in dashboard.data

    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.commit()
    other_client = app.test_client()
    other_client.post(
        "/login",
        data={"email": "other@example.com", "password": "another-strong-password"},
    )
    assert other_client.get(f"/sightings/{sighting_id}/audio").status_code == 404


def test_sighting_rejects_invalid_and_oversized_audio(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    invalid_response = client.post(
        "/sightings",
        data={
            "gallery_audio": (BytesIO(b"not audio"), "bird.wav"),
            "observed_on": "2026-05-14",
        },
    )
    oversized_response = client.post(
        "/sightings",
        data={
            "gallery_audio": (
                BytesIO(b"x" * (MAX_AUDIO_SIZE + 1)),
                "bird.wav",
            ),
            "observed_on": "2026-05-14",
        },
    )

    assert invalid_response.status_code == 400
    assert b"not a valid supported audio recording" in invalid_response.data
    assert oversized_response.status_code == 400
    assert b"Audio must be 10 MB or smaller." in oversized_response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Sighting.id))) == 0


def test_birdnet_audio_predictions_aggregate_species_and_keep_top_score(monkeypatch):
    class Prediction:
        unprocessable_inputs = []

        def to_dataframe(self):
            return self

        def to_dict(self, orient):
            assert orient == "records"
            return [
                {
                    "species_name": "Turdus migratorius_American Robin",
                    "confidence": 0.42,
                    "start_time": 0.0,
                    "end_time": 3.0,
                },
                {
                    "species_name": "Turdus migratorius_American Robin",
                    "confidence": 0.81,
                    "start_time": 3.0,
                    "end_time": 6.0,
                },
                {
                    "species_name": "Cyanocitta cristata_Blue Jay",
                    "confidence": 0.67,
                    "start_time": 6.0,
                    "end_time": 9.0,
                },
            ]

    class Model:
        def predict(self, path, **options):
            assert path == "recording.wav"
            assert options == {"n_producers": 1, "n_workers": 1, "top_k": None}
            return Prediction()

    monkeypatch.setattr(birdbuddy_app, "_load_bird_audio_model", lambda: Model())

    detections = birdbuddy_app._run_birdnet_audio_prediction("recording.wav")

    assert [detection["common_name"] for detection in detections] == [
        "American Robin",
        "Blue Jay",
    ]
    assert detections[0]["score"] == 0.81
    assert detections[0]["start_time"] == 3.0
    assert detections[0]["end_time"] == 6.0


def test_birdnet_successful_empty_result_is_distinct_from_failure(monkeypatch):
    class Prediction:
        unprocessable_inputs = []

        def to_dataframe(self):
            return self

        def to_dict(self, orient):
            return []

    class Model:
        def predict(self, _path, **_options):
            return Prediction()

    monkeypatch.setattr(birdbuddy_app, "_load_bird_audio_model", lambda: Model())

    assert birdbuddy_app._run_birdnet_audio_prediction("silent.wav") == []


def test_audio_inference_failure_saves_recording_without_fake_detections(
    client, app, monkeypatch
):
    def fail_identification(_path):
        raise BirdAudioIdentificationError("BirdNET is temporarily unavailable.")

    monkeypatch.setattr(birdbuddy_app, "_identify_bird_audio", fail_identification)
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={
            "gallery_audio": (_wav_recording(), "garden.wav"),
            "observed_on": "2026-05-14",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"BirdNET is temporarily unavailable." in response.data
    assert b"BirdNET analyzed this recording but found no bird detections." not in response.data
    with app.app_context():
        sighting = db.session.scalar(
            db.select(Sighting).where(Sighting.audio_filename.is_not(None))
        )
        assert sighting is not None
        assert sighting.audio_detections is None


def test_sighting_species_comes_from_model_prediction(monkeypatch, client, app):
    monkeypatch.setattr(
        birdbuddy_app,
        "_identify_bird",
        lambda _photo: ("Northern Cardinal", 0.95),
    )
    monkeypatch.setattr(birdbuddy_app, "_fetch_wikipedia_details", lambda _label: _wikipedia_details())
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={
            "gallery_photo": (_png_photo(), "bird.png"),
            "observed_on": "2026-05-14",
        },
    )

    assert response.status_code == 302
    with app.app_context():
        sighting = db.session.scalar(db.select(Sighting))
        assert sighting is not None
        assert sighting.species == "Northern Cardinal"
        assert sighting.confidence_score == pytest.approx(0.95)
        sighting_id = sighting.id
    dashboard = client.get("/dashboard")
    assert b"AI suggestion is Northern Cardinal" in dashboard.data
    assert b"Cardinalis cardinalis" in dashboard.data
    assert b"95.0%" in dashboard.data
    assert b"Wikipedia article" in dashboard.data
    assert f'src="/sightings/{sighting_id}/photo"'.encode() in dashboard.data
    assert b"Low confidence" not in dashboard.data


def test_dashboard_flags_low_confidence_predictions(monkeypatch, client):
    monkeypatch.setattr(
        birdbuddy_app,
        "_identify_bird",
        lambda _photo: ("Northern Cardinal", 0.42),
    )
    monkeypatch.setattr(birdbuddy_app, "_fetch_wikipedia_details", lambda _label: _wikipedia_details())
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    client.post(
        "/sightings",
        data={
            "gallery_photo": (_png_photo(), "bird.png"),
            "observed_on": "2026-05-14",
        },
    )

    dashboard = client.get("/dashboard")
    assert b"42.0%" in dashboard.data
    assert b"Low confidence. Treat this identification as uncertain." in dashboard.data


def test_wikipedia_failure_keeps_model_result_without_fabricated_details(monkeypatch, client, app):
    monkeypatch.setattr(
        birdbuddy_app,
        "_identify_bird",
        lambda _photo: ("American Robin", 0.82),
    )

    def fail_wikipedia(_label):
        raise WikipediaDetailsError("Wikipedia has no matching article for this species.")

    monkeypatch.setattr(birdbuddy_app, "_fetch_wikipedia_details", fail_wikipedia)
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    client.post(
        "/sightings",
        data={
            "gallery_photo": (_png_photo(), "bird.png"),
            "observed_on": "2026-05-14",
        },
    )

    dashboard = client.get("/dashboard")
    assert b"American Robin" in dashboard.data
    assert b"82.0%" in dashboard.data
    assert b"Scientific name unavailable from Wikidata." in dashboard.data
    assert b"Wikipedia article unavailable" in dashboard.data
    assert b"Wikipedia has no matching article for this species." in dashboard.data
    with app.app_context():
        sighting = db.session.scalar(db.select(Sighting))
        assert sighting is not None
        assert sighting.identification_label == "American Robin"
        assert sighting.scientific_name is None
        assert sighting.wikipedia_description is None


def test_sighting_is_saved_unidentified_when_model_fails(monkeypatch, client, app):
    def fail_identification(_photo):
        raise BirdIdentificationError("The bird model could not be loaded.")

    monkeypatch.setattr(birdbuddy_app, "_identify_bird", fail_identification)
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={
            "gallery_photo": (_png_photo(), "bird.png"),
            "observed_on": "2026-05-14",
        },
    )

    assert response.status_code == 302
    with app.app_context():
        sighting = db.session.scalar(db.select(Sighting))
        assert sighting is not None
        assert sighting.species is None
        assert sighting.photo_filename
    dashboard = client.get("/dashboard")
    assert b"couldn&#39;t identify the photo" in dashboard.data
    assert b"The bird model could not be loaded." in dashboard.data
    assert b"Unidentified bird" in dashboard.data


def test_identification_returns_top_label_from_model_outputs(monkeypatch):
    class FakeSession:
        def run(self, _outputs, _inputs):
            return [np.asarray([[0.1, 0.9]], dtype=np.float32)]

    monkeypatch.setattr(
        birdbuddy_app,
        "_load_bird_classifier",
        lambda: (
            FakeSession(),
            ("DOVE", "NORTHERN CARDINAL"),
            "pixel_values",
            np,
            np.zeros((1, 1, 3), dtype=np.float32),
            np.ones((1, 1, 3), dtype=np.float32),
            260,
            260,
            Image.Resampling.NEAREST,
        ),
    )

    species, confidence = birdbuddy_app._identify_bird(_png_photo().getvalue())
    assert species == "Northern Cardinal"
    assert confidence == pytest.approx(np.exp(0.8) / (1 + np.exp(0.8)))


def test_wikipedia_details_include_real_scientific_name_and_sources(monkeypatch):
    def fake_json_fetch(url):
        if "en.wikipedia.org" in url:
            return {
                "type": "standard",
                "titles": {"canonical": "American robin"},
                "extract": "The American robin is a bird.",
                "content_urls": {
                    "desktop": {"page": "https://en.wikipedia.org/wiki/American_robin"}
                },
                "wikibase_item": "Q460967",
            }
        assert "query.wikidata.org/sparql" in url
        return {
            "results": {
                "bindings": [
                    {"scientificName": {"value": "Turdus migratorius"}}
                ]
            }
        }

    monkeypatch.setattr(birdbuddy_app, "_fetch_wikimedia_json", fake_json_fetch)

    details = birdbuddy_app._fetch_wikipedia_details("American Robin")

    assert details["scientific_name"] == "Turdus migratorius"
    assert details["description"] == "The American robin is a bird."
    assert details["wikipedia_url"] == "https://en.wikipedia.org/wiki/American_robin"
    assert details["wikidata_url"] == "https://www.wikidata.org/wiki/Q460967"
    assert details["warning"] is None


def test_bird_article_sections_are_extracted_only_from_matching_sections(monkeypatch):
    extract = (
        "Intro text.\n\n"
        "== Description ==\nBrown feathers and a red breast.\n\n"
        "== Distribution and habitat ==\nWoodland and open farmland.\n\n"
        "== Behavior ==\nIt sings at dawn.\n\n"
        "=== Diet ===\nIt eats insects and berries."
    )
    monkeypatch.setattr(
        birdbuddy_app,
        "_fetch_wikipedia_details",
        lambda _name: {
            "scientific_name": "Turdus migratorius",
            "description": "A bird.",
            "wikipedia_url": "https://en.wikipedia.org/wiki/American_robin",
            "wikidata_url": "https://www.wikidata.org/wiki/Q460967",
            "wikipedia_title": "American robin",
            "warning": None,
        },
    )
    monkeypatch.setattr(
        birdbuddy_app,
        "_fetch_wikimedia_json",
        lambda _url: {
            "query": {
                "pages": [
                    {
                        "title": "American robin",
                        "extract": extract,
                    }
                ]
            }
        },
    )

    details = birdbuddy_app._fetch_bird_library_details("American Robin")

    assert details["habitat"] == "Woodland and open farmland."
    assert details["food"] == "It eats insects and berries."
    assert details["characteristics"] == "Brown feathers and a red breast."
    assert details["interesting_facts"] == "It sings at dawn."
    assert details["wikipedia_url"] == "https://en.wikipedia.org/wiki/American_robin"


def test_bird_library_lists_only_the_signed_in_users_species(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add_all(
            [
                Sighting(user_id=1, species="Robin"),
                Sighting(user_id=other_user.id, species="Blue jay"),
            ]
        )
        db.session.commit()

    assert client.get("/birds").status_code == 302
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.get("/birds")

    assert response.status_code == 200
    assert b"Robin" in response.data
    assert b"Blue jay" not in response.data
    assert b"/birds/robin" in response.data
    assert client.get("/birds/blue%20jay").status_code == 404


def test_life_list_first_seen_and_total_follow_sighting_changes(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        oldest_sighting = Sighting(
            user_id=1,
            species="American Robin",
            photo_filename="oldest-robin.png",
            observed_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
        )
        db.session.add_all(
            [
                oldest_sighting,
                Sighting(
                    user_id=1,
                    species="American Robin",
                    observed_at=datetime(2026, 2, 10, tzinfo=timezone.utc),
                ),
                Sighting(
                    user_id=other_user.id,
                    species="American Robin",
                    observed_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
                ),
            ]
        )
        db.session.commit()
        oldest_sighting_id = oldest_sighting.id

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    initial_life_list = client.get("/birds")
    assert b"2 total sightings" in initial_life_list.data
    assert b"First seen Jan 10, 2026" in initial_life_list.data
    assert initial_life_list.data.count(b'class="bird-library-card"') == 1

    added_response = client.post(
        "/sightings",
        data={
            "species": "American Robin",
            "observed_on": "2026-03-10",
        },
    )
    assert added_response.status_code == 302
    updated_life_list = client.get("/birds")
    assert b"3 total sightings" in updated_life_list.data
    assert b"First seen Jan 10, 2026" in updated_life_list.data

    deleted_response = client.post(
        f"/identification-history/{oldest_sighting_id}/delete"
    )
    assert deleted_response.status_code == 302
    refreshed_life_list = client.get("/birds")
    assert b"2 total sightings" in refreshed_life_list.data
    assert b"First seen Feb 10, 2026" in refreshed_life_list.data


def test_audio_favorite_matches_are_private_to_each_user(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add_all(
            [
                Sighting(
                    user_id=1,
                    species="American Robin",
                    audio_filename="owner.wav",
                    audio_detections=(
                        '[{"common_name":"American Robin",'
                        '"scientific_name":"Turdus migratorius",'
                        '"score":0.82,"start_time":0.0,"end_time":3.0}]'
                    ),
                ),
                Sighting(
                    user_id=other_user.id,
                    species="American Robin",
                    audio_filename="other.wav",
                    audio_detections=(
                        '[{"common_name":"American Robin",'
                        '"scientific_name":"Turdus migratorius",'
                        '"score":0.82,"start_time":0.0,"end_time":3.0}]'
                    ),
                ),
                BirdFavorite(
                    user_id=1,
                    species_key="american robin",
                    common_name="American Robin",
                ),
            ]
        )
        other_user_id = other_user.id
        db.session.commit()

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    owner_history = client.get("/identification-history")
    owner_library = client.get("/birds")
    assert b"Your favorite" in owner_history.data
    assert b"BirdNET score: 0.820" in owner_history.data
    assert b"aria-pressed=\"true\"" in owner_library.data

    other_client = app.test_client()
    other_client.post(
        "/login",
        data={"email": "other@example.com", "password": "another-strong-password"},
    )
    other_history = other_client.get("/identification-history")
    other_library = other_client.get("/birds")
    assert b"Your favorite" not in other_history.data
    assert b"Add favorite" in other_library.data

    added = other_client.post(
        "/birds/American%20Robin/favorite",
        data={"action": "add", "return_to": "library"},
    )
    assert added.status_code == 302
    with app.app_context():
        favorites = db.session.scalars(
            db.select(BirdFavorite).order_by(BirdFavorite.user_id)
        ).all()
        assert [(favorite.user_id, favorite.species_key) for favorite in favorites] == [
            (1, "american robin"),
            (other_user_id, "american robin"),
        ]


def test_bird_library_search_matches_names_scientific_names_and_habitat(
    monkeypatch, client, app
):
    profile_fetches = []

    def fetch_profile(name):
        profile_fetches.append(name)
        if name == "American Robin":
            return {
                "scientific_name": "Turdus migratorius",
                "description": None,
                "habitat": "Woodlands and open fields",
                "food": None,
                "characteristics": None,
                "interesting_facts": None,
                "wikipedia_url": "https://en.wikipedia.org/wiki/American_robin",
                "wikidata_url": None,
            }
        return {
            "scientific_name": "Ardea herodias",
            "description": None,
            "habitat": "Marshes and wetlands",
            "food": None,
            "characteristics": None,
            "interesting_facts": None,
            "wikipedia_url": "https://en.wikipedia.org/wiki/Green_heron",
            "wikidata_url": None,
        }

    monkeypatch.setattr(birdbuddy_app, "_fetch_bird_library_details", fetch_profile)
    with app.app_context():
        db.session.add_all(
            [
                Sighting(user_id=1, species="American Robin"),
                Sighting(user_id=1, species="Green Heron"),
            ]
        )
        db.session.commit()
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    for query in ("american", "Turdus migratorius", "open fields"):
        response = client.get("/birds", query_string={"q": query})

        assert response.status_code == 200
        assert b"American Robin" in response.data
        assert b"Green Heron" not in response.data
        assert b'name="q"' in response.data

    assert profile_fetches == ["American Robin", "Green Heron"]

    no_match = client.get("/birds", query_string={"q": "desert"})

    assert no_match.status_code == 200
    assert b"No birds match that search." in no_match.data
    assert b"different bird name, scientific name, or habitat" in no_match.data
    assert b"Green Heron" not in no_match.data
    assert profile_fetches == ["American Robin", "Green Heron"]


def test_identification_history_shows_only_the_users_photo_results(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        own_result = Sighting(
            user_id=1,
            species="Northern Cardinal",
            photo_filename="own-photo.png",
            identification_label="Northern Cardinal",
            confidence_score=0.94,
            scientific_name="Cardinalis cardinalis",
        )
        db.session.add_all(
            [
                own_result,
                Sighting(
                    user_id=1,
                    species=None,
                    photo_filename="unidentified-photo.png",
                ),
                Sighting(
                    user_id=1,
                    species="Robin",
                    photo_filename=None,
                ),
                Sighting(
                    user_id=other_user.id,
                    species="Blue jay",
                    photo_filename="other-photo.png",
                    identification_label="Blue jay",
                ),
            ]
        )
        db.session.commit()
        own_result_id = own_result.id
        other_result_id = db.session.scalar(
            db.select(Sighting.id).where(Sighting.user_id == other_user.id)
        )

    assert client.get("/identification-history").status_code == 302
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.get("/identification-history")

    assert response.status_code == 200
    assert b"Northern Cardinal" in response.data
    assert b"Cardinalis cardinalis" in response.data
    assert b"No AI identification returned" in response.data
    assert b"Blue jay" not in response.data
    assert f"/sightings/{own_result_id}/photo".encode() in response.data
    assert f"/sightings/{other_result_id}/photo".encode() not in response.data
    dashboard = client.get("/dashboard")
    assert b'href="/identification-history"' in dashboard.data


def test_user_can_delete_only_their_own_identification_history(client, app):
    upload_directory = os.path.join(app.instance_path, "uploads")
    os.makedirs(upload_directory, exist_ok=True)
    own_photo_path = os.path.join(upload_directory, "owned-result.png")
    own_audio_path = os.path.join(upload_directory, "owned-recording.wav")
    with open(own_photo_path, "wb") as photo_file:
        photo_file.write(b"test photo")
    with open(own_audio_path, "wb") as audio_file:
        audio_file.write(b"test audio")

    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        own_result = Sighting(
            user_id=1,
            species="American Robin",
            photo_filename="owned-result.png",
            audio_filename="owned-recording.wav",
            identification_label="American Robin",
        )
        other_result = Sighting(
            user_id=other_user.id,
            species="Blue jay",
            photo_filename="other-result.png",
            identification_label="Blue jay",
        )
        db.session.add_all([own_result, other_result])
        db.session.commit()
        own_result_id = own_result.id
        other_result_id = other_result.id

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.post(
        f"/identification-history/{own_result_id}/delete",
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/identification-history")
    assert not os.path.exists(own_photo_path)
    assert not os.path.exists(own_audio_path)
    with app.app_context():
        assert db.session.get(Sighting, own_result_id) is None
        assert db.session.get(Sighting, other_result_id) is not None

    forbidden_delete = client.post(
        f"/identification-history/{other_result_id}/delete"
    )

    assert forbidden_delete.status_code == 404
    with app.app_context():
        assert db.session.get(Sighting, other_result_id) is not None


def test_bird_detail_fetches_and_caches_wikipedia_profile(monkeypatch, client, app):
    details = {
        "scientific_name": "Turdus migratorius",
        "description": "A migratory bird.",
        "habitat": "Woodland and open farmland.",
        "food": "Insects and berries.",
        "characteristics": "Brown back and reddish-orange breast.",
        "interesting_facts": "It sings at dawn.",
        "wikipedia_url": "https://en.wikipedia.org/wiki/American_robin",
        "wikidata_url": "https://www.wikidata.org/wiki/Q460967",
    }
    fetches = []

    def fetch_profile(name):
        fetches.append(name)
        return details

    monkeypatch.setattr(birdbuddy_app, "_fetch_bird_library_details", fetch_profile)
    with app.app_context():
        db.session.add(Sighting(user_id=1, species="American Robin"))
        db.session.commit()
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.get("/birds/american%20robin")
    second_response = client.get("/birds/american%20robin")

    assert response.status_code == 200
    assert b"Woodland and open farmland." in response.data
    assert b"Insects and berries." in response.data
    assert b"Brown back and reddish-orange breast." in response.data
    assert b"It sings at dawn." in response.data
    assert b"Turdus migratorius" in response.data
    assert b"https://en.wikipedia.org/wiki/American_robin" in response.data
    assert b"CC BY-SA 4.0" in response.data
    assert second_response.status_code == 200
    assert fetches == ["American Robin"]
    with app.app_context():
        profile = db.session.get(BirdProfile, "american robin")
        assert profile is not None
        assert profile.food == "Insects and berries."


def test_bird_detail_displays_not_available_for_missing_wikipedia_sections(monkeypatch, client, app):
    monkeypatch.setattr(
        birdbuddy_app,
        "_fetch_bird_library_details",
        lambda _name: {
            "scientific_name": None,
            "description": None,
            "habitat": None,
            "food": None,
            "characteristics": None,
            "interesting_facts": None,
            "wikipedia_url": "https://en.wikipedia.org/wiki/Unknown_bird",
            "wikidata_url": None,
        },
    )
    with app.app_context():
        db.session.add(Sighting(user_id=1, species="Unknown bird"))
        db.session.commit()
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.get("/birds/unknown%20bird")

    assert response.status_code == 200
    assert response.data.count(b"Not available") >= 5
    assert b"https://en.wikipedia.org/wiki/Unknown_bird" in response.data


def test_sighting_rejects_invalid_photo_contents(client, app):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={
            "gallery_photo": (BytesIO(b"not an image"), "bird.png"),
            "observed_on": "2026-05-14",
        },
    )

    assert response.status_code == 400
    assert b"not a valid JPEG, PNG, or WebP image" in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Sighting.id))) == 0


def test_sighting_rejects_photos_over_five_megabytes(client):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )

    response = client.post(
        "/sightings",
        data={
            "gallery_photo": (BytesIO(b"x" * (MAX_PHOTO_SIZE + 1)), "bird.jpg"),
            "observed_on": "2026-05-14",
        },
    )

    assert response.status_code == 400
    assert b"Photo must be 5 MB or smaller." in response.data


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


def test_overpass_results_include_named_parks_and_wetlands_nearest_first():
    places = birdbuddy_app._parse_overpass_places(
        {
            "elements": [
                {
                    "type": "way",
                    "id": 20,
                    "center": {"lat": 37.78, "lon": -122.41},
                    "tags": {"natural": "wetland", "name": "Heron Marsh"},
                },
                {
                    "type": "node",
                    "id": 10,
                    "lat": 37.7749,
                    "lon": -122.4194,
                    "tags": {"leisure": "park", "name": "Riverside Park"},
                },
                {
                    "type": "node",
                    "id": 30,
                    "lat": 37.775,
                    "lon": -122.4194,
                    "tags": {"landuse": "park"},
                },
                {
                    "type": "node",
                    "id": 40,
                    "lat": 37.775,
                    "lon": -122.4194,
                    "tags": {"amenity": "cafe", "name": "Not a park"},
                },
            ]
        },
        37.7749,
        -122.4194,
    )

    assert [place["name"] for place in places] == [
        "Riverside Park",
        "Unnamed mapped park",
        "Heron Marsh",
    ]
    assert [place["category"] for place in places] == ["Park", "Park", "Wetland"]
    assert places[0]["distance_km"] == pytest.approx(0)
    assert places[0]["osm_url"] == "https://www.openstreetmap.org/node/10"


def test_overpass_request_is_limited_and_returns_an_empty_result(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, _exception_type, _exception, _traceback):
            return False

        def read(self, limit):
            assert limit == 2_000_001
            return b'{"elements":[]}'

    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(birdbuddy_app, "urlopen", fake_urlopen)

    assert birdbuddy_app._fetch_nearby_places(37.7749, -122.4194) == []
    request = captured["request"]
    query = parse_qs(request.data.decode("utf-8"))["data"][0]
    assert request.full_url == "https://overpass-api.de/api/interpreter"
    assert captured["timeout"] == 20
    assert "around:5000,37.774900,-122.419400" in query
    assert '["leisure"="park"]' in query
    assert '["natural"="wetland"]' in query
    assert "out center 50;" in query


def test_nearby_places_page_uses_only_the_users_saved_location(
    monkeypatch, client, app
):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add_all(
            [
                Sighting(
                    user_id=1,
                    species="Robin",
                    latitude=37.7749,
                    longitude=-122.4194,
                    observed_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
                ),
                Sighting(
                    user_id=other_user.id,
                    species="Blue jay",
                    latitude=45.0,
                    longitude=-73.0,
                ),
            ]
        )
        db.session.commit()

    assert client.get("/nearby-places").status_code == 302
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    initial_page = client.get("/nearby-places")

    assert initial_page.status_code == 200
    assert b'value="37.7749"' in initial_page.data
    assert b'value="-122.4194"' in initial_page.data
    assert b'45.0' not in initial_page.data
    assert b'-73.0' not in initial_page.data

    def fake_places(latitude, longitude):
        assert (latitude, longitude) == (37.7749, -122.4194)
        return [
            {
                "category": "Park",
                "distance_km": 0.4,
                "latitude": 37.775,
                "longitude": -122.42,
                "name": "Riverside Park",
                "osm_url": "https://www.openstreetmap.org/way/10",
            }
        ]

    monkeypatch.setattr(birdbuddy_app, "_fetch_nearby_places", fake_places)
    results = client.post(
        "/nearby-places",
        data={"latitude": "37.7749", "longitude": "-122.4194"},
    )

    assert results.status_code == 200
    assert b"Riverside Park" in results.data
    assert b"0.4 km away" in results.data
    assert b"OpenStreetMap contributors" in results.data
    assert b'id="nearby-map"' in results.data
    assert b"Find nearby places" in results.data


def test_nearby_places_distinguishes_empty_results_from_service_errors(
    monkeypatch, client
):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    monkeypatch.setattr(birdbuddy_app, "_fetch_nearby_places", lambda *_args: [])
    empty_results = client.post(
        "/nearby-places",
        data={"latitude": "40", "longitude": "-75"},
    )

    assert empty_results.status_code == 200
    assert b"No mapped parks or wetlands found nearby." in empty_results.data
    assert b"PLACE SEARCH UNAVAILABLE" not in empty_results.data

    def fail_lookup(_latitude, _longitude):
        raise NearbyPlacesError("OpenStreetMap could not be reached.")

    monkeypatch.setattr(birdbuddy_app, "_fetch_nearby_places", fail_lookup)
    failed_results = client.post(
        "/nearby-places",
        data={"latitude": "40", "longitude": "-75"},
    )

    assert failed_results.status_code == 502
    assert b"OpenStreetMap could not be reached." in failed_results.data
    assert b"No sample places are shown." in failed_results.data


def test_nearby_places_requires_complete_valid_coordinates(client, monkeypatch):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    monkeypatch.setattr(
        birdbuddy_app,
        "_fetch_nearby_places",
        lambda *_args: pytest.fail("The lookup must not run for invalid coordinates."),
    )

    missing_location = client.post("/nearby-places", data={})
    invalid_location = client.post(
        "/nearby-places",
        data={"latitude": "91", "longitude": "-75"},
    )
    partial_location = client.post(
        "/nearby-places",
        data={"latitude": "40"},
    )

    assert missing_location.status_code == 400
    assert b"Enter coordinates or use my location" in missing_location.data
    assert invalid_location.status_code == 400
    assert b"Latitude must be between -90 and 90." in invalid_location.data
    assert partial_location.status_code == 400
    assert b"Enter both latitude and longitude" in partial_location.data


def test_birdnet_week_uses_four_blocks_per_month():
    assert birdbuddy_app._birdnet_week_for_date(datetime(2026, 1, 1).date()) == 1
    assert birdbuddy_app._birdnet_week_for_date(datetime(2026, 1, 8).date()) == 2
    assert birdbuddy_app._birdnet_week_for_date(datetime(2026, 5, 15).date()) == 19
    assert birdbuddy_app._birdnet_week_for_date(datetime(2026, 12, 31).date()) == 48


def test_birdnet_geo_filters_nonbirds_and_sorts_model_scores(monkeypatch):
    class PredictionFrame:
        def to_dict(self, orient):
            assert orient == "records"
            return [
                {
                    "species_name": "Turdus migratorius_American Robin",
                    "confidence": 0.42,
                },
                {
                    "species_name": "Vulpes vulpes_Red Fox",
                    "confidence": 0.97,
                },
                {
                    "species_name": "Cardinalis cardinalis_Northern Cardinal",
                    "confidence": 0.73,
                },
            ]

    class Prediction:
        def to_dataframe(self, sort_by):
            assert sort_by == "confidences"
            return PredictionFrame()

    class Model:
        def predict(self, latitude, longitude, week, min_confidence):
            assert (latitude, longitude, week) == (37.5, -122.2, 19)
            assert min_confidence == birdbuddy_app.BIRDNET_GEO_MIN_SCORE
            return Prediction()

    monkeypatch.setattr(birdbuddy_app, "_load_bird_geo_model", lambda: Model())
    monkeypatch.setattr(
        birdbuddy_app,
        "_load_birdnet_bird_taxonomy",
        lambda: {"turdus migratorius", "cardinalis cardinalis"},
    )

    estimates = birdbuddy_app._run_birdnet_geo_prediction(37.5, -122.2, 19)

    assert [estimate["common_name"] for estimate in estimates] == [
        "Northern Cardinal",
        "American Robin",
    ]
    assert [estimate["score"] for estimate in estimates] == [0.73, 0.42]


def test_birdnet_taxonomy_loader_keeps_only_aves(monkeypatch, tmp_path):
    import birdnet.utils.taxonomy_v4 as taxonomy_v4

    taxonomy_path = tmp_path / "taxonomy.csv"
    taxonomy_path.write_text(
        "scientific_name,taxon_group\n"
        "Turdus migratorius,Aves\n"
        "Vulpes vulpes,Mammalia\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        taxonomy_v4,
        "ensure_taxonomy_v4_available",
        lambda: taxonomy_path,
    )
    birdbuddy_app._load_birdnet_bird_taxonomy.cache_clear()

    try:
        assert birdbuddy_app._load_birdnet_bird_taxonomy() == frozenset(
            {"turdus migratorius"}
        )
    finally:
        birdbuddy_app._load_birdnet_bird_taxonomy.cache_clear()


def test_seasonal_estimates_prefill_only_the_users_latest_location(
    monkeypatch, client, app
):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add_all(
            [
                Sighting(
                    user_id=1,
                    species="Robin",
                    latitude=37.7749,
                    longitude=-122.4194,
                    observed_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
                ),
                Sighting(
                    user_id=other_user.id,
                    species="Blue jay",
                    latitude=45.0,
                    longitude=-73.0,
                ),
            ]
        )
        db.session.commit()

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    page = client.get("/migration-estimates")

    assert page.status_code == 200
    assert b'value="37.7749"' in page.data
    assert b'value="-122.4194"' in page.data
    assert b'45.0' not in page.data
    assert b'-73.0' not in page.data

    captured = {}

    def estimate(latitude, longitude, week):
        captured.update(latitude=latitude, longitude=longitude, week=week)
        return [
            {
                "common_name": "American Robin",
                "scientific_name": "Turdus migratorius",
                "score": 0.82,
            }
        ]

    monkeypatch.setattr(birdbuddy_app, "_birdnet_week_for_date", lambda _today: 19)
    monkeypatch.setattr(birdbuddy_app, "_estimate_seasonal_birds", estimate)
    results = client.post(
        "/migration-estimates",
        data={"latitude": "35.5", "longitude": "-120.25", "submit": "Show seasonal estimates"},
    )

    assert results.status_code == 200
    assert captured == {"latitude": 35.5, "longitude": -120.25, "week": 19}
    assert b"American Robin" in results.data
    assert b"BirdNET score: 0.820 (not a probability)" in results.data
    assert b"not proof that a bird is present or migrating" in results.data


def test_migration_notifications_are_deduplicated_and_skip_empty_or_failed_results(
    monkeypatch, client, app
):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    monkeypatch.setattr(birdbuddy_app, "_birdnet_week_for_date", lambda _today: 19)
    monkeypatch.setattr(
        birdbuddy_app,
        "_estimate_seasonal_birds",
        lambda *_args: [
            {
                "common_name": "American Robin",
                "scientific_name": "Turdus migratorius",
                "score": 0.82,
            }
        ],
    )
    data = {
        "latitude": "35.5",
        "longitude": "-120.25",
        "submit": "Show seasonal estimates",
    }

    assert client.post("/migration-estimates", data=data).status_code == 200
    assert client.post("/migration-estimates", data=data).status_code == 200

    with app.app_context():
        notifications = db.session.scalars(db.select(AppNotification)).all()
        assert len(notifications) == 1
        assert notifications[0].kind == "migration"
        assert "American Robin" in notifications[0].body
        assert "not confirmed migration" in notifications[0].body
        assert "35.5" not in notifications[0].dedupe_key

    monkeypatch.setattr(
        birdbuddy_app, "_estimate_seasonal_birds", lambda *_args: []
    )
    empty_results = client.post(
        "/migration-estimates",
        data={
            "latitude": "40",
            "longitude": "-75",
            "submit": "Show seasonal estimates",
        },
    )
    assert empty_results.status_code == 200

    def fail_estimation(_latitude, _longitude, _week):
        raise BirdGeoEstimationError("Seasonal estimates are unavailable.")

    monkeypatch.setattr(
        birdbuddy_app, "_estimate_seasonal_birds", fail_estimation
    )
    failed_results = client.post(
        "/migration-estimates",
        data={
            "latitude": "41",
            "longitude": "-74",
            "submit": "Show seasonal estimates",
        },
    )
    assert failed_results.status_code == 503
    with app.app_context():
        assert db.session.scalar(
            db.select(db.func.count(AppNotification.id))
        ) == 1


def test_seasonal_estimates_distinguish_empty_results_and_model_failure(
    monkeypatch, client
):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    monkeypatch.setattr(
        birdbuddy_app,
        "_estimate_seasonal_birds",
        lambda _latitude, _longitude, _week: [],
    )
    empty_results = client.post(
        "/migration-estimates",
        data={"latitude": "40", "longitude": "-75", "submit": "Show seasonal estimates"},
    )

    assert empty_results.status_code == 200
    assert b"No bird estimates for this location and week." in empty_results.data
    assert b"ESTIMATES UNAVAILABLE" not in empty_results.data

    def fail_estimation(_latitude, _longitude, _week):
        raise BirdGeoEstimationError("BirdNET's seasonal model could not be loaded.")

    monkeypatch.setattr(
        birdbuddy_app, "_estimate_seasonal_birds", fail_estimation
    )
    failed_results = client.post(
        "/migration-estimates",
        data={"latitude": "40", "longitude": "-75", "submit": "Show seasonal estimates"},
    )

    assert failed_results.status_code == 503
    assert b"seasonal model could not be loaded." in failed_results.data
    assert b"No bird estimates for this location and week." not in failed_results.data
    assert b"No substitute or sample species are shown." in failed_results.data


def test_seasonal_estimates_require_valid_coordinates(client, monkeypatch):
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    monkeypatch.setattr(
        birdbuddy_app,
        "_estimate_seasonal_birds",
        lambda *_args: pytest.fail("Inference must not run for invalid coordinates."),
    )

    missing_location = client.post("/migration-estimates", data={})
    invalid_location = client.post(
        "/migration-estimates",
        data={"latitude": "91", "longitude": "-75"},
    )
    partial_location = client.post(
        "/migration-estimates",
        data={"latitude": "40"},
    )

    assert missing_location.status_code == 400
    assert b"Enter coordinates or choose Use my location" in missing_location.data
    assert invalid_location.status_code == 400
    assert b"Latitude must be between -90 and 90." in invalid_location.data
    assert partial_location.status_code == 400
    assert b"Enter both latitude and longitude" in partial_location.data


def test_favorites_page_is_private_and_supports_add_and_remove(client, app):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        old_sighting = Sighting(user_id=1, species="American Robin")
        db.session.add_all(
            [
                old_sighting,
                Sighting(user_id=1, species="Northern Cardinal"),
                BirdFavorite(
                    user_id=1,
                    species_key="american robin",
                    common_name="American Robin",
                ),
                BirdFavorite(
                    user_id=other_user.id,
                    species_key="blue jay",
                    common_name="Blue jay",
                ),
            ]
        )
        db.session.flush()
        db.session.delete(old_sighting)
        db.session.commit()

    assert client.get("/favorites").status_code == 302
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    owner_favorites = client.get("/favorites")

    assert owner_favorites.status_code == 200
    assert b"American Robin" in owner_favorites.data
    assert b"Blue jay" not in owner_favorites.data
    assert b"Only you can see and manage these favorites." in owner_favorites.data

    removed = client.post(
        "/birds/american%20robin/favorite",
        data={"action": "remove", "return_to": "favorites"},
    )

    assert removed.status_code == 302
    assert removed.headers["Location"].endswith("/favorites")
    removed_favorites = client.get("/favorites")
    assert b'class="favorite-bird-card"' not in removed_favorites.data
    with app.app_context():
        assert db.session.get(BirdFavorite, (1, "american robin")) is None

    added = client.post(
        "/birds/northern%20cardinal/favorite",
        data={"action": "add", "return_to": "favorites"},
    )

    assert added.status_code == 302
    assert b"Northern Cardinal" in client.get("/favorites").data
    assert client.post(
        "/birds/blue%20jay/favorite",
        data={"action": "remove", "return_to": "favorites"},
    ).status_code == 404

    other_client = app.test_client()
    other_client.post(
        "/login",
        data={"email": "other@example.com", "password": "another-strong-password"},
    )
    other_favorites = other_client.get("/favorites")

    assert b"Blue jay" in other_favorites.data
    assert b"Northern Cardinal" not in other_favorites.data
    with app.app_context():
        assert db.session.scalar(
            db.select(BirdFavorite).where(
                BirdFavorite.user_id == 2,
                BirdFavorite.species_key == "blue jay",
            )
        ) is not None


def test_profile_shows_only_the_users_sighting_species_and_identification_totals(
    client, app
):
    with app.app_context():
        other_user = User(
            name="Other watcher",
            email="other@example.com",
            password_hash=generate_password_hash("another-strong-password"),
        )
        db.session.add(other_user)
        db.session.flush()
        db.session.add_all(
            [
                Sighting(
                    user_id=1,
                    species="American Robin",
                    identification_label="American Robin",
                    audio_filename="robin.wav",
                    audio_detections=(
                        '[{"common_name":"American Robin","scientific_name":"Turdus migratorius",'
                        '"score":0.9},{"common_name":"Song Sparrow",'
                        '"scientific_name":"Melospiza melodia","score":0.8}]'
                    ),
                ),
                Sighting(
                    user_id=1,
                    species=" american robin ",
                    audio_filename="empty.wav",
                    audio_detections="[]",
                ),
                Sighting(
                    user_id=1,
                    species="Northern Cardinal",
                    identification_label="Northern Cardinal",
                ),
                Sighting(
                    user_id=other_user.id,
                    species="Blue jay",
                    identification_label="Blue jay",
                    audio_filename="other.wav",
                    audio_detections=(
                        '[{"common_name":"Blue jay","scientific_name":"Cyanocitta cristata",'
                        '"score":0.9}]'
                    ),
                ),
            ]
        )
        db.session.commit()

    assert client.get("/profile").status_code == 302
    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    response = client.get("/profile")

    assert response.status_code == 200
    assert b'bird@example.com' in response.data
    assert b"TOTAL SIGHTINGS" in response.data
    assert b"UNIQUE SPECIES" in response.data
    assert b"AI IDENTIFICATIONS" in response.data
    assert b'<p class="stat-value">3</p>' in response.data
    assert b'<p class="stat-value">2</p>' in response.data
    assert b'<p class="stat-value">4</p>' in response.data
    assert b"Photos: 2" in response.data
    assert b"BirdNET audio detections: 2" in response.data
    assert b"Blue jay" not in response.data
    assert b'href="/profile"' in client.get("/dashboard").data


def test_profile_updates_name_and_normalized_email_and_rejects_duplicate(
    client, app
):
    with app.app_context():
        db.session.add(
            User(
                name="Another watcher",
                email="other@example.com",
                password_hash=generate_password_hash("another-strong-password"),
            )
        )
        db.session.commit()

    client.post(
        "/login",
        data={"email": "bird@example.com", "password": "a-strong-test-password"},
    )
    initial = client.get("/profile")
    assert b'value="bird@example.com"' in initial.data

    updated = client.post(
        "/profile",
        data={"name": "  New Name  ", "email": "NEW@EXAMPLE.COM"},
    )

    assert updated.status_code == 302
    assert updated.headers["Location"].endswith("/profile")
    with app.app_context():
        user = db.session.get(User, 1)
        assert user.name == "New Name"
        assert user.email == "new@example.com"
    assert b"New Name" in client.get("/profile").data

    duplicate = client.post(
        "/profile",
        data={"name": "Changed Name", "email": "OTHER@EXAMPLE.COM"},
    )

    assert duplicate.status_code == 200
    assert b"An account with that email already exists." in duplicate.data
    with app.app_context():
        user = db.session.get(User, 1)
        assert user.name == "New Name"
        assert user.email == "new@example.com"

    invalid = client.post(
        "/profile",
        data={"name": "  ", "email": "not-an-email"},
    )

    assert invalid.status_code == 200
    assert b"Enter your name." in invalid.data
    assert b"Enter a valid email address." in invalid.data
    with app.app_context():
        user = db.session.get(User, 1)
        assert user.name == "New Name"
        assert user.email == "new@example.com"
