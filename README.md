# BirdBuddy Login

A mobile-friendly Flask sign-in app with a SQLite user table, server-side form
validation, CSRF protection, password hashing, and secure Flask-Login sessions.
The interface uses a forest-green, cream, and white palette.

## Requirements

- Python 3.10+
- pip

## Run locally

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SECRET_KEY = (py -c "import secrets; print(secrets.token_hex(32))")
flask --app app init-db
flask --app app create-user
flask --app app run
```

Open <http://127.0.0.1:5000/login>. The `create-user` command prompts for an
email and a password (minimum 12 characters); passwords are stored as hashes.
There is no public registration or built-in demo account.

## Configuration

Copy `.env.example` as a reference and set the variables in your environment:

- `SECRET_KEY` is required. Generate a unique random value and keep it private.
- `DATABASE_URL` defaults to `sqlite:///users.db` inside Flask's `instance/`
  directory.
- Set `APP_ENV=production` when serving over HTTPS to enable the `Secure`
  session-cookie attribute. Do not use Flask's development server in production.

Sessions are HTTP-only, SameSite=Lax, and expire after 30 minutes. Login and
logout forms use CSRF tokens, failed logins use a generic message, and each
successful login starts with a cleared session.

## Tests

```powershell
py -m pip install -r requirements.txt
py -m pip install pytest
py -m pytest
```