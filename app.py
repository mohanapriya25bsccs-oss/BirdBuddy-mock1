import csv
import hmac
import json
import math
import os
import re
import secrets
import smtplib
import ssl
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from io import BytesIO
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

import click
from flask import (
    Flask,
    abort,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect, FlaskForm
from PIL import Image, ImageOps, UnidentifiedImageError
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import Float, MetaData, Text, event, func, inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.schema import CreateTable
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.exceptions import RequestEntityTooLarge
from wtforms import DateField, FileField, FloatField, PasswordField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, EqualTo, Length, NumberRange, Optional, Regexp

db = SQLAlchemy()
csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "info"

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
PASSWORD_RESET_SALT = "birdbuddy-password-reset"
MAX_PHOTO_SIZE = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 25_000_000
PHOTO_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
MAX_AUDIO_SIZE = 10 * 1024 * 1024
MAX_AUDIO_RECORDING_SECONDS = 30
MAX_NEARBY_PLACES = 50
NEARBY_PLACES_RADIUS_METERS = 5000
AUDIO_EXTENSIONS = {
    ".aif": "aiff",
    ".aiff": "aiff",
    ".flac": "flac",
    ".mp3": "mp3",
    ".oga": "ogg",
    ".ogg": "ogg",
    ".wav": "wav",
}
AUDIO_MIME_TYPES = {
    ".aiff": "audio/aiff",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
}
BIRD_MODEL_ID = "dennisjooo/Birds-Classifier-EfficientNetB2"
BIRD_MODEL_REVISION = "4748f6dd9363f45dd2b3ddeb3d5714f54932f7e9"
LOW_CONFIDENCE_THRESHOLD = 0.6
BIRDNET_GEO_MIN_SCORE = 0.1
MAX_SEASONAL_ESTIMATES = 10
_BIRDNET_AUDIO_EXECUTOR = ThreadPoolExecutor(max_workers=1)
_BIRDNET_GEO_EXECUTOR = ThreadPoolExecutor(max_workers=1)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, default="")
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    password_reset_nonce = db.Column(db.String(64), nullable=False, default=lambda: secrets.token_urlsafe(32))
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    sightings = db.relationship("Sighting", back_populates="user")
    bird_favorites = db.relationship("BirdFavorite", back_populates="user")
    notifications = db.relationship("AppNotification", back_populates="user")


class Sighting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    user = db.relationship("User", back_populates="sightings")
    species = db.Column(db.String(100))
    notes = db.Column(db.String(500), nullable=False, default="")
    photo_filename = db.Column(db.String(40))
    audio_filename = db.Column(db.String(40))
    identification_label = db.Column(db.String(100))
    audio_detections = db.Column(Text)
    latitude = db.Column(Float)
    longitude = db.Column(Float)
    confidence_score = db.Column(Float)
    scientific_name = db.Column(db.String(200))
    wikipedia_description = db.Column(Text)
    wikipedia_url = db.Column(db.String(1000))
    wikidata_url = db.Column(db.String(1000))
    observed_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )


class BirdProfile(db.Model):
    species_key = db.Column(db.String(100), primary_key=True)
    common_name = db.Column(db.String(100), nullable=False)
    scientific_name = db.Column(db.String(200))
    description = db.Column(Text)
    habitat = db.Column(Text)
    food = db.Column(Text)
    characteristics = db.Column(Text)
    interesting_facts = db.Column(Text)
    wikipedia_url = db.Column(db.String(1000))
    wikidata_url = db.Column(db.String(1000))
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class BirdFavorite(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    species_key = db.Column(db.String(100), primary_key=True)
    user = db.relationship("User", back_populates="bird_favorites")
    common_name = db.Column(db.String(100), nullable=False)
    added_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class AppNotification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    user = db.relationship("User", back_populates="notifications")
    kind = db.Column(db.String(24), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    body = db.Column(Text, nullable=False)
    dedupe_key = db.Column(db.String(100), nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )
    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "dedupe_key",
            name="uq_app_notification_user_dedupe",
        ),
    )


class LoginForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[
            DataRequired(message="Enter your email address."),
            Length(max=254, message="Enter a valid email address."),
            Regexp(EMAIL_PATTERN, message="Enter a valid email address."),
        ],
    )
    password = PasswordField(
        "Password",
        validators=[
            DataRequired(message="Enter your password."),
            Length(max=256, message="The password is too long."),
        ],
    )
    submit = SubmitField("Sign in")


class SignupForm(FlaskForm):
    name = StringField(
        "Your name",
        validators=[
            DataRequired(message="Enter your name."),
            Length(max=100, message="Your name must be 100 characters or fewer."),
        ],
    )
    email = StringField(
        "Email address",
        validators=[
            DataRequired(message="Enter your email address."),
            Length(max=254, message="Enter a valid email address."),
            Regexp(EMAIL_PATTERN, message="Enter a valid email address."),
        ],
    )
    password = PasswordField(
        "Password",
        validators=[
            DataRequired(message="Create a password."),
            Length(min=12, max=256, message="Use a password between 12 and 256 characters."),
        ],
    )
    submit = SubmitField("Create account")


class ProfileForm(FlaskForm):
    name = StringField(
        "Your name",
        validators=[
            DataRequired(message="Enter your name."),
            Length(max=100, message="Your name must be 100 characters or fewer."),
        ],
    )
    email = StringField(
        "Email address",
        validators=[
            DataRequired(message="Enter your email address."),
            Length(max=254, message="Enter a valid email address."),
            Regexp(EMAIL_PATTERN, message="Enter a valid email address."),
        ],
    )
    submit = SubmitField("Save profile")


class ForgotPasswordForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[
            DataRequired(message="Enter your email address."),
            Length(max=254, message="Enter a valid email address."),
            Regexp(EMAIL_PATTERN, message="Enter a valid email address."),
        ],
    )
    submit = SubmitField("Send reset link")


class ResetPasswordForm(FlaskForm):
    password = PasswordField(
        "New password",
        validators=[
            DataRequired(message="Create a new password."),
            Length(min=12, max=256, message="Use a password between 12 and 256 characters."),
        ],
    )
    confirm_password = PasswordField(
        "Confirm new password",
        validators=[
            DataRequired(message="Confirm your new password."),
            EqualTo("password", message="The passwords do not match."),
        ],
    )
    submit = SubmitField("Update password")


class SightingForm(FlaskForm):
    species = StringField(
        "Bird name (optional)",
        validators=[Optional(), Length(max=100, message="Species must be 100 characters or fewer.")],
    )
    observed_on = DateField(
        "Date observed",
        format="%Y-%m-%d",
        validators=[DataRequired(message="Choose the date you saw this bird.")],
    )
    latitude = FloatField(
        "Latitude",
        validators=[
            Optional(),
            NumberRange(min=-90, max=90, message="Latitude must be between -90 and 90."),
        ],
    )
    longitude = FloatField(
        "Longitude",
        validators=[
            Optional(),
            NumberRange(min=-180, max=180, message="Longitude must be between -180 and 180."),
        ],
    )
    notes = TextAreaField(
        "Notes (optional)",
        validators=[Optional(), Length(max=500, message="Notes must be 500 characters or fewer.")],
    )
    gallery_photo = FileField("Choose from gallery")
    camera_photo = FileField("Take a photo")
    gallery_audio = FileField("Choose an audio file")
    recorded_audio = FileField("Recorded bird sound")
    submit = SubmitField("Save sighting")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if (self.latitude.data is None) != (self.longitude.data is None):
            message = "Enter both latitude and longitude, or leave both blank."
            self.latitude.errors.append(message)
            self.longitude.errors.append(message)
            valid = False
        for field in (self.latitude, self.longitude):
            if field.data is not None and not math.isfinite(field.data):
                field.errors.append("Enter a finite coordinate value.")
                valid = False
        return valid


class MigrationForm(FlaskForm):
    latitude = FloatField(
        "Latitude",
        validators=[
            Optional(),
            NumberRange(min=-90, max=90, message="Latitude must be between -90 and 90."),
        ],
    )
    longitude = FloatField(
        "Longitude",
        validators=[
            Optional(),
            NumberRange(min=-180, max=180, message="Longitude must be between -180 and 180."),
        ],
    )
    submit = SubmitField("Show seasonal estimates")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if (self.latitude.data is None) != (self.longitude.data is None):
            message = "Enter both latitude and longitude, or leave both blank."
            self.latitude.errors.append(message)
            self.longitude.errors.append(message)
            valid = False
        for field in (self.latitude, self.longitude):
            if field.data is not None and not math.isfinite(field.data):
                field.errors.append("Enter a finite coordinate value.")
                valid = False
        return valid


class NearbyPlacesForm(MigrationForm):
    submit = SubmitField("Find nearby places")


class InvalidPhotoError(ValueError):
    pass


class InvalidAudioError(ValueError):
    pass


class BirdAudioIdentificationError(RuntimeError):
    pass


class BirdGeoEstimationError(RuntimeError):
    pass


class NearbyPlacesError(RuntimeError):
    pass


class BirdIdentificationError(RuntimeError):
    pass


def _process_sighting_photo(upload):
    raw_image = upload.stream.read(MAX_PHOTO_SIZE + 1)
    if len(raw_image) > MAX_PHOTO_SIZE:
        raise InvalidPhotoError("Photo must be 5 MB or smaller.")
    if not raw_image:
        raise InvalidPhotoError("Choose a photo to upload.")

    try:
        with Image.open(BytesIO(raw_image)) as image:
            image_format = image.format
            if image_format not in PHOTO_FORMATS:
                raise InvalidPhotoError("Choose a JPEG, PNG, or WebP photo.")
            if image.width < 1 or image.height < 1 or image.width * image.height > MAX_PHOTO_PIXELS:
                raise InvalidPhotoError("Photo dimensions must be 25 megapixels or smaller.")
            image.verify()

        with Image.open(BytesIO(raw_image)) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            processed = BytesIO()
            if image_format == "JPEG":
                image.convert("RGB").save(processed, format="JPEG", quality=90, optimize=True)
            elif image_format == "PNG":
                image.save(processed, format="PNG", optimize=True)
            else:
                image.save(processed, format="WEBP", quality=90, method=6)
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError) as error:
        raise InvalidPhotoError("That file is not a valid JPEG, PNG, or WebP image.") from error

    processed_image = processed.getvalue()
    if len(processed_image) > MAX_PHOTO_SIZE:
        raise InvalidPhotoError("Photo must be 5 MB or smaller.")
    return processed_image, PHOTO_FORMATS[image_format]


def _process_sighting_audio(upload):
    raw_audio = upload.stream.read(MAX_AUDIO_SIZE + 1)
    if len(raw_audio) > MAX_AUDIO_SIZE:
        raise InvalidAudioError("Audio must be 10 MB or smaller.")
    if not raw_audio:
        raise InvalidAudioError("Choose an audio recording to upload.")

    extension = os.path.splitext(upload.filename or "")[1].lower()
    storage_extension = AUDIO_EXTENSIONS.get(extension)
    if storage_extension is None:
        raise InvalidAudioError(
            "Choose a WAV, MP3, OGG, FLAC, or AIFF audio file."
        )

    valid_signature = (
        (extension == ".wav" and raw_audio.startswith(b"RIFF") and raw_audio[8:12] == b"WAVE")
        or (extension in {".ogg", ".oga"} and raw_audio.startswith(b"OggS"))
        or (
            extension in {".aif", ".aiff"}
            and len(raw_audio) > 12
            and raw_audio[:4] == b"FORM"
            and raw_audio[8:12] in {b"AIFF", b"AIFC"}
        )
        or (extension == ".flac" and raw_audio.startswith(b"fLaC"))
        or (
            extension == ".mp3"
            and (
                raw_audio.startswith(b"ID3")
                or (
                    len(raw_audio) > 1
                    and raw_audio[0] == 0xFF
                    and raw_audio[1] & 0xE0 == 0xE0
                )
            )
        )
    )
    if not valid_signature:
        raise InvalidAudioError("That file is not a valid supported audio recording.")
    return raw_audio, storage_extension


@lru_cache(maxsize=1)
def _load_bird_audio_model():
    try:
        import birdnet

        return birdnet.load("acoustic", "3.0", "onnx")
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        raise BirdAudioIdentificationError(
            "BirdNET could not load its audio model. Please try again later."
        ) from error


def _run_birdnet_audio_prediction(audio_path):
    try:
        model = _load_bird_audio_model()
        prediction = model.predict(
            audio_path,
            n_producers=1,
            n_workers=1,
            top_k=None,
        )
        if len(prediction.unprocessable_inputs) > 0:
            raise BirdAudioIdentificationError(
                "BirdNET could not read this recording. Try a WAV, MP3, OGG, or FLAC file."
            )
        records = prediction.to_dataframe().to_dict(orient="records")
    except BirdAudioIdentificationError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise BirdAudioIdentificationError(
            "BirdNET could not analyze this recording. Please try another audio file."
        ) from error

    best_by_species = {}
    for record in records:
        if not isinstance(record, dict):
            raise BirdAudioIdentificationError("BirdNET returned invalid detection data.")
        label = record.get("species_name")
        if not isinstance(label, str):
            raise BirdAudioIdentificationError("BirdNET returned an invalid species label.")
        scientific_name, separator, common_name = label.partition("_")
        if not separator or not scientific_name.strip() or not common_name.strip():
            raise BirdAudioIdentificationError("BirdNET returned an invalid species label.")
        try:
            score = float(record["confidence"])
            start_time = float(record["start_time"])
            end_time = float(record["end_time"])
        except (KeyError, TypeError, ValueError) as error:
            raise BirdAudioIdentificationError("BirdNET returned incomplete detection data.") from error
        if (
            not math.isfinite(score)
            or not math.isfinite(start_time)
            or not math.isfinite(end_time)
            or not 0 <= score <= 1
            or start_time < 0
            or end_time < start_time
        ):
            raise BirdAudioIdentificationError("BirdNET returned invalid detection data.")

        detection = {
            "scientific_name": scientific_name.strip(),
            "common_name": common_name.strip(),
            "score": score,
            "start_time": start_time,
            "end_time": end_time,
        }
        species_key = _bird_species_key(scientific_name)
        existing = best_by_species.get(species_key)
        if existing is None or score > existing["score"]:
            best_by_species[species_key] = detection
    return sorted(
        best_by_species.values(),
        key=lambda detection: detection["score"],
        reverse=True,
    )


def _identify_bird_audio(audio_path):
    try:
        return _BIRDNET_AUDIO_EXECUTOR.submit(
            _run_birdnet_audio_prediction,
            audio_path,
        ).result()
    except BirdAudioIdentificationError:
        raise
    except RuntimeError as error:
        raise BirdAudioIdentificationError(
            "BirdNET could not analyze this recording. Please try again later."
        ) from error


@lru_cache(maxsize=1)
def _load_bird_geo_model():
    try:
        import birdnet

        return birdnet.load("geo", "4.0", "onnx")
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        raise BirdGeoEstimationError(
            "BirdNET's seasonal model could not be loaded. Please try again later."
        ) from error


@lru_cache(maxsize=1)
def _load_birdnet_bird_taxonomy():
    try:
        from birdnet.utils.taxonomy_v4 import ensure_taxonomy_v4_available

        taxonomy_path = ensure_taxonomy_v4_available()
        with taxonomy_path.open("r", encoding="utf-8-sig", newline="") as taxonomy_file:
            reader = csv.DictReader(taxonomy_file)
            if not reader.fieldnames or not {"scientific_name", "taxon_group"}.issubset(
                reader.fieldnames
            ):
                raise BirdGeoEstimationError(
                    "BirdNET's species taxonomy is missing required fields."
                )
            bird_names = {
                row["scientific_name"].strip().casefold()
                for row in reader
                if row.get("taxon_group") == "Aves"
                and isinstance(row.get("scientific_name"), str)
                and row["scientific_name"].strip()
            }
    except BirdGeoEstimationError:
        raise
    except (ImportError, OSError, RuntimeError, UnicodeError, csv.Error, KeyError) as error:
        raise BirdGeoEstimationError(
            "BirdNET's bird taxonomy could not be loaded. Please try again later."
        ) from error
    if not bird_names:
        raise BirdGeoEstimationError(
            "BirdNET's bird taxonomy did not contain any bird species."
        )
    return frozenset(bird_names)


def _birdnet_week_for_date(observed_date):
    return (observed_date.month - 1) * 4 + min(4, ((observed_date.day - 1) // 7) + 1)


def _run_birdnet_geo_prediction(latitude, longitude, week):
    try:
        model = _load_bird_geo_model()
        prediction = model.predict(
            latitude,
            longitude,
            week=week,
            min_confidence=BIRDNET_GEO_MIN_SCORE,
        )
        records = prediction.to_dataframe(sort_by="confidences").to_dict(orient="records")
        bird_names = _load_birdnet_bird_taxonomy()
    except BirdGeoEstimationError:
        raise
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError, csv.Error) as error:
        raise BirdGeoEstimationError(
            "BirdNET could not calculate seasonal estimates for this location."
        ) from error

    if not isinstance(records, list):
        raise BirdGeoEstimationError("BirdNET returned invalid seasonal estimate data.")

    estimates_by_species = {}
    for record in records:
        if not isinstance(record, dict):
            raise BirdGeoEstimationError("BirdNET returned invalid seasonal estimate data.")
        label = record.get("species_name")
        if not isinstance(label, str):
            raise BirdGeoEstimationError("BirdNET returned an invalid species label.")
        scientific_name, separator, common_name = label.partition("_")
        if not separator or not scientific_name.strip() or not common_name.strip():
            raise BirdGeoEstimationError("BirdNET returned an invalid species label.")
        try:
            score = float(record["confidence"])
        except (KeyError, OverflowError, TypeError, ValueError) as error:
            raise BirdGeoEstimationError(
                "BirdNET returned incomplete seasonal estimate data."
            ) from error
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise BirdGeoEstimationError("BirdNET returned an invalid seasonal score.")

        scientific_name = scientific_name.strip()
        if scientific_name.casefold() not in bird_names:
            continue
        species_key = _bird_species_key(scientific_name)
        current = estimates_by_species.get(species_key)
        if current is None or score > current["score"]:
            estimates_by_species[species_key] = {
                "common_name": common_name.strip(),
                "scientific_name": scientific_name,
                "score": score,
            }

    return sorted(
        estimates_by_species.values(),
        key=lambda estimate: estimate["score"],
        reverse=True,
    )[:MAX_SEASONAL_ESTIMATES]


def _estimate_seasonal_birds(latitude, longitude, week):
    try:
        return _BIRDNET_GEO_EXECUTOR.submit(
            _run_birdnet_geo_prediction,
            latitude,
            longitude,
            week,
        ).result()
    except BirdGeoEstimationError:
        raise
    except RuntimeError as error:
        raise BirdGeoEstimationError(
            "BirdNET could not calculate seasonal estimates. Please try again later."
        ) from error


def _bird_species_key(species_name):
    return " ".join(species_name.split()).casefold()


def _create_notification(user_id, kind, title, body, dedupe_key):
    existing_id = db.session.scalar(
        select(AppNotification.id).where(
            AppNotification.user_id == user_id,
            AppNotification.dedupe_key == dedupe_key,
        )
    )
    if existing_id is not None:
        return False

    db.session.add(
        AppNotification(
            user_id=user_id,
            kind=kind,
            title=title,
            body=body,
            dedupe_key=dedupe_key,
        )
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing_id = db.session.scalar(
            select(AppNotification.id).where(
                AppNotification.user_id == user_id,
                AppNotification.dedupe_key == dedupe_key,
            )
        )
        if existing_id is None:
            raise
        return False
    return True


def _migration_notification_dedupe_key(week, latitude, longitude):
    latitude_bucket = round(latitude, 3)
    longitude_bucket = round(longitude, 3)
    if latitude_bucket == 0:
        latitude_bucket = 0.0
    if longitude_bucket == 0:
        longitude_bucket = 0.0
    location_week = (
        f"{week}:{latitude_bucket:.3f}:{longitude_bucket:.3f}"
    ).encode("ascii")
    digest = hmac.new(
        str(current_app.config["SECRET_KEY"]).encode("utf-8"),
        location_week,
        "sha256",
    ).hexdigest()
    return f"migration:{week}:{digest}"


def _audio_result_for_sighting(sighting, favorite_keys):
    if not sighting.audio_filename:
        return None
    if sighting.audio_detections is None:
        return {"status": "failed", "detections": []}
    try:
        detections = json.loads(sighting.audio_detections)
    except (TypeError, ValueError):
        current_app.logger.exception("Saved BirdNET detections could not be decoded.")
        return {"status": "invalid", "detections": []}
    if not isinstance(detections, list):
        current_app.logger.error("Saved BirdNET detections were not a list.")
        return {"status": "invalid", "detections": []}
    for detection in detections:
        if not isinstance(detection, dict) or not isinstance(detection.get("common_name"), str):
            current_app.logger.error("Saved BirdNET detection had an invalid shape.")
            return {"status": "invalid", "detections": []}
        detection["is_favorite"] = (
            _bird_species_key(detection["common_name"]) in favorite_keys
        )
    return {"status": "success", "detections": detections}


@lru_cache(maxsize=1)
def _load_bird_classifier():
    try:
        import httpx
        import numpy as np
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from huggingface_hub.errors import HfHubHTTPError
    except ImportError as error:
        raise BirdIdentificationError(
            "Bird identification dependencies are missing. Install the project requirements and restart the app."
        ) from error

    try:
        model_path = hf_hub_download(
            repo_id=BIRD_MODEL_ID,
            filename="onnx/model.onnx",
            revision=BIRD_MODEL_REVISION,
        )
        config_path = hf_hub_download(
            repo_id=BIRD_MODEL_ID,
            filename="config.json",
            revision=BIRD_MODEL_REVISION,
        )
        processor_path = hf_hub_download(
            repo_id=BIRD_MODEL_ID,
            filename="preprocessor_config.json",
            revision=BIRD_MODEL_REVISION,
        )
        with open(config_path, encoding="utf-8") as config_file:
            config = json.load(config_file)
        with open(processor_path, encoding="utf-8") as processor_file:
            processor = json.load(processor_file)

        labels_by_id = config["id2label"]
        labels = tuple(labels_by_id[str(index)] for index in range(len(labels_by_id)))
        if not labels or any(not isinstance(label, str) or not label.strip() for label in labels):
            raise ValueError("The model has no valid class labels.")

        size = processor["size"]
        height = int(size["height"])
        width = int(size["width"])
        resample = Image.Resampling(int(processor["resample"]))
        means = np.asarray(processor["image_mean"], dtype=np.float32).reshape((1, 1, 3))
        standard_deviations = np.asarray(processor["image_std"], dtype=np.float32).reshape((1, 1, 3))
        if (
            height < 1
            or width < 1
            or not np.isfinite(means).all()
            or not np.isfinite(standard_deviations).all()
            or (standard_deviations <= 0).any()
        ):
            raise ValueError("The model image processor configuration is invalid.")

        session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        inputs = session.get_inputs()
        if not inputs:
            raise ValueError("The model has no input tensor.")
        return session, labels, inputs[0].name, np, means, standard_deviations, width, height, resample
    except (HfHubHTTPError, httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        raise BirdIdentificationError(
            "The bird identification model could not be loaded. Check the server's internet connection and try again."
        ) from error


def _identify_bird(image_bytes):
    session, labels, input_name, np, means, standard_deviations, width, height, resample = (
        _load_bird_classifier()
    )
    try:
        with Image.open(BytesIO(image_bytes)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image = image.resize((width, height), resample=resample)

        pixels = np.asarray(image, dtype=np.float32) * np.float32(1 / 255)
        pixels = (pixels - means) / standard_deviations
        pixels = np.transpose(pixels, (2, 0, 1))[np.newaxis, ...].astype(np.float32)
        outputs = session.run(None, {input_name: pixels})
    except (OSError, RuntimeError, ValueError) as error:
        raise BirdIdentificationError(
            "The bird model could not analyze this photo. Try another clear bird photo."
        ) from error

    if not outputs:
        raise BirdIdentificationError("The bird model did not return a prediction. Try another photo.")
    scores = np.asarray(outputs[0])
    if (
        scores.ndim != 2
        or scores.shape[0] != 1
        or scores.shape[1] != len(labels)
        or not np.isfinite(scores).all()
    ):
        raise BirdIdentificationError("The bird model returned an invalid prediction. Try another photo.")

    logits = scores[0].astype(np.float64)
    class_index = int(np.argmax(logits))
    exponentials = np.exp(logits - np.max(logits))
    confidence = float(exponentials[class_index] / exponentials.sum())
    label = labels[class_index].strip()
    if not label:
        raise BirdIdentificationError("The bird model returned an invalid prediction. Try another photo.")
    return label.title(), confidence


class WikipediaDetailsError(RuntimeError):
    pass


def _parse_overpass_places(payload, center_latitude, center_longitude):
    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        raise NearbyPlacesError(
            "OpenStreetMap returned an invalid nearby places response. Please try again."
        )
    if payload.get("remark"):
        raise NearbyPlacesError(
            "OpenStreetMap's nearby places service reported an error. Please try again later."
        )

    places_by_id = {}
    for element in payload["elements"]:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict):
            continue
        if tags.get("leisure") == "park" or tags.get("landuse") == "park":
            category = "Park"
        elif tags.get("natural") == "wetland" or tags.get("landuse") == "wetland":
            category = "Wetland"
        else:
            continue

        element_type = element.get("type")
        element_id = element.get("id")
        if element_type not in {"node", "way", "relation"} or not isinstance(element_id, int):
            continue

        position = element.get("center") if element_type != "node" else element
        if not isinstance(position, dict):
            continue
        try:
            latitude = float(position["lat"])
            longitude = float(position["lon"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if (
            not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
        ):
            continue

        distance_latitude = math.radians(latitude - center_latitude)
        distance_longitude = math.radians(longitude - center_longitude)
        latitude_radians = math.radians(center_latitude)
        place_latitude_radians = math.radians(latitude)
        haversine = (
            math.sin(distance_latitude / 2) ** 2
            + math.cos(latitude_radians)
            * math.cos(place_latitude_radians)
            * math.sin(distance_longitude / 2) ** 2
        )
        distance_km = 6371 * 2 * math.asin(math.sqrt(min(1.0, haversine)))
        name = tags.get("name") or tags.get("name:en")
        if not isinstance(name, str) or not name.strip():
            name = f"Unnamed mapped {category.lower()}"
        places_by_id[f"{element_type}/{element_id}"] = {
            "category": category,
            "distance_km": distance_km,
            "latitude": latitude,
            "longitude": longitude,
            "name": name.strip(),
            "osm_url": f"https://www.openstreetmap.org/{element_type}/{element_id}",
        }

    return sorted(
        places_by_id.values(),
        key=lambda place: place["distance_km"],
    )[:MAX_NEARBY_PLACES]


def _fetch_nearby_places(latitude, longitude):
    query = f"""[out:json][timeout:15];
(
  nwr(around:{NEARBY_PLACES_RADIUS_METERS},{latitude:.6f},{longitude:.6f})["leisure"="park"];
  nwr(around:{NEARBY_PLACES_RADIUS_METERS},{latitude:.6f},{longitude:.6f})["landuse"="park"];
  nwr(around:{NEARBY_PLACES_RADIUS_METERS},{latitude:.6f},{longitude:.6f})["natural"="wetland"];
  nwr(around:{NEARBY_PLACES_RADIUS_METERS},{latitude:.6f},{longitude:.6f})["landuse"="wetland"];
);
out center {MAX_NEARBY_PLACES};
"""
    overpass_request = Request(
        "https://overpass-api.de/api/interpreter",
        data=urlencode({"data": query}).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "BirdBuddy/1.0",
        },
    )
    try:
        with urlopen(overpass_request, timeout=20) as response:
            response_body = response.read(2_000_001)
        if len(response_body) > 2_000_000:
            raise NearbyPlacesError(
                "OpenStreetMap returned too much nearby places data. Try another location."
            )
        payload = json.loads(response_body)
    except NearbyPlacesError:
        raise
    except HTTPError as error:
        raise NearbyPlacesError(
            "OpenStreetMap's nearby places service is temporarily unavailable. Please try again later."
        ) from error
    except (URLError, TimeoutError, OSError, UnicodeError, ValueError) as error:
        raise NearbyPlacesError(
            "OpenStreetMap's nearby places service could not be reached. Please try again later."
        ) from error

    return _parse_overpass_places(payload, latitude, longitude)


def _fetch_wikimedia_json(url):
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "BirdBuddy/1.0 (https://github.com/mohanapriya25bsccs-oss/BirdBuddy-mock1)",
        },
    )
    try:
        with urlopen(request, timeout=6) as response:
            payload = response.read(1_000_001)
        if len(payload) > 1_000_000:
            raise WikipediaDetailsError("The reference service returned too much data.")
        return json.loads(payload)
    except HTTPError as error:
        if error.code == 404:
            raise WikipediaDetailsError("Wikipedia has no matching article for this species.") from error
        raise WikipediaDetailsError("Wikipedia information could not be retrieved. Try again later.") from error
    except (URLError, TimeoutError, OSError, ValueError) as error:
        raise WikipediaDetailsError("Wikipedia information could not be retrieved. Try again later.") from error


def _fetch_wikipedia_details(species_name):
    page_title = quote(species_name.replace(" ", "_"), safe="")
    summary = _fetch_wikimedia_json(
        f"https://en.wikipedia.org/api/rest_v1/page/summary/{page_title}"
    )
    if not isinstance(summary, dict) or summary.get("type") != "standard":
        raise WikipediaDetailsError("Wikipedia did not return a matching species article.")

    titles = summary.get("titles")
    wikipedia_title = titles.get("canonical") if isinstance(titles, dict) else None
    if not isinstance(wikipedia_title, str) or not wikipedia_title.strip():
        wikipedia_title = summary.get("title")
    if not isinstance(wikipedia_title, str) or not wikipedia_title.strip():
        raise WikipediaDetailsError("Wikipedia did not return a matching species article.")

    extract = summary.get("extract")
    description = extract.strip() if isinstance(extract, str) and extract.strip() else None
    content_urls = summary.get("content_urls")
    desktop_urls = content_urls.get("desktop") if isinstance(content_urls, dict) else None
    wikipedia_url = desktop_urls.get("page") if isinstance(desktop_urls, dict) else None
    parsed_url = urlparse(wikipedia_url) if isinstance(wikipedia_url, str) else None
    if (
        parsed_url is None
        or parsed_url.scheme != "https"
        or parsed_url.netloc != "en.wikipedia.org"
    ):
        raise WikipediaDetailsError("Wikipedia did not return a valid source link.")

    item_id = summary.get("wikibase_item")
    scientific_name = None
    wikidata_url = None
    warnings = []
    if isinstance(item_id, str) and re.fullmatch(r"Q[1-9]\d*", item_id):
        wikidata_url = f"https://www.wikidata.org/wiki/{item_id}"
        query = (
            f"SELECT ?scientificName WHERE {{ wd:{item_id} wdt:P225 ?scientificName. }}"
            " LIMIT 1"
        )
        query_url = "https://query.wikidata.org/sparql?" + urlencode(
            {"query": query, "format": "json"}
        )
        try:
            result = _fetch_wikimedia_json(query_url)
        except WikipediaDetailsError:
            warnings.append("The scientific name could not be retrieved from Wikidata.")
        else:
            try:
                bindings = result["results"]["bindings"]
                scientific_name = bindings[0]["scientificName"]["value"] if bindings else None
            except (KeyError, IndexError, TypeError):
                scientific_name = None
            if not isinstance(scientific_name, str) or not scientific_name.strip():
                scientific_name = None
                warnings.append("Wikidata did not provide a scientific name for this species.")
    else:
        warnings.append("Wikipedia has no linked Wikidata entry for a scientific name.")

    if description is None:
        warnings.append("Wikipedia did not provide a description for this species.")

    return {
        "scientific_name": scientific_name,
        "description": description,
        "wikipedia_url": wikipedia_url,
        "wikipedia_title": wikipedia_title,
        "wikidata_url": wikidata_url,
        "warning": " ".join(warnings) or None,
    }


def _article_sections(extract):
    sections = {}
    current_section = None
    for line in extract.splitlines():
        heading = re.fullmatch(r"^(={2,6})\s*(.*?)\s*\1$", line.strip())
        if heading:
            current_section = heading.group(2).strip().casefold()
            sections.setdefault(current_section, [])
        elif current_section and line.strip():
            sections[current_section].append(line.strip())
    return sections


def _article_excerpt(sections, headings):
    for heading in headings:
        content = " ".join(sections.get(heading, ())).strip()
        if content:
            if len(content) > 2000:
                content = content[:2000].rsplit(" ", 1)[0].rstrip() + "..."
            return content
    return None


def _fetch_bird_library_details(species_name):
    reference = _fetch_wikipedia_details(species_name)
    response_url = "https://en.wikipedia.org/w/api.php?" + urlencode(
        {
            "action": "query",
            "titles": reference["wikipedia_title"],
            "prop": "extracts",
            "explaintext": "1",
            "exsectionformat": "wiki",
            "format": "json",
            "formatversion": "2",
        }
    )
    response = _fetch_wikimedia_json(response_url)
    try:
        page = response["query"]["pages"][0]
        title = page["title"]
        extract = page["extract"]
    except (IndexError, KeyError, TypeError) as error:
        raise WikipediaDetailsError("Wikipedia did not return an article for this bird.") from error
    if "missing" in page or not isinstance(title, str) or not isinstance(extract, str):
        raise WikipediaDetailsError("Wikipedia did not return an article for this bird.")

    sections = _article_sections(extract)
    return {
        "habitat": _article_excerpt(
            sections,
            ("distribution and habitat", "habitat and distribution", "habitat", "distribution"),
        ),
        "food": _article_excerpt(sections, ("diet", "diet and feeding", "feeding", "food")),
        "characteristics": _article_excerpt(
            sections,
            ("description", "physical characteristics", "characteristics", "appearance"),
        ),
        "interesting_facts": _article_excerpt(
            sections,
            ("behavior", "behaviour", "vocalization", "vocalisation", "breeding", "in culture", "ecology"),
        ),
        "scientific_name": reference["scientific_name"],
        "description": reference["description"],
        "wikipedia_url": reference["wikipedia_url"],
        "wikidata_url": reference["wikidata_url"],
    }


def _get_or_fetch_bird_profile(species_name):
    species_key = species_name.strip().lower()
    profile = db.session.get(BirdProfile, species_key)
    if profile is not None:
        return profile

    details = _fetch_bird_library_details(species_name)
    profile = BirdProfile(
        species_key=species_key,
        common_name=species_name.strip(),
        scientific_name=details["scientific_name"],
        description=details["description"],
        habitat=details["habitat"],
        food=details["food"],
        characteristics=details["characteristics"],
        interesting_facts=details["interesting_facts"],
        wikipedia_url=details["wikipedia_url"],
        wikidata_url=details["wikidata_url"],
    )
    db.session.add(profile)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        profile = db.session.get(BirdProfile, species_key)
        if profile is None:
            raise
    return profile


def _password_reset_serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=PASSWORD_RESET_SALT)


def _password_reset_user(token):
    try:
        payload = _password_reset_serializer().loads(
            token,
            max_age=current_app.config["PASSWORD_RESET_MAX_AGE"],
        )
    except BadSignature:
        return None

    if not isinstance(payload, dict):
        return None
    user_id = payload.get("user_id")
    nonce = payload.get("nonce")
    if type(user_id) is not int or not isinstance(nonce, str):
        return None

    user = db.session.get(User, user_id)
    if user is None or not hmac.compare_digest(user.password_reset_nonce, nonce):
        return None
    return user, nonce


def _validate_password_reset_mail_config(config):
    if not config["MAIL_SERVER"] or not config["MAIL_DEFAULT_SENDER"]:
        raise RuntimeError("Configure MAIL_SERVER and MAIL_DEFAULT_SENDER to send password reset emails.")
    if config["MAIL_USE_TLS"] and config["MAIL_USE_SSL"]:
        raise ValueError("Enable either MAIL_USE_TLS or MAIL_USE_SSL, not both.")
    if bool(config["MAIL_USERNAME"]) != bool(config["MAIL_PASSWORD"]):
        raise ValueError("Configure both MAIL_USERNAME and MAIL_PASSWORD, or leave both empty.")
    if not 1 <= config["MAIL_PORT"] <= 65535:
        raise ValueError("MAIL_PORT must be between 1 and 65535.")


def _send_password_reset_email(app, recipient, reset_url):
    config = app.config
    _validate_password_reset_mail_config(config)

    message = EmailMessage()
    message["Subject"] = "Reset your BirdBuddy password"
    message["From"] = config["MAIL_DEFAULT_SENDER"]
    message["To"] = recipient
    message.set_content(
        "We received a request to reset the password for your BirdBuddy account.\n\n"
        f"Use this link within {config['PASSWORD_RESET_MAX_AGE'] // 60} minutes:\n"
        f"{reset_url}\n\n"
        "If you did not request a reset, you can ignore this email."
    )

    if config["MAIL_USE_SSL"]:
        connection = smtplib.SMTP_SSL(
            config["MAIL_SERVER"],
            config["MAIL_PORT"],
            timeout=10,
            context=ssl.create_default_context(),
        )
    else:
        connection = smtplib.SMTP(config["MAIL_SERVER"], config["MAIL_PORT"], timeout=10)

    with connection as smtp:
        if config["MAIL_USE_TLS"]:
            smtp.starttls(context=ssl.create_default_context())
        if config["MAIL_USERNAME"]:
            smtp.login(config["MAIL_USERNAME"], config["MAIL_PASSWORD"])
        refused = smtp.send_message(message)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


def _enable_sqlite_foreign_keys(connection, _connection_record):
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _ensure_sqlite_foreign_key(model, column_name, referred_table, referred_column):
    engine = db.engine
    if engine.dialect.name != "sqlite":
        return

    table_name = model.__tablename__
    inspector = inspect(engine)
    foreign_keys = inspector.get_foreign_keys(table_name)
    matching_foreign_key = any(
        foreign_key["constrained_columns"] == [column_name]
        and foreign_key["referred_table"] == referred_table
        and foreign_key["referred_columns"] == [referred_column]
        for foreign_key in foreign_keys
    )
    preparer = engine.dialect.identifier_preparer
    quoted_table = preparer.quote(table_name)
    with engine.connect() as connection:
        violations = connection.exec_driver_sql(
            f"PRAGMA foreign_key_check({quoted_table})"
        ).all()
    if violations:
        raise click.ClickException(
            f"Cannot upgrade {table_name}: existing rows violate a foreign key. "
            "The database was left unchanged."
        )
    if matching_foreign_key:
        return
    if foreign_keys:
        raise click.ClickException(
            f"Cannot upgrade {table_name}: it has an unexpected foreign-key "
            "relationship. The database was left unchanged."
        )

    actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
    expected_columns = {column.name for column in model.__table__.columns}
    if actual_columns != expected_columns:
        raise click.ClickException(
            f"Cannot upgrade {table_name}: its columns differ from the supported "
            "schema. The database was left unchanged."
        )
    actual_primary_key = inspector.get_pk_constraint(table_name)["constrained_columns"]
    expected_primary_key = [
        column.name for column in model.__table__.primary_key.columns
    ]
    if actual_primary_key != expected_primary_key:
        raise click.ClickException(
            f"Cannot upgrade {table_name}: its primary key differs from the "
            "supported schema. The database was left unchanged."
        )

    temporary_name = f"{table_name}_relationship_upgrade"
    quoted_temporary = preparer.quote(temporary_name)
    with engine.begin() as connection:
        local_column = preparer.quote(column_name)
        remote_table = preparer.quote(referred_table)
        remote_column = preparer.quote(referred_column)
        orphan_count = connection.exec_driver_sql(
            f"SELECT count(*) FROM {quoted_table} AS source "
            f"LEFT JOIN {remote_table} AS target "
            f"ON source.{local_column} = target.{remote_column} "
            f"WHERE source.{local_column} IS NOT NULL "
            f"AND target.{remote_column} IS NULL"
        ).scalar_one()
        if orphan_count:
            raise click.ClickException(
                f"Cannot upgrade {table_name}: {orphan_count} existing row(s) "
                f"reference a missing {referred_table} record. Repair those "
                "references first; no rows were deleted."
            )

        schema_objects = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master "
            "WHERE tbl_name = ? AND type IN ('index', 'trigger') "
            "AND sql IS NOT NULL",
            (table_name,),
        ).scalars().all()
        row_count = connection.exec_driver_sql(
            f"SELECT count(*) FROM {quoted_table}"
        ).scalar_one()
        migration_metadata = MetaData()
        db.metadata.tables[referred_table].to_metadata(migration_metadata)
        migrated_table = model.__table__.to_metadata(
            migration_metadata,
            name=temporary_name,
        )
        create_statement = CreateTable(migrated_table).compile(
            dialect=connection.dialect
        )
        connection.exec_driver_sql(str(create_statement))
        column_names = [
            preparer.quote(column.name) for column in model.__table__.columns
        ]
        column_list = ", ".join(column_names)
        connection.exec_driver_sql(
            f"INSERT INTO {quoted_temporary} ({column_list}) "
            f"SELECT {column_list} FROM {quoted_table}"
        )
        connection.exec_driver_sql(f"DROP TABLE {quoted_table}")
        connection.exec_driver_sql(
            f"ALTER TABLE {quoted_temporary} RENAME TO {quoted_table}"
        )
        for statement in schema_objects:
            connection.exec_driver_sql(statement)
        for index in model.__table__.indexes:
            index.create(bind=connection, checkfirst=True)

        migrated_count = connection.exec_driver_sql(
            f"SELECT count(*) FROM {quoted_table}"
        ).scalar_one()
        violations = connection.exec_driver_sql(
            f"PRAGMA foreign_key_check({quoted_table})"
        ).all()
        if migrated_count != row_count or violations:
            raise click.ClickException(
                f"Cannot verify the {table_name} upgrade. The database "
                "transaction was rolled back."
            )


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///users.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("APP_ENV") == "production",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        SESSION_REFRESH_EACH_REQUEST=True,
        WTF_CSRF_ENABLED=True,
        WTF_CSRF_TIME_LIMIT=3600,
        MAX_CONTENT_LENGTH=MAX_PHOTO_SIZE + MAX_AUDIO_SIZE + 256 * 1024,
        APP_ENV=os.environ.get("APP_ENV", "development"),
        MAIL_SERVER=os.environ.get("MAIL_SERVER", ""),
        MAIL_PORT=int(os.environ.get("MAIL_PORT", "587")),
        MAIL_USERNAME=os.environ.get("MAIL_USERNAME", ""),
        MAIL_PASSWORD=os.environ.get("MAIL_PASSWORD", ""),
        MAIL_DEFAULT_SENDER=os.environ.get("MAIL_DEFAULT_SENDER", ""),
        MAIL_USE_TLS=os.environ.get("MAIL_USE_TLS", "true").lower() in {"1", "true", "yes"},
        MAIL_USE_SSL=os.environ.get("MAIL_USE_SSL", "false").lower() in {"1", "true", "yes"},
        PUBLIC_BASE_URL=os.environ.get("PUBLIC_BASE_URL", ""),
        PASSWORD_RESET_MAX_AGE=3600,
    )
    if test_config:
        app.config.update(test_config)
    if "SESSION_COOKIE_SECURE" not in (test_config or {}):
        app.config["SESSION_COOKIE_SECURE"] = app.config["APP_ENV"] == "production"
    secret_key = app.config.get("SECRET_KEY")
    if not secret_key:
        raise RuntimeError("Set the SECRET_KEY environment variable before starting the app.")
    if app.config["APP_ENV"] == "production" and (
        not isinstance(secret_key, (str, bytes)) or len(secret_key) < 32
    ):
        raise RuntimeError(
            "Set a random SECRET_KEY of at least 32 characters in production."
        )
    if app.config["APP_ENV"] == "production":
        if not app.config["MAIL_SERVER"] or not app.config["MAIL_DEFAULT_SENDER"]:
            raise RuntimeError("Configure MAIL_SERVER and MAIL_DEFAULT_SENDER in production.")
        if not (app.config["MAIL_USE_TLS"] or app.config["MAIL_USE_SSL"]):
            raise RuntimeError("Enable TLS or SSL for production email.")
        if app.config["MAIL_USE_TLS"] and app.config["MAIL_USE_SSL"]:
            raise RuntimeError("Enable either MAIL_USE_TLS or MAIL_USE_SSL, not both.")
        if bool(app.config["MAIL_USERNAME"]) != bool(app.config["MAIL_PASSWORD"]):
            raise RuntimeError("Configure both MAIL_USERNAME and MAIL_PASSWORD, or leave both empty.")
        if not 1 <= app.config["MAIL_PORT"] <= 65535:
            raise RuntimeError("MAIL_PORT must be between 1 and 65535.")
        if not app.config["PUBLIC_BASE_URL"].startswith("https://"):
            raise RuntimeError("Set PUBLIC_BASE_URL to the application's HTTPS origin in production.")

    os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)
    with app.app_context():
        if db.engine.dialect.name == "sqlite":
            event.listen(db.engine, "connect", _enable_sqlite_foreign_keys)
    csrf.init_app(app)
    login_manager.init_app(app)

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), geolocation=(self), microphone=(self)",
        )
        if app.config["APP_ENV"] == "production":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.get("/service-worker.js")
    def service_worker():
        response = send_from_directory(
            app.static_folder,
            "service-worker.js",
            mimetype="application/javascript",
        )
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def index():
        return render_template("home.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        form = LoginForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            user = db.session.scalar(select(User).where(User.email == email))
            if user is not None and check_password_hash(user.password_hash, form.password.data):
                session.clear()
                login_user(user, remember=False, fresh=True)
                session.permanent = True
                return redirect(url_for("dashboard"))

            flash("We couldn't sign you in with those details. Check your email and password and try again.", "error")

        return render_template(
            "login.html",
            form=form,
            welcome_heading="A little closer to the wild.",
            welcome_copy="Sign in to pick up where you left off and enjoy the birds that make your day.",
        )

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        form = SignupForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            existing_user = db.session.scalar(select(User.id).where(User.email == email))
            if existing_user is not None:
                form.email.errors.append("An account with that email already exists.")
            else:
                user = User(
                    name=form.name.data.strip(),
                    email=email,
                    password_hash=generate_password_hash(form.password.data),
                )
                db.session.add(user)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    existing_user = db.session.scalar(select(User.id).where(User.email == email))
                    if existing_user is None:
                        raise
                    form.email.errors.append("An account with that email already exists.")
                else:
                    session.clear()
                    login_user(user, remember=False, fresh=True)
                    session.permanent = True
                    flash("Your account is ready. Welcome to BirdBuddy!", "success")
                    return redirect(url_for("dashboard"))

        return render_template(
            "signup.html",
            form=form,
            welcome_heading="Make room for wonder.",
            welcome_copy="Create your account and enjoy a little more of the wild, right outside your window.",
        )

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        form = ForgotPasswordForm()
        if form.validate_on_submit():
            try:
                _validate_password_reset_mail_config(app.config)
            except (RuntimeError, ValueError) as error:
                current_app.logger.error("Password reset email configuration is invalid: %s", error)
                return render_template("forgot_password.html", form=form, delivery_error=True), 503

            email = form.email.data.strip().lower()
            user = db.session.scalar(select(User).where(User.email == email))
            if user is not None:
                token = _password_reset_serializer().dumps(
                    {"user_id": user.id, "nonce": user.password_reset_nonce}
                )
                base_url = app.config["PUBLIC_BASE_URL"].rstrip("/")
                if not base_url:
                    base_url = request.host_url.rstrip("/")
                reset_url = f"{base_url}{url_for('reset_password', token=token)}"
                try:
                    _send_password_reset_email(app, user.email, reset_url)
                except (OSError, RuntimeError, ValueError, smtplib.SMTPException):
                    current_app.logger.exception("Password reset email delivery failed.")

            flash(
                "If an account matches that email, password reset instructions will be sent.",
                "info",
            )
            return redirect(url_for("forgot_password"))

        return render_template("forgot_password.html", form=form)

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token):
        def render_reset(form, invalid_link=False, status=200):
            response = make_response(
                render_template("reset_password.html", form=form, invalid_link=invalid_link),
                status,
            )
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        reset_details = _password_reset_user(token)
        if reset_details is None:
            return render_reset(ResetPasswordForm(), invalid_link=True, status=400)

        user, nonce = reset_details
        form = ResetPasswordForm()
        if form.validate_on_submit():
            result = db.session.execute(
                update(User)
                .where(User.id == user.id, User.password_reset_nonce == nonce)
                .values(
                    password_hash=generate_password_hash(form.password.data),
                    password_reset_nonce=secrets.token_urlsafe(32),
                )
            )
            if result.rowcount != 1:
                db.session.rollback()
                return render_reset(ResetPasswordForm(), invalid_link=True, status=400)

            db.session.commit()
            logout_user()
            session.clear()
            flash("Your password has been updated. Sign in with your new password.", "success")
            return redirect(url_for("login"))

        return render_reset(form)

    def render_dashboard(form):
        if request.method == "GET" and form.observed_on.data is None:
            form.observed_on.data = date.today()
        user_sightings = Sighting.user_id == current_user.id
        total_sightings = db.session.scalar(
            select(func.count(Sighting.id)).where(user_sightings)
        ) or 0
        identified_species = db.session.scalar(
            select(func.count(func.distinct(func.lower(Sighting.species)))).where(
                user_sightings,
                Sighting.species.is_not(None),
                Sighting.species != "",
            )
        ) or 0
        recent_sightings = db.session.scalars(
            select(Sighting)
            .where(user_sightings)
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
            .limit(6)
        ).all()
        latest_photo_sighting = db.session.scalar(
            select(Sighting)
            .where(user_sightings, Sighting.photo_filename.is_not(None))
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
            .limit(1)
        )
        favorite_keys = set(
            db.session.scalars(
                select(BirdFavorite.species_key).where(
                    BirdFavorite.user_id == current_user.id
                )
            ).all()
        )
        unread_notification_count = db.session.scalar(
            select(func.count(AppNotification.id)).where(
                AppNotification.user_id == current_user.id,
                AppNotification.is_read.is_(False),
            )
        ) or 0
        audio_results = {
            sighting.id: _audio_result_for_sighting(sighting, favorite_keys)
            for sighting in recent_sightings
            if sighting.audio_filename
        }
        return render_template(
            "dashboard.html",
            form=form,
            total_sightings=total_sightings,
            identified_species=identified_species,
            recent_sightings=recent_sightings,
            audio_results=audio_results,
            latest_photo_sighting=latest_photo_sighting,
            unread_notification_count=unread_notification_count,
            low_confidence_threshold=LOW_CONFIDENCE_THRESHOLD,
            max_audio_recording_seconds=MAX_AUDIO_RECORDING_SECONDS,
            max_audio_size=MAX_AUDIO_SIZE,
        )

    @app.get("/dashboard")
    @login_required
    def dashboard():
        return render_dashboard(SightingForm())

    @app.get("/notifications")
    @login_required
    def notifications():
        user_notifications = db.session.scalars(
            select(AppNotification)
            .where(AppNotification.user_id == current_user.id)
            .order_by(AppNotification.created_at.desc(), AppNotification.id.desc())
        ).all()
        return render_template("notifications.html", notifications=user_notifications)

    @app.post("/notifications/<int:notification_id>/read")
    @login_required
    def mark_notification_read(notification_id):
        notification = db.session.scalar(
            select(AppNotification).where(
                AppNotification.id == notification_id,
                AppNotification.user_id == current_user.id,
            )
        )
        if notification is None:
            abort(404)
        if not notification.is_read:
            notification.is_read = True
            db.session.commit()
        return redirect(url_for("notifications"))

    def render_profile(form, status=200):
        user_sightings = Sighting.user_id == current_user.id
        total_sightings = db.session.scalar(
            select(func.count(Sighting.id)).where(user_sightings)
        ) or 0
        unique_species = db.session.scalar(
            select(
                func.count(
                    func.distinct(func.lower(func.trim(Sighting.species)))
                )
            ).where(
                user_sightings,
                Sighting.species.is_not(None),
                func.trim(Sighting.species) != "",
            )
        ) or 0
        photo_identifications = db.session.scalar(
            select(func.count(Sighting.id)).where(
                user_sightings,
                Sighting.identification_label.is_not(None),
                Sighting.identification_label != "",
            )
        ) or 0
        audio_sightings = db.session.scalars(
            select(Sighting).where(
                user_sightings,
                Sighting.audio_filename.is_not(None),
            )
        ).all()
        audio_identifications = 0
        for sighting in audio_sightings:
            audio_result = _audio_result_for_sighting(sighting, set())
            if audio_result and audio_result["status"] == "success":
                audio_identifications += len(audio_result["detections"])

        return (
            render_template(
                "profile.html",
                form=form,
                total_sightings=total_sightings,
                unique_species=unique_species,
                photo_identifications=photo_identifications,
                audio_identifications=audio_identifications,
                total_identifications=photo_identifications + audio_identifications,
            ),
            status,
        )

    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        form = ProfileForm(obj=current_user)
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            existing_user_id = db.session.scalar(
                select(User.id).where(
                    func.lower(User.email) == email,
                    User.id != current_user.id,
                )
            )
            if existing_user_id is not None:
                form.email.errors.append("An account with that email already exists.")
            else:
                current_user.name = form.name.data.strip()
                current_user.email = email
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    existing_user_id = db.session.scalar(
                        select(User.id).where(
                            func.lower(User.email) == email,
                            User.id != current_user.id,
                        )
                    )
                    if existing_user_id is None:
                        raise
                    form.email.errors.append("An account with that email already exists.")
                else:
                    flash("Your profile has been updated.", "success")
                    return redirect(url_for("profile"))

        return render_profile(form)

    def render_migration(form, estimates=None, estimation_error=None, status=200):
        if request.method == "GET" and form.latitude.data is None and form.longitude.data is None:
            latest_location = db.session.execute(
                select(Sighting.latitude, Sighting.longitude)
                .where(
                    Sighting.user_id == current_user.id,
                    Sighting.latitude.is_not(None),
                    Sighting.longitude.is_not(None),
                )
                .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
                .limit(1)
            ).first()
            if latest_location is not None:
                form.latitude.data, form.longitude.data = latest_location
        today = date.today()
        return (
            render_template(
                "migration_estimates.html",
                form=form,
                estimates=estimates,
                estimation_error=estimation_error,
                birdnet_week=_birdnet_week_for_date(today),
                estimate_date=today,
            ),
            status,
        )

    @app.route("/migration-estimates", methods=["GET", "POST"])
    @login_required
    def migration_estimates():
        form = MigrationForm()
        if request.method == "GET":
            return render_migration(form)
        if not form.validate_on_submit():
            return render_migration(form, status=400)
        if form.latitude.data is None or form.longitude.data is None:
            message = "Enter coordinates or choose Use my location before requesting estimates."
            form.latitude.errors.append(message)
            form.longitude.errors.append(message)
            return render_migration(form, status=400)

        estimate_week = _birdnet_week_for_date(date.today())
        try:
            estimates = _estimate_seasonal_birds(
                form.latitude.data,
                form.longitude.data,
                estimate_week,
            )
        except BirdGeoEstimationError as error:
            current_app.logger.exception("BirdNET Geo seasonal estimates failed.")
            return render_migration(form, estimation_error=str(error), status=503)

        if estimates:
            species_names = [estimate["common_name"] for estimate in estimates[:3]]
            species_summary = ", ".join(species_names)
            if len(estimates) > len(species_names):
                species_summary += f", and {len(estimates) - len(species_names)} more"
            body = (
                f"BirdNET returned seasonal estimates for {species_summary}. "
                "These are estimates, not confirmed migration."
            )
            _create_notification(
                current_user.id,
                "migration",
                "Seasonal bird estimates",
                body,
                _migration_notification_dedupe_key(
                    estimate_week,
                    form.latitude.data,
                    form.longitude.data,
                ),
            )

        return render_migration(form, estimates=estimates)

    def render_nearby_places(form, places=None, map_center=None, lookup_error=None, status=200):
        if request.method == "GET" and form.latitude.data is None and form.longitude.data is None:
            latest_location = db.session.execute(
                select(Sighting.latitude, Sighting.longitude)
                .where(
                    Sighting.user_id == current_user.id,
                    Sighting.latitude.is_not(None),
                    Sighting.longitude.is_not(None),
                )
                .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
                .limit(1)
            ).first()
            if latest_location is not None:
                form.latitude.data, form.longitude.data = latest_location
        return (
            render_template(
                "nearby_places.html",
                form=form,
                places=places,
                map_center=map_center,
                lookup_error=lookup_error,
            ),
            status,
        )

    @app.route("/nearby-places", methods=["GET", "POST"])
    @login_required
    def nearby_places():
        form = NearbyPlacesForm()
        if request.method == "GET":
            return render_nearby_places(form)
        if not form.validate_on_submit():
            return render_nearby_places(form, status=400)
        if form.latitude.data is None or form.longitude.data is None:
            message = "Enter coordinates or use my location before searching for places."
            form.latitude.errors.append(message)
            form.longitude.errors.append(message)
            return render_nearby_places(form, status=400)

        try:
            places = _fetch_nearby_places(form.latitude.data, form.longitude.data)
        except NearbyPlacesError as error:
            current_app.logger.exception("OpenStreetMap nearby places lookup failed.")
            return render_nearby_places(form, lookup_error=str(error), status=502)

        return render_nearby_places(
            form,
            places=places,
            map_center={
                "latitude": form.latitude.data,
                "longitude": form.longitude.data,
            },
        )

    @app.get("/identification-history")
    @login_required
    def identification_history():
        results = db.session.scalars(
            select(Sighting)
            .where(
                Sighting.user_id == current_user.id,
                or_(
                    Sighting.photo_filename.is_not(None),
                    Sighting.audio_filename.is_not(None),
                ),
            )
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
        ).all()
        favorite_keys = set(
            db.session.scalars(
                select(BirdFavorite.species_key).where(
                    BirdFavorite.user_id == current_user.id
                )
            ).all()
        )
        return render_template(
            "identification_history.html",
            results=results,
            audio_results={
                result.id: _audio_result_for_sighting(result, favorite_keys)
                for result in results
                if result.audio_filename
            },
            low_confidence_threshold=LOW_CONFIDENCE_THRESHOLD,
        )

    @app.post("/identification-history/<int:sighting_id>/delete")
    @login_required
    def delete_identification_history(sighting_id):
        sighting = db.session.scalar(
            select(Sighting).where(
                Sighting.id == sighting_id,
                Sighting.user_id == current_user.id,
                or_(
                    Sighting.photo_filename.is_not(None),
                    Sighting.audio_filename.is_not(None),
                ),
            )
        )
        if sighting is None:
            abort(404)

        photo_filename = sighting.photo_filename
        audio_filename = sighting.audio_filename
        db.session.delete(sighting)
        db.session.commit()

        upload_directory = os.path.join(app.instance_path, "uploads")
        storage_removal_failed = False
        for filename in (photo_filename, audio_filename):
            if not filename:
                continue
            media_path = os.path.join(upload_directory, os.path.basename(filename))
            try:
                os.remove(media_path)
            except FileNotFoundError:
                pass
            except OSError:
                current_app.logger.exception("Failed to remove deleted identification media.")
                storage_removal_failed = True
        if storage_removal_failed:
            flash(
                "The saved result was deleted, but attached media could not be removed from storage.",
                "warning",
            )
        else:
            flash("The saved identification result was deleted.", "success")
        return redirect(url_for("identification_history"))

    @app.get("/birds")
    @login_required
    def bird_library():
        species_key = func.lower(func.trim(Sighting.species))
        search_query = request.args.get("q", "").strip()[:100]
        search_term = search_query.casefold()
        library_query = (
            select(
                species_key.label("species_key"),
                func.min(func.trim(Sighting.species)).label("common_name"),
                func.count(Sighting.id).label("sighting_count"),
                func.min(Sighting.observed_at).label("first_seen_at"),
                func.max(Sighting.scientific_name).label("sighting_scientific_name"),
                func.max(BirdProfile.scientific_name).label("profile_scientific_name"),
                func.max(BirdProfile.habitat).label("habitat"),
            )
            .select_from(Sighting)
            .outerjoin(BirdProfile, BirdProfile.species_key == species_key)
            .where(
                Sighting.user_id == current_user.id,
                Sighting.species.is_not(None),
                func.trim(Sighting.species) != "",
            )
            .group_by(species_key)
            .order_by(func.min(func.trim(Sighting.species)))
        )
        rows = db.session.execute(library_query).all()
        has_birds = bool(rows)
        if search_term:
            lookup_failed = False
            for row in rows:
                if db.session.get(BirdProfile, row.species_key) is None:
                    try:
                        _get_or_fetch_bird_profile(row.common_name)
                    except WikipediaDetailsError as error:
                        current_app.logger.warning(
                            "Bird library search lookup failed for %s: %s",
                            row.common_name,
                            error,
                        )
                        lookup_failed = True
            if lookup_failed:
                flash(
                    "Some bird details could not be loaded, so search results may be incomplete.",
                    "warning",
                )
            rows = db.session.execute(library_query).all()
        favorite_keys = set(
            db.session.scalars(
                select(BirdFavorite.species_key).where(
                    BirdFavorite.user_id == current_user.id
                )
            ).all()
        )
        birds = []
        for row in rows:
            searchable_values = (
                row.common_name,
                row.sighting_scientific_name,
                row.profile_scientific_name,
                row.habitat,
            )
            if search_term and not any(
                search_term in value.casefold()
                for value in searchable_values
                if isinstance(value, str)
            ):
                continue
            birds.append(
                {
                    "species_key": row.species_key,
                    "common_name": row.common_name,
                    "sighting_count": row.sighting_count,
                    "first_seen_at": row.first_seen_at,
                    "is_favorite": _bird_species_key(row.common_name) in favorite_keys,
                }
            )
        return render_template(
            "birds.html",
            birds=birds,
            has_birds=has_birds,
            search_query=search_query,
        )

    @app.get("/favorites")
    @login_required
    def favorite_birds():
        favorites = db.session.scalars(
            select(BirdFavorite)
            .where(BirdFavorite.user_id == current_user.id)
            .order_by(func.lower(BirdFavorite.common_name), BirdFavorite.species_key)
        ).all()
        return render_template("favorites.html", favorites=favorites)

    @app.post("/birds/<path:species_name>/favorite")
    @login_required
    def toggle_bird_favorite(species_name):
        species_key = _bird_species_key(species_name.strip())
        if not species_key or len(species_name.strip()) > 100:
            abort(404)
        action = request.form.get("action")
        if action not in {"add", "remove"}:
            abort(400)
        favorite = db.session.get(BirdFavorite, (current_user.id, species_key))
        common_name = favorite.common_name if favorite is not None else db.session.scalar(
            select(func.min(func.trim(Sighting.species))).where(
                Sighting.user_id == current_user.id,
                func.lower(func.trim(Sighting.species)) == species_key,
            )
        )
        if common_name is None:
            abort(404)

        if action == "add" and favorite is None:
            db.session.add(
                BirdFavorite(
                    user_id=current_user.id,
                    species_key=species_key,
                    common_name=common_name,
                )
            )
            db.session.commit()
            flash(f"{common_name} was added to your private favorites.", "success")
        elif action == "remove" and favorite is not None:
            db.session.delete(favorite)
            db.session.commit()
            flash(f"{common_name} was removed from your private favorites.", "success")

        return_to = request.form.get("return_to")
        if return_to == "detail":
            return redirect(url_for("bird_detail", species_name=common_name))
        if return_to == "dashboard":
            return redirect(url_for("dashboard"))
        if return_to == "history":
            return redirect(url_for("identification_history"))
        if return_to == "favorites":
            return redirect(url_for("favorite_birds"))
        return redirect(url_for("bird_library"))

    @app.get("/birds/<path:species_name>")
    @login_required
    def bird_detail(species_name):
        species_key = species_name.strip().lower()
        if not species_key:
            abort(404)

        user_species = func.lower(func.trim(Sighting.species)) == species_key
        bird_sighting = db.session.scalar(
            select(Sighting)
            .where(
                Sighting.user_id == current_user.id,
                user_species,
            )
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
            .limit(1)
        )
        if bird_sighting is None:
            abort(404)

        photo_sighting = db.session.scalar(
            select(Sighting)
            .where(
                Sighting.user_id == current_user.id,
                user_species,
                Sighting.photo_filename.is_not(None),
            )
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
            .limit(1)
        )
        scientific_name = db.session.scalar(
            select(Sighting.scientific_name)
            .where(
                Sighting.user_id == current_user.id,
                user_species,
                Sighting.scientific_name.is_not(None),
            )
            .order_by(Sighting.observed_at.desc(), Sighting.id.desc())
            .limit(1)
        )
        profile = db.session.get(BirdProfile, species_key)
        if profile is None:
            try:
                profile = _get_or_fetch_bird_profile(bird_sighting.species)
            except WikipediaDetailsError as error:
                current_app.logger.warning("Bird library lookup failed: %s", error)
                flash(str(error), "error")
        if profile and profile.scientific_name:
            scientific_name = profile.scientific_name

        return render_template(
            "bird_detail.html",
            common_name=bird_sighting.species.strip(),
            scientific_name=scientific_name,
            profile=profile,
            photo_sighting=photo_sighting,
            is_favorite=db.session.get(
                BirdFavorite,
                (current_user.id, _bird_species_key(bird_sighting.species)),
            )
            is not None,
        )

    @app.post("/sightings")
    @login_required
    def add_sighting():
        form = SightingForm()
        if form.validate_on_submit():
            photo_uploads = [
                upload
                for upload in (form.gallery_photo.data, form.camera_photo.data)
                if upload is not None and upload.filename
            ]
            audio_uploads = [
                upload
                for upload in (form.gallery_audio.data, form.recorded_audio.data)
                if upload is not None and upload.filename
            ]
            if len(photo_uploads) > 1:
                form.gallery_photo.errors.append("Choose one photo from either the gallery or camera.")
                return render_dashboard(form), 400
            if len(audio_uploads) > 1:
                form.gallery_audio.errors.append("Choose one audio file or one recording.")
                return render_dashboard(form), 400

            photo_filename = None
            audio_filename = None
            saved_paths = []
            photo_bytes = None
            audio_bytes = None
            photo_extension = None
            audio_extension = None
            identified_species = None
            confidence_score = None
            audio_detections = None
            identification_error = None
            audio_identification_error = None
            wikipedia_details = None
            wikipedia_error = None
            if photo_uploads:
                gallery_upload = form.gallery_photo.data
                photo_field = (
                    form.gallery_photo
                    if gallery_upload is not None and gallery_upload.filename
                    else form.camera_photo
                )
                try:
                    photo_bytes, photo_extension = _process_sighting_photo(photo_uploads[0])
                except InvalidPhotoError as error:
                    photo_field.errors.append(str(error))
                    return render_dashboard(form), 400

            if audio_uploads:
                audio_field = (
                    form.gallery_audio
                    if form.gallery_audio.data and form.gallery_audio.data.filename
                    else form.recorded_audio
                )
                try:
                    audio_bytes, audio_extension = _process_sighting_audio(audio_uploads[0])
                except InvalidAudioError as error:
                    audio_field.errors.append(str(error))
                    return render_dashboard(form), 400

            if photo_bytes is not None:
                try:
                    identified_species, confidence_score = _identify_bird(photo_bytes)
                except BirdIdentificationError as error:
                    identification_error = error
                else:
                    try:
                        wikipedia_details = _fetch_wikipedia_details(identified_species)
                    except WikipediaDetailsError as error:
                        wikipedia_error = error

            upload_directory = os.path.join(app.instance_path, "uploads")
            try:
                if photo_bytes is not None or audio_bytes is not None:
                    os.makedirs(upload_directory, exist_ok=True)
                if photo_bytes is not None:
                    photo_filename = f"{uuid.uuid4().hex}.{photo_extension}"
                    photo_path = os.path.join(upload_directory, photo_filename)
                    saved_paths.append(photo_path)
                    with open(photo_path, "xb") as photo_file:
                        photo_file.write(photo_bytes)
                if audio_bytes is not None:
                    audio_filename = f"{uuid.uuid4().hex}.{audio_extension}"
                    audio_path = os.path.join(upload_directory, audio_filename)
                    saved_paths.append(audio_path)
                    with open(audio_path, "xb") as audio_file:
                        audio_file.write(audio_bytes)
            except OSError:
                for media_path in saved_paths:
                    try:
                        os.remove(media_path)
                    except FileNotFoundError:
                        pass
                    except OSError:
                        current_app.logger.exception("Failed to remove an unlinked sighting file.")
                current_app.logger.exception("Failed to store a sighting media file.")
                flash("The photo or audio recording could not be saved. Please try again.", "error")
                return render_dashboard(form), 500

            if audio_filename:
                try:
                    audio_detections = _identify_bird_audio(audio_path)
                except BirdAudioIdentificationError as error:
                    audio_identification_error = error

            entered_species = (form.species.data or "").strip()
            species = (
                entered_species
                or identified_species
                or (
                    audio_detections[0]["common_name"]
                    if audio_detections
                    else None
                )
            )
            notes = (form.notes.data or "").strip()
            sighting = Sighting(
                user_id=current_user.id,
                species=species,
                notes=notes,
                latitude=form.latitude.data,
                longitude=form.longitude.data,
                observed_at=datetime.combine(
                    form.observed_on.data,
                    time.min,
                    tzinfo=timezone.utc,
                ),
                photo_filename=photo_filename,
                audio_filename=audio_filename,
                identification_label=identified_species,
                audio_detections=(
                    json.dumps(audio_detections)
                    if audio_detections is not None
                    else None
                ),
                confidence_score=confidence_score,
                scientific_name=(
                    wikipedia_details["scientific_name"] if wikipedia_details else None
                ),
                wikipedia_description=wikipedia_details["description"] if wikipedia_details else None,
                wikipedia_url=wikipedia_details["wikipedia_url"] if wikipedia_details else None,
                wikidata_url=wikipedia_details["wikidata_url"] if wikipedia_details else None,
            )
            db.session.add(sighting)
            try:
                db.session.flush()
                if identified_species and audio_detections:
                    notification_body = (
                        f"Your photo was identified as {identified_species}; "
                        f"BirdNET detected {len(audio_detections)} bird species in your recording."
                    )
                elif identified_species:
                    notification_body = (
                        f"Your photo was identified as {identified_species} and saved to your journal."
                    )
                elif audio_detections:
                    notification_body = (
                        f"BirdNET detected {len(audio_detections)} bird species in your recording."
                    )
                elif audio_filename and audio_detections == []:
                    notification_body = (
                        "Your recording was analyzed, but BirdNET found no bird detections."
                    )
                elif species:
                    notification_body = f"{species} sighting saved to your journal."
                else:
                    notification_body = "An unidentified sighting was saved to your journal."
                db.session.add(
                    AppNotification(
                        user_id=current_user.id,
                        kind="birdwatching",
                        title="New sighting saved",
                        body=notification_body,
                        dedupe_key=f"birdwatching:sighting:{sighting.id}",
                    )
                )
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                for media_path in saved_paths:
                    try:
                        os.remove(media_path)
                    except FileNotFoundError:
                        pass
                    except OSError:
                        current_app.logger.exception("Failed to remove an unlinked sighting file.")
                raise
            if identification_error:
                current_app.logger.warning("Bird identification failed: %s", identification_error)
                flash(
                    f"Your sighting was saved, but BirdBuddy couldn't identify the photo. {identification_error}",
                    "error",
                )
            elif identified_species and entered_species:
                flash(
                    f"BirdBuddy's AI suggestion is {identified_species}. Your entered species was kept.",
                    "success",
                )
            elif identified_species:
                flash(
                    f"BirdBuddy's AI suggestion is {identified_species}. Your sighting has been saved.",
                    "success",
                )
            elif audio_filename and not photo_filename:
                flash(
                    "Your bird sound recording has been saved.",
                    "success",
                )
            else:
                flash("Your sighting has been saved.", "success")
            if audio_identification_error:
                current_app.logger.warning(
                    "BirdNET audio identification failed: %s",
                    audio_identification_error,
                )
                flash(
                    "Your audio recording was saved, but BirdNET could not identify it. "
                    f"{audio_identification_error}",
                    "error",
                )
            elif audio_filename and audio_detections == []:
                flash(
                    "BirdNET analyzed your audio but found no bird detections.",
                    "info",
                )
            elif audio_filename and audio_detections:
                flash(
                    f"BirdNET detected {len(audio_detections)} bird species in your audio.",
                    "success",
                )
            if wikipedia_error:
                current_app.logger.warning("Wikipedia detail lookup failed: %s", wikipedia_error)
                flash(str(wikipedia_error), "error")
            elif wikipedia_details and wikipedia_details["warning"]:
                flash(wikipedia_details["warning"], "info")
            return redirect(url_for("dashboard"))

        return render_dashboard(form), 400

    @app.get("/sightings/<int:sighting_id>/audio")
    @login_required
    def sighting_audio(sighting_id):
        sighting = db.session.get(Sighting, sighting_id)
        if sighting is None or sighting.user_id != current_user.id or not sighting.audio_filename:
            abort(404)

        response = send_from_directory(
            os.path.join(app.instance_path, "uploads"),
            sighting.audio_filename,
            mimetype=AUDIO_MIME_TYPES.get(
                os.path.splitext(sighting.audio_filename)[1].lower(),
                "application/octet-stream",
            ),
        )
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/sightings/<int:sighting_id>/photo")
    @login_required
    def sighting_photo(sighting_id):
        sighting = db.session.get(Sighting, sighting_id)
        if sighting is None or sighting.user_id != current_user.id or not sighting.photo_filename:
            abort(404)

        response = send_from_directory(
            os.path.join(app.instance_path, "uploads"),
            sighting.photo_filename,
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def photo_request_too_large(_error):
        if current_user.is_authenticated:
            flash("The photo or audio upload exceeds its allowed size.", "error")
            return redirect(url_for("dashboard"))
        return "Upload too large.", 413

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        session.clear()
        flash("You have been signed out.", "success")
        return redirect(url_for("login"))

    @app.cli.command("init-db")
    def init_db():
        """Create tables and safely upgrade legacy user and sighting tables."""
        db.create_all()
        user_columns = {column["name"] for column in inspect(db.engine).get_columns(User.__tablename__)}
        if "name" not in user_columns:
            with db.engine.begin() as connection:
                connection.execute(
                    text('ALTER TABLE "user" ADD COLUMN name VARCHAR(100) NOT NULL DEFAULT \'\'')
                )
                connection.execute(
                    text(
                        'UPDATE "user" SET name = substr(email, 1, instr(email, \'@\') - 1) '
                        "WHERE name = ''"
                    )
                )
        if "password_reset_nonce" not in user_columns:
            with db.engine.begin() as connection:
                connection.execute(
                    text(
                        'ALTER TABLE "user" ADD COLUMN password_reset_nonce VARCHAR(64) '
                        "NOT NULL DEFAULT ''"
                    )
                )
                connection.execute(
                    text(
                        'UPDATE "user" SET password_reset_nonce = lower(hex(randomblob(32))) '
                        "WHERE password_reset_nonce = ''"
                    )
                )
        sighting_columns = {column["name"] for column in inspect(db.engine).get_columns(Sighting.__tablename__)}
        sighting_additions = {
            "photo_filename": "VARCHAR(40)",
            "audio_filename": "VARCHAR(40)",
            "identification_label": "VARCHAR(100)",
            "audio_detections": "TEXT",
            "latitude": "FLOAT",
            "longitude": "FLOAT",
            "confidence_score": "FLOAT",
            "scientific_name": "VARCHAR(200)",
            "wikipedia_description": "TEXT",
            "wikipedia_url": "VARCHAR(1000)",
            "wikidata_url": "VARCHAR(1000)",
        }
        for column_name, column_type in sighting_additions.items():
            if column_name not in sighting_columns:
                with db.engine.begin() as connection:
                    connection.execute(
                        text(
                            f'ALTER TABLE "sighting" ADD COLUMN "{column_name}" {column_type}'
                        )
                    )
        _ensure_sqlite_foreign_key(Sighting, "user_id", "user", "id")
        _ensure_sqlite_foreign_key(BirdFavorite, "user_id", "user", "id")
        click.echo("Database tables created or updated.")

    @app.cli.command("create-user")
    def create_user():
        """Create a user with a securely hashed password."""
        name = click.prompt("Name").strip()
        if not name or len(name) > 100:
            raise click.ClickException("Name is required and must be 100 characters or fewer.")

        email = click.prompt("Email address").strip().lower()
        if len(email) > 254 or not re.fullmatch(EMAIL_PATTERN, email):
            raise click.ClickException("Enter a valid email address.")

        if db.session.scalar(select(User.id).where(User.email == email)) is not None:
            raise click.ClickException("A user with that email address already exists.")

        password = click.prompt(
            "Password (12 to 256 characters)",
            hide_input=True,
            confirmation_prompt=True,
        )
        if not 12 <= len(password) <= 256:
            raise click.ClickException("Password must be between 12 and 256 characters.")

        db.session.add(User(name=name, email=email, password_hash=generate_password_hash(password)))
        db.session.commit()
        click.echo("User created.")

    return app


app = create_app()
