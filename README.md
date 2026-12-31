# BirdBuddy

A mobile-friendly Flask app with SQLite user accounts, a personal sightings
dashboard, validated sign-up and sign-in forms, CSRF protection, password
hashing, and secure sessions. The interface uses a forest-green, cream, and
white palette.

## Requirements

- Python 3.11 through 3.14
- pip

## Run locally

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
python -m flask --app app init-db
python -m flask --app app run
```

Open <http://127.0.0.1:5000/signup> to create an account, or
<http://127.0.0.1:5000/login> to sign in. Sign-up requires a name, a valid
email address, and a password of at least 12 characters. Email addresses are
normalized and unique. Passwords are stored as hashes. The optional
`create-user` command prompts for a name, email, and password.

## Password reset email

The login page's **Forgot password?** link sends a reset link by SMTP. Configure
`MAIL_SERVER`, `MAIL_PORT`, `MAIL_DEFAULT_SENDER`, `MAIL_USE_TLS`, and either
both `MAIL_USERNAME`/`MAIL_PASSWORD` or neither. Use port 587 with STARTTLS
(the default), or set `MAIL_USE_TLS=false` and `MAIL_USE_SSL=true` for implicit
TLS (commonly port 465). Reset links expire after one hour and can only be used
once. The request response does not reveal whether an email belongs to an
account; delivery failures are recorded in the application log.

In production, set `APP_ENV=production` and `PUBLIC_BASE_URL` to the app's
HTTPS origin (for example `https://birds.example.com`). Production startup
requires SMTP settings and HTTPS reset links. Keep mail credentials and the
secret key outside source control.

If upgrading a database created by an earlier version, run
`flask --app app init-db` once before starting the server; it adds the name
and password-reset nonce columns, the sighting photo and identification-result
columns, the notifications table, and uses each existing email's local part as
a starting display name. It also upgrades legacy sighting and favorite
user-ownership relationships. The migration copies existing rows in a
transaction; if it finds orphaned references or unsupported extra columns, it
stops instead of deleting or silently discarding data.

The `sighting` history and `bird_favorite` tables reference their owning user,
and the ORM exposes those user relationships. `bird_profile` is a shared cache
of optional bird details, so sightings and favorites do not require a cached
profile to exist. The Life List is computed from each user's sightings rather
than stored as a second table, keeping first-seen dates and counts in sync when
sightings change.

The public homepage is available at <http://127.0.0.1:5000/>.

## Dashboard

After signing in, the dashboard reads sightings belonging to that user from
SQLite. It shows the total number of sightings, case-insensitive distinct
identified species, and the six most recent sightings. Use **Log a sighting**
to save the bird name, date observed, and an optional note; leave the bird name
blank for an unidentified bird. Add a JPEG, PNG, or WebP photo from the gallery or camera;
the dashboard previews it before saving. Photos are limited to 5 MB, validated
as images on the server, stored privately, and only served to their owner.
New databases get the `sighting` table through `flask --app app init-db`.
Existing databases should rerun that command to add the photo and identification
columns, audio result data, optional GPS coordinates, and the cached bird-profile
table. Empty dashboards show guidance instead of sample data.

Location is optional. The browser requests geolocation permission only after
the user selects **Use my location**; latitude and longitude can also be entered
manually. Coordinates are stored with the sighting and displayed only in the
signed-in user's dashboard and identification history.

The sighting form accepts WAV, MP3, OGG, FLAC, and AIFF files up to 10 MB, or
records a sound as WAV through the browser microphone for up to 30 seconds. The
browser asks for microphone permission, provides playback before saving, and
reports denied or unavailable microphone access. Saved audio stays private to
its owner and can be played from recent activity and identification history.
BirdNET 3.0 ONNX analysis runs locally on the application server, so recordings
are not sent to an inference API. Its first use downloads the model files
(about 345 MB). BirdNET scores are model scores, not probabilities. Successful
empty results are shown separately from analysis failures.

## Profile

The authenticated Profile page lets users view and update their name and email
address. Email addresses are normalized and must remain unique. Profile totals
are calculated from the signed-in user's records: total sightings, distinct
species names, and successful AI identifications. Identification totals count
photo model results plus individual BirdNET audio species detections; failed or
empty analyses are excluded.

### Bird identification

When a photo is added, BirdBuddy runs the
[Birds-Classifier-EfficientNetB2](https://huggingface.co/dennisjooo/Birds-Classifier-EfficientNetB2)
ONNX model locally on the application server. The first photo may take longer
while the model files are downloaded and cached from Hugging Face; subsequent
predictions use the local cache. No uploaded photo is sent to a third-party
inference API. A model prediction fills the species field only when no species
was entered manually. Results show the uploaded image, predicted bird, model
confidence, and a low-confidence warning for scores below 60%. Bird descriptions
come from Wikipedia and scientific names from its linked Wikidata entry; both
sources are linked in the result. Unavailable reference details are left blank
and reported rather than fabricated. Predictions are suggestions and can be
incorrect.

### Identification history

The authenticated Identification History page lists the signed-in user's saved
photo and audio results. Photo uploads that did not produce an identification
are shown as such rather than assigned a guessed result. Audio shows BirdNET's
species detections, scientific names, model scores, and saved recording.
Deleting a history entry deletes its associated sighting and private media.

## Bird library

The authenticated Bird library is each user's life list: it groups their
sightings by unique bird name and shows the first-seen date and total sightings.
The list is queried from current sighting records, so adding or deleting a
sighting updates its totals and first-seen date without a separate refresh job.
It opens a page for each species. Search matches common names, scientific
names, and habitat; missing bird profiles are fetched from Wikipedia when needed
and cached in SQLite. Habitat, diet, description, and behavior excerpts are
taken only from matching Wikipedia article sections; missing sections display
**Not available**. Pages link to their Wikipedia article and include attribution
to the CC BY-SA 4.0 license. Failed lookups are reported, and search results
indicate when they may be incomplete rather than replacing missing details with
generated text. Users can privately star birds in their own library; matching
BirdNET detections are marked as favorites without hiding other detections.
The Favorites page lists and removes each user's saved species.

## Favorites

Add a favorite from a bird card in the Life List, then view or remove saved
species from the authenticated Favorites page. Favorite records are scoped to
the signed-in account; another user cannot view or remove them. A favorite can
still be removed from this page if its original sighting has since been deleted.

## Seasonal migration estimates

The authenticated Seasonal estimates page uses BirdNET Geo 4.0 to estimate which
species may be encountered at a location during the current BirdNET week. It
filters the model output to bird species using BirdNET's local taxonomy. Results
are seasonal-presence estimates, not confirmation that a species is present or
migrating; resident birds may appear. BirdNET scores are not probabilities.
Successful empty results and model or taxonomy failures are shown distinctly;
the app does not substitute sample species.

The most recent geotagged sighting belonging to the signed-in user is prefilled
as a convenience. Otherwise, coordinates can be entered manually or browser
location can be requested only after selecting **Use my location**. Coordinates
are used for that estimate and are not saved by the migration page or sent to a
third-party inference service. On first use, BirdNET downloads and caches its
Geo model and the corresponding taxonomy on the application server.

## Notifications

The authenticated Notifications page shows an update when a sighting is saved
and when a seasonal estimate request returns one or more BirdNET results. Empty
or failed estimate requests do not create migration updates. Estimate
notifications are deduplicated per user, BirdNET week, and approximate location;
their deduplication key does not expose the coordinates. Each saved sighting
creates one birdwatching update. Users can mark their own updates as read, and
the dashboard shows their unread count. These updates are generated when the
user saves a sighting or requests estimates; there is no scheduled alerting.

## Nearby places

The authenticated Nearby places page searches OpenStreetMap for parks and
wetlands within 5 km of a chosen location and displays the returned places on a
Leaflet map. The search runs only after **Find nearby places** is selected.
Coordinates are sent to the OpenStreetMap Overpass service for that search and
are not saved by this page. Browser location is requested only after the user
selects **Use my location**; if permission is denied or unavailable, coordinates
can be entered manually. A signed-in user's most recent saved sighting location
is prefilled when available.

Place results include OpenStreetMap links and attribution. An empty search is
shown separately from service errors. If Leaflet or map tiles fail, the app
reports the map problem while keeping any successful place list visible.

## Install on a phone

BirdBuddy includes a web app manifest, Android-sized and Apple touch icons, and
a service worker registered at the application root. Open the site over HTTPS
(or `localhost`) and use **Install app** when the browser offers it. On iOS,
choose **Add to Home Screen** from the browser's share menu. The service worker
caches only the static app shell and a simple offline page; private pages,
sightings, and uploads are always requested from the server and are not cached.

## Configuration

Copy `.env.example` as a reference and set the variables in your environment:

- `SECRET_KEY` is required. Generate a unique random value and keep it private.
- In production, `SECRET_KEY` must be at least 32 characters. `.env` is ignored
  by Git; `.env.example` is only a variable checklist and is not loaded
  automatically.
- `DATABASE_URL` defaults to `sqlite:///users.db` inside Flask's `instance/`
  directory.
- Set `APP_ENV=production` when serving over HTTPS to enable the `Secure`
  session-cookie attribute. Do not use Flask's development server in production.

Sessions are HTTP-only, SameSite=Lax, and expire after 30 minutes. Login and
logout forms use CSRF tokens, failed logins use a generic message, and each
successful login starts with a cleared session. Responses also set
anti-framing, MIME-sniffing, referrer, and browser-permission headers; production
responses include HSTS. Photo and audio uploads are size-limited, validated by
content, stored under generated names outside the static directory, and served
only to their owner. `requirements.txt` includes Flask-WTF for forms and CSRF
protection.

## Tests

```powershell
python -m pip install -r requirements.txt
python -m pip install pytest
python -m pytest
```