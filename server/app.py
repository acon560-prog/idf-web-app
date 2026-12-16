# File: server/app.py

import re
import json
import os
import math
import hashlib
import secrets
import smtplib
import statistics
from functools import lru_cache
from email.message import EmailMessage
from datetime import datetime, timedelta

import bcrypt
import stripe
from bson import ObjectId
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import (
    JWTManager,
    create_access_token,
    create_refresh_token,
    get_jwt_identity,
    jwt_required,
)
from flask_pymongo import PyMongo
from flask import send_from_directory
from pymongo.errors import DuplicateKeyError
try:
    from providers.idf_us import get_us_idf_curves
except ModuleNotFoundError:
    # Supports contexts where app.py is imported as server.app from repo root.
    from server.providers.idf_us import get_us_idf_curves

app = Flask(__name__, static_folder='build', static_url_path='')
default_origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
extra_origins = [
    origin.strip()
    for origin in (os.environ.get("FRONTEND_ORIGINS") or "").split(",")
    if origin.strip()
]
allowed_origins = default_origins + extra_origins

# Allow all Vercel preview domains automatically
allowed_origins.append(r"https://.*\.vercel\.app")

CORS(
    app,
    resources={r"/api/*": {"origins": allowed_origins}},
    supports_credentials=True,
)
def _frontend_response(filename):
    """Serve a built file without the frozen 1980 Last-Modified stamp.

    Cloud Run gives every deployed file that same ancient mtime. Browsers
    then treat the next deploy as unchanged, keep the old page, and request
    a script that no longer exists. The screen stays blank until the cache
    is cleared.
    """
    hashed = filename.startswith("static/")
    response = send_from_directory(
        app.static_folder,
        filename,
        conditional=False,
        etag=False,
        max_age=31536000 if hashed else 0,
    )
    response.headers.pop("Last-Modified", None)
    if filename == "index.html":
        response.headers["Cache-Control"] = "no-store, max-age=0"
    elif hashed:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    if path:
        root = os.path.realpath(app.static_folder)
        file_path = os.path.realpath(os.path.join(app.static_folder, path))
        if file_path.startswith(root + os.sep) and os.path.isfile(file_path):
            return _frontend_response(path)
        # A missing script must not come back as the HTML page. Browsers
        # would try to run that HTML and leave the screen blank.
        if path.startswith("static/"):
            return ("Not found", 404)
    return _frontend_response("index.html")
@app.errorhandler(404)
def handle_not_found(_error):
    if request.path.startswith("/api"):
        return jsonify({'error': 'Not Found'}), 404
    return send_from_directory(app.static_folder, 'index.html')

app.config['MONGO_URI'] = os.environ.get('MONGO_URI', 'mongodb://localhost:27017/civispec')
app.config['JWT_SECRET_KEY'] = os.environ.get('JWT_SECRET_KEY', 'change-me')
app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(hours=1)
app.config['JWT_REFRESH_TOKEN_EXPIRES'] = timedelta(days=30)

mongo = PyMongo(app)
jwt = JWTManager(app)

users_collection = mongo.db.users
submissions_collection = mongo.db.submissions
ADMIN_EMAIL = (os.environ.get('ADMIN_EMAIL') or '').strip().lower()

# Stripe config (required for card-based trials)
STRIPE_SECRET_KEY = (os.environ.get("STRIPE_SECRET_KEY") or "").strip() or None
STRIPE_WEBHOOK_SECRET = (os.environ.get("STRIPE_WEBHOOK_SECRET") or "").strip() or None
STRIPE_PRICE_CONSULTANT_MONTHLY = (os.environ.get("STRIPE_PRICE_CONSULTANT_MONTHLY") or "").strip() or None
STRIPE_PRICE_MUNICIPAL_ANNUAL = (os.environ.get("STRIPE_PRICE_MUNICIPAL_ANNUAL") or "").strip() or None
STRIPE_PRICE_LIFETIME = (os.environ.get("STRIPE_PRICE_LIFETIME") or "").strip() or None
FRONTEND_URL = (os.environ.get("FRONTEND_URL") or "http://localhost:3000").rstrip("/")
STRIPE_TRIAL_VERIFICATION_AMOUNT_CENTS = int(os.environ.get("STRIPE_TRIAL_VERIFICATION_AMOUNT_CENTS") or "100")
STRIPE_CURRENCY = (os.environ.get("STRIPE_CURRENCY") or "cad").lower().strip()
LIFETIME_MEMBERSHIP_LIMIT = int(os.environ.get("LIFETIME_MEMBERSHIP_LIMIT") or "300")
# Where Contact form notifications are delivered (not necessarily the SMTP From address).
CONTACT_TO_EMAIL = (
    (os.environ.get("CONTACT_TO_EMAIL") or "fernando.davila@civispec.com").strip().lower()
)

if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

# Define the provinces to load. Add more as you get the data for them.
PROVINCES = ['QC', 'ON', 'BC', 'AB', 'MB', 'SK', 'NB', 'NL', 'NS', 'PE', 'YT', 'NT', 'NU']

STATIONS_DATA = []
STATION_LOOKUP = {}
IDF_DATA = {}
IDF_KEY_MAPPING = {}
IDF_STATION_IDS = set() 

# Optional: IDF_CC (climate change) exports/factors (per-station)
IDF_CC_ROOT = os.path.join(os.path.dirname(__file__), "data", "idf_cc")
IDF_CC_EXPORTS_ROOT = os.path.join(os.path.dirname(__file__), "data", "idf_cc_exports")
IDF_CC_FACTORS_ROOT = os.path.join(os.path.dirname(__file__), "data", "idf_cc_factors")


def _median(values):
    clean = [v for v in values if v is not None]
    if not clean:
        return None
    try:
        return statistics.median(clean)
    except Exception:
        clean.sort()
        mid = len(clean) // 2
        if len(clean) % 2 == 1:
            return clean[mid]
        return (clean[mid - 1] + clean[mid]) / 2.0


def _parse_idf_cc_station_id(header_line: str):
    if not isinstance(header_line, str):
        return None
    m = re.search(r"Station ID:\s*([0-9A-Za-z]+)", header_line)
    return m.group(1).strip() if m else None


def _parse_idf_cc_final_year(line: str):
    if not isinstance(line, str):
        return None
    m = re.search(r"final year:\s*([0-9]{4})", line, flags=re.IGNORECASE)
    try:
        return int(m.group(1)) if m else None
    except Exception:
        return None


def _parse_idf_cc_intensity_table(lines, start_index):
    """
    Parses an "Intensity (mm/h)" table starting at or after start_index.
    Returns (table_dict, next_index, return_periods)
    table_dict: {duration_minutes(int): {rp(str): value(float)}}
    """
    i = start_index
    # find header line starting with t\T
    while i < len(lines) and "t\\T" not in (lines[i] or ""):
        i += 1
    if i >= len(lines):
        return None, start_index, None

    header_tokens = str(lines[i]).strip().split()
    # header like: ["t\\T","2","5","10",...]
    rps = [t.strip() for t in header_tokens[1:] if t.strip()]
    i += 1

    table = {}
    while i < len(lines):
        raw = lines[i]
        line = (raw or "").strip()
        if not line:
            break
        if line.lower().startswith("precipitation") or line.lower().startswith("model:") or line.startswith("-"):
            break
        tokens = line.split()
        if not tokens:
            break
        # duration is first token (minutes)
        try:
            dur = int(float(tokens[0]))
        except Exception:
            break
        row = {}
        for idx, rp in enumerate(rps):
            if idx + 1 >= len(tokens):
                continue
            try:
                row[rp] = float(tokens[idx + 1])
            except Exception:
                continue
        if row:
            table[dur] = row
        i += 1

    return table, i, rps


@lru_cache(maxsize=1)
def _idf_cc_index():
    """
    Maps stationId -> path to IDF_CC export file.
    We scan once on first use to keep runtime cost low.
    """
    mapping = {}
    if not os.path.isdir(IDF_CC_ROOT):
        # still allow exports root to be scanned
        pass
    for root in [IDF_CC_ROOT, IDF_CC_EXPORTS_ROOT]:
        if not os.path.isdir(root):
            continue
        for _root, _dirs, files in os.walk(root):
            for filename in files:
                if not filename.lower().endswith(".csv"):
                    continue
                path = os.path.join(_root, filename)
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as fp:
                        # station id is usually on the first few lines
                        for _ in range(30):
                            line = fp.readline()
                            if not line:
                                break
                            sid = _parse_idf_cc_station_id(line)
                            if sid:
                                mapping[str(sid)] = path
                                break
                except Exception:
                    continue
    return mapping


@lru_cache(maxsize=1)
def _idf_cc_factors_index():
    """
    Maps stationId -> path to compact factor JSON file.
    """
    mapping = {}
    if not os.path.isdir(IDF_CC_FACTORS_ROOT):
        return mapping
    for root, _dirs, files in os.walk(IDF_CC_FACTORS_ROOT):
        for filename in files:
            if not filename.lower().endswith(".json"):
                continue
            path = os.path.join(root, filename)
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    doc = json.load(fp)
                sid = doc.get("stationId")
                if sid:
                    mapping[str(sid)] = path
            except Exception:
                continue
    return mapping


@lru_cache(maxsize=128)
def _load_idf_cc_factors(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return None


@lru_cache(maxsize=64)
def _load_idf_cc_export(path: str):
    """
    Parses an IDF_CC v8-style export and returns:
      {
        stationId, finalYear,
        baseline: {dur: {rp: val}},
        scenarios: { 'ssp585': [table1, table2, ...], ... },
        modelsPerScenario: { 'ssp585': N, ... }
      }
    """
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
            lines = [line.rstrip("\n") for line in fp.readlines()]
    except Exception:
        return None

    station_id = None
    final_year = None
    baseline = None
    scenarios = {}

    # Try to capture station id and final year from header
    for j in range(min(40, len(lines))):
        if station_id is None:
            station_id = _parse_idf_cc_station_id(lines[j])
        if final_year is None:
            final_year = _parse_idf_cc_final_year(lines[j])

    # Baseline historical intensity table: first "Intensity (mm/h)" section in file
    for i, line in enumerate(lines[:200]):
        if str(line).strip().lower().startswith("intensity (mm/h)"):
            baseline, _next_i, _rps = _parse_idf_cc_intensity_table(lines, i)
            break

    # Model/scenario tables
    i = 0
    while i < len(lines):
        line = (lines[i] or "").strip()
        if line.lower().startswith("model:"):
            # read forward to find Experiment and then Intensity table
            experiment = None
            j = i
            while j < len(lines) and j < i + 20:
                l2 = (lines[j] or "").strip()
                if l2.lower().startswith("experiment:"):
                    experiment = l2.split(":", 1)[1].strip()
                if l2.lower().startswith("intensity (mm/h)"):
                    break
                j += 1
            if experiment and j < len(lines) and (lines[j] or "").strip().lower().startswith("intensity (mm/h)"):
                table, next_idx, _rps = _parse_idf_cc_intensity_table(lines, j)
                # experiment is like "historical,ssp585" -> scenario is last token
                scenario = experiment.split(",")[-1].strip().lower()
                if table:
                    scenarios.setdefault(scenario, []).append(table)
                i = next_idx
                continue
        i += 1

    models_per = {k: len(v) for k, v in scenarios.items()}
    return {
        "stationId": station_id,
        "finalYear": final_year,
        "baseline": baseline,
        "scenarios": scenarios,
        "modelsPerScenario": models_per,
    }


def _idf_cc_ensemble_median(table_list):
    if not table_list:
        return None
    out = {}
    durations = set()
    rps = set()
    for t in table_list:
        durations.update(t.keys())
        for d, row in t.items():
            rps.update(row.keys())
    for d in sorted(durations):
        out_row = {}
        for rp in sorted(rps, key=lambda x: int(x) if str(x).isdigit() else 10**9):
            vals = []
            for t in table_list:
                v = t.get(d, {}).get(rp)
                if isinstance(v, (int, float)) and math.isfinite(v):
                    vals.append(float(v))
            med = _median(vals)
            if med is not None:
                out_row[str(rp)] = float(med)
        if out_row:
            out[int(d)] = out_row
    return out


def normalize_email(email: str) -> str:
    return email.strip().lower() if isinstance(email, str) else ''


def normalize_username(username: str) -> str:
    if not isinstance(username, str):
        return ""
    cleaned = username.strip().lower()
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"[^a-z0-9._-]", "", cleaned)
    return cleaned[:40]


def generate_available_username(base: str = "") -> str:
    seed = normalize_username(base) or "user"
    seed = seed[:24]
    candidate = seed
    attempts = 0
    while attempts < 40:
        if not users_collection.find_one({"username": candidate}):
            return candidate
        suffix = os.urandom(2).hex()
        prefix_max = max(1, 24 - len(suffix) - 1)
        candidate = f"{seed[:prefix_max]}_{suffix}"
        attempts += 1
    return f"user_{os.urandom(3).hex()}"


def determine_role(user_doc) -> str:
    if not user_doc:
        return 'user'
    role = user_doc.get('role')
    if role:
        return role
    email = normalize_email(user_doc.get('email'))
    if email and email == ADMIN_EMAIL:
        return 'admin'
    return 'user'


def isoformat_or_none(value):
    if isinstance(value, datetime):
        if value.tzinfo:
            return value.isoformat()
        return value.replace(microsecond=0).isoformat() + 'Z'
    return None


def to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    if isinstance(value, (int, float)):
        return value != 0
    return False


def serialize_user(user_doc):
    if not user_doc:
        return None
    role = determine_role(user_doc)
    return {
        'id': str(user_doc['_id']),
        'email': user_doc.get('email'),
        'name': user_doc.get('name'),
        'subscriptionStatus': user_doc.get('subscriptionStatus', 'trialing'),
        'plan': user_doc.get('plan'),
        'trialStartsAt': isoformat_or_none(user_doc.get('trialStartsAt')),
        'trialEndsAt': isoformat_or_none(user_doc.get('trialEndsAt')),
        'stripeCustomerId': user_doc.get('stripeCustomerId'),
        'trialUsed': bool(user_doc.get('trialUsed')),
        'trialAutoRenewConsent': bool(user_doc.get('trialAutoRenewConsent')),
        'trialAutoRenewPlan': user_doc.get('trialAutoRenewPlan'),
        'role': role,
    }


def serialize_submission(doc):
    if not doc:
        return None
    return {
        '_id': str(doc.get('_id')),
        'name': doc.get('name'),
        'email': doc.get('email'),
        'message': doc.get('message'),
        'sendCopy': bool(doc.get('sendCopy')),
        'createdAt': isoformat_or_none(doc.get('createdAt')) or isoformat_or_none(doc.get('date')),
        'date': isoformat_or_none(doc.get('date')) or isoformat_or_none(doc.get('createdAt')),
    }


def generate_tokens(user_doc):
    identity = str(user_doc['_id'])
    role = determine_role(user_doc)
    additional_claims = {
        'email': user_doc.get('email'),
        'subscriptionStatus': user_doc.get('subscriptionStatus', 'trialing'),
        'role': role,
    }
    access_token = create_access_token(identity=identity, additional_claims=additional_claims)
    refresh_token = create_refresh_token(identity=identity)
    return {
        'accessToken': access_token,
        'refreshToken': refresh_token,
    }


def get_user_by_id(user_id):
    try:
        return users_collection.find_one({'_id': ObjectId(user_id)})
    except Exception:
        return None


def get_current_user():
    identity = get_jwt_identity()
    if not identity:
        return None
    return get_user_by_id(identity)


def open_access_mode_enabled() -> bool:
    """
    Feedback period: when true, any authenticated user can use IDF APIs
    without an active trial/subscription. Stripe/billing code stays intact.
    Set env OPEN_ACCESS_MODE=false (or unset) to restore paywall enforcement.
    """
    return os.environ.get("OPEN_ACCESS_MODE", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def user_has_active_access(user_doc):
    if not user_doc:
        return False

    # Temporary feedback open-access (no payment required)
    if open_access_mode_enabled():
        return True

    # Admin always has access
    if determine_role(user_doc) == 'admin':
        return True

    status = user_doc.get('subscriptionStatus')
    trial_end = user_doc.get('trialEndsAt')
    now = datetime.utcnow()

    # Treat as paid only when billing markers exist
    has_paid_subscription = bool(user_doc.get('stripeCustomerId') or user_doc.get('plan'))
    if status == 'active' and has_paid_subscription:
        return True

    # Trial logic for non-admin users (and "active" users without billing markers)
    if status in ('trialing', 'active'):
        if isinstance(trial_end, datetime):
            if now <= trial_end:
                return True
            users_collection.update_one(
                {'_id': user_doc['_id']},
                {'$set': {'subscriptionStatus': 'trial_expired', 'updatedAt': now}},
            )
            return False
        # Legacy users in trialing state without a trial end
        if status == 'trialing':
            return True

    return False

def trial_already_used(user_doc) -> bool:
    """
    One-trial-per-email enforcement.
    Treat any existing trial history as "used", even if legacy documents don't have trialUsed flag.
    """
    if not user_doc:
        return False
    if user_doc.get('trialUsed') is True:
        return True
    if isinstance(user_doc.get('trialStartsAt'), datetime):
        return True
    if user_doc.get('subscriptionStatus') in ('trialing', 'trial_expired', 'active', 'canceled', 'past_due', 'incomplete'):
        # If they've ever had a subscription lifecycle state recorded, don't grant another trial.
        return True
    return False


def idf_access_denied_response(user_doc):
    status = (user_doc or {}).get('subscriptionStatus')
    if str(status or "").strip().lower() == "trial_pending":
        return jsonify({
            'error': 'Please verify your card to start your 7-day trial and access IDF data.',
            'code': 'trial_pending',
        }), 402
    return jsonify({
        'error': 'Your free trial has expired. Please subscribe to continue accessing IDF data.',
        'code': 'trial_expired',
    }), 402

def ensure_user_indexes():
    try:
        users_collection.create_index('email', unique=True, sparse=True)
    except Exception as exc:
        print(f"Failed to ensure user indexes: {exc}")
    try:
        users_collection.create_index('passwordResetTokenHash', sparse=True)
    except Exception as exc:
        print(f"Failed to ensure password reset index: {exc}")

ensure_user_indexes()


PASSWORD_RESET_TOKEN_TTL = timedelta(hours=1)
PASSWORD_RESET_GENERIC_MESSAGE = (
    "If an account exists for that email, a password reset link has been sent."
)


def hash_password_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def clear_password_reset_fields(user_id):
    users_collection.update_one(
        {'_id': user_id},
        {
            '$unset': {
                'passwordResetTokenHash': '',
                'passwordResetExpiresAt': '',
                'passwordResetRequestedAt': '',
            },
            '$set': {'updatedAt': datetime.utcnow()},
        },
    )


def send_password_reset_email(to_email: str, reset_url: str, name: str = '') -> bool:
    email_user = (os.environ.get('EMAIL_USER') or '').strip()
    email_pass = (os.environ.get('EMAIL_PASS') or '').strip().replace(' ', '')
    if not email_user or not email_pass:
        print("Email credentials not configured; cannot send password reset email.")
        return False

    display_name = (name or '').strip() or 'there'
    msg = EmailMessage()
    msg['Subject'] = 'Reset your Civispec password'
    msg['From'] = email_user
    msg['To'] = to_email
    msg.set_content(
        f"Hi {display_name},\n\n"
        "We received a request to reset your Civispec password.\n\n"
        f"Open this link to choose a new password (valid for 1 hour):\n{reset_url}\n\n"
        "If you did not request this, you can ignore this email. "
        "Your password will stay the same.\n\n"
        "- Civispec Team"
    )

    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
            smtp.login(email_user, email_pass)
            smtp.send_message(msg)
    except Exception as exc:
        print(f"Failed to send password reset email: {exc}")
        return False

    return True


def log_submission_to_file(name, email, message):
    log_path = os.path.join(os.path.dirname(__file__), '..', 'submissions.log')
    try:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.utcnow().isoformat()}] {name} <{email}>: {message}\n")
    except OSError as exc:
        print(f"Failed to write submission log: {exc}")


def email_credentials_configured() -> bool:
    email_user = (os.environ.get('EMAIL_USER') or '').strip()
    email_pass = (os.environ.get('EMAIL_PASS') or '').strip()
    return bool(email_user and email_pass)


def send_contact_email(name, email, message, send_copy=False):
    """
    Send contact notification to CONTACT_TO_EMAIL using Gmail SMTP.
    Returns (ok: bool, error_code: str|None).
    error_code examples: email_not_configured, smtp_auth_failed, email_send_failed.
    """
    email_user = (os.environ.get('EMAIL_USER') or '').strip()
    # Gmail app passwords are often copied with spaces; strip them for login.
    email_pass = (os.environ.get('EMAIL_PASS') or '').strip().replace(' ', '')
    if not email_user or not email_pass:
        print(
            "EMAIL_USER/EMAIL_PASS not configured on server; "
            "contact form cannot send email (Mongo save may still succeed)."
        )
        return False, 'email_not_configured'

    contact_to = CONTACT_TO_EMAIL or email_user
    smtp_host = (os.environ.get('SMTP_HOST') or 'smtp.gmail.com').strip()
    smtp_port = int(os.environ.get('SMTP_PORT') or '465')

    # Normalize user-supplied fields before putting them in headers.
    safe_name = " ".join(str(name or "").splitlines()).strip()
    safe_email = " ".join(str(email or "").splitlines()).strip()

    msg_admin = EmailMessage()
    msg_admin['Subject'] = 'New Contact Form Submission — CiviSpec'
    msg_admin['From'] = email_user
    msg_admin['To'] = contact_to
    if safe_email and '@' in safe_email:
        msg_admin['Reply-To'] = safe_email
    if safe_name or safe_email:
        msg_admin['X-Original-Sender'] = (
            f"{safe_name} <{safe_email}>" if safe_name and safe_email else safe_name or safe_email
        )
    msg_admin.set_content(
        f"Name: {name}\nEmail: {email}\nMessage:\n{message}\n\n"
        f"— Sent from the CiviSpec contact form to {contact_to}"
    )

    try:
        with smtplib.SMTP_SSL(smtp_host, smtp_port) as smtp:
            smtp.login(email_user, email_pass)
            smtp.send_message(msg_admin)
            print(f"Contact notification emailed to {contact_to} (from {email_user})")

            if send_copy:
                msg_user = EmailMessage()
                msg_user['Subject'] = 'We received your message!'
                msg_user['From'] = email_user
                msg_user['To'] = email
                msg_user.set_content(
                    f"Hi {name},\n\nThanks for contacting CiviSpec. Here's what you sent:\n\n"
                    f"\"{message}\"\n\nWe'll get back to you soon.\n\n"
                    f"- CiviSpec\nFernando Davila, P.Eng.\n438-824-7573"
                )
                smtp.send_message(msg_user)
    except smtplib.SMTPAuthenticationError as exc:
        print(
            f"SMTP auth failed for EMAIL_USER={email_user} via {smtp_host}: {exc}. "
            "Use a Google account + App Password (not the normal password), "
            "or a Google Workspace address that can use smtp.gmail.com."
        )
        return False, 'smtp_auth_failed'
    except Exception as exc:
        print(f"Failed to send contact email to {contact_to} from {email_user}: {exc}")
        return False, 'email_send_failed'

    return True, None

for province_code in PROVINCES:
    # Construct file paths for each province.
    # Assumes your data is structured like this: data/QC/master...json
    stations_path = os.path.join(os.path.dirname(__file__), 'data', province_code, 'master_stations_enriched_validated.json')
    idf_path = os.path.join(os.path.dirname(__file__), 'data', province_code, 'idf_data_by_station.json')

    try:
        # Load station data
        with open(stations_path, 'r', encoding='utf-8') as f:
            stations = json.load(f)
            STATIONS_DATA.extend(stations)
            for station in stations:
                sid = station.get('stationId')
                if sid:
                    STATION_LOOKUP[sid] = station
        print(f"Successfully loaded stations metadata for {province_code}.")

        # Load IDF data and create mapping
        with open(idf_path, 'r', encoding='utf-8') as f:
            prov_idf_data = json.load(f)
            IDF_DATA.update(prov_idf_data)
            for key in prov_idf_data:
                # Use a more robust regex to find the station ID
                # This regex looks for a 7-digit number or a 3-digit number followed by 2 letters and 1 digit
                station_id_match = re.search(r'(\d{7}|\d{3}[A-Z]{2}\d)', key)
                if station_id_match:
                    station_id = station_id_match.group(1)
                    IDF_KEY_MAPPING[station_id] = key
                    IDF_STATION_IDS.add(station_id)
                else:
                    # Fallback for keys that don't match the regex
                    IDF_KEY_MAPPING[key] = key
                    IDF_STATION_IDS.add(key)
        print(f"Successfully loaded IDF data for {len(prov_idf_data)} stations in {province_code}.")
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Could not load data for {province_code}: {e}")
        continue
print(f"Total stations loaded: {len(STATIONS_DATA)}")
print(f"Total IDF data sets loaded: {len(IDF_DATA)}")


def parse_coordinate(value):
    try:
        if value in (None, ''):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def find_nearest_station_with_idf(station_id):
    origin = STATION_LOOKUP.get(station_id)
    if not origin:
        return None

    origin_lat = parse_coordinate(origin.get('lat'))
    origin_lon = parse_coordinate(origin.get('lon'))
    if origin_lat is None or origin_lon is None:
        return None

    best_station = None
    best_idf_key = None
    best_distance = float('inf')

    for candidate in STATIONS_DATA:
        candidate_id = candidate.get('stationId')
        if not candidate_id or candidate_id not in IDF_KEY_MAPPING:
            continue
        if candidate_id == station_id:
            continue

        cand_lat = parse_coordinate(candidate.get('lat'))
        cand_lon = parse_coordinate(candidate.get('lon'))
        if cand_lat is None or cand_lon is None:
            continue

        distance = haversine(origin_lat, origin_lon, cand_lat, cand_lon)
        if distance < best_distance:
            best_distance = distance
            best_station = candidate
            best_idf_key = IDF_KEY_MAPPING[candidate_id]

    if not best_station or best_idf_key is None:
        return None

    return {
        'station': best_station,
        'idf_key': best_idf_key,
        'distance_km': best_distance
    }


def find_nearest_station_with_idf_cc(station_id: str):
    """
    Finds the nearest station (same province when possible) that has either:
    - a compact IDF_CC factor JSON, or
    - an IDF_CC export CSV (fallback).
    Returns {station, distance_km, source} or None.
    """
    origin = STATION_LOOKUP.get(station_id)
    if not origin:
        return None

    origin_lat = parse_coordinate(origin.get("lat"))
    origin_lon = parse_coordinate(origin.get("lon"))
    if origin_lat is None or origin_lon is None:
        return None

    origin_prov = (origin.get("provinceCode") or "").strip().upper()

    factors_idx = _idf_cc_factors_index()
    exports_idx = _idf_cc_index()
    eligible_ids = set(factors_idx.keys()) | set(exports_idx.keys())
    if not eligible_ids:
        return None

    best_station = None
    best_distance = float("inf")
    best_source = None

    # Prefer same-province matches; if none exist, fall back to any eligible station.
    candidates = []
    if origin_prov:
        candidates = [
            s
            for s in STATIONS_DATA
            if (s.get("provinceCode") or "").strip().upper() == origin_prov
        ]
    if not candidates:
        candidates = STATIONS_DATA

    for candidate in candidates:
        candidate_id = candidate.get("stationId")
        if not candidate_id:
            continue
        candidate_id = str(candidate_id)
        if candidate_id == str(station_id):
            continue
        if candidate_id not in eligible_ids:
            continue

        cand_lat = parse_coordinate(candidate.get("lat"))
        cand_lon = parse_coordinate(candidate.get("lon"))
        if cand_lat is None or cand_lon is None:
            continue

        distance = haversine(origin_lat, origin_lon, cand_lat, cand_lon)
        if distance < best_distance:
            best_distance = distance
            best_station = candidate
            best_source = "idf_cc_factors_json" if candidate_id in factors_idx else "idf_cc_export_csv"

    if not best_station or best_distance == float("inf"):
        return None

    return {
        "station": best_station,
        "distance_km": best_distance,
        "source": best_source,
    }


@app.route('/api/auth/register', methods=['POST'])
def register():
    payload = request.get_json() or {}
    email = normalize_email(payload.get('email'))
    username = normalize_username(payload.get('username'))
    password = payload.get('password')
    name = payload.get('name', '')

    if not password:
        return jsonify({'error': 'Password is required.'}), 400

    if email:
        if users_collection.find_one({'email': email}):
            return jsonify({'error': 'An account with this email already exists.'}), 409
    if username:
        if users_collection.find_one({'username': username}):
            return jsonify({'error': 'An account with this username already exists.'}), 409

    if not email and not username:
        return jsonify({'error': 'An email or username is required.'}), 400

    if not username:
        username = generate_available_username(email.split('@', 1)[0] if email else "user")

    password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    now = datetime.utcnow()
    role = 'admin' if email and email == ADMIN_EMAIL else 'user'

    user_doc = {
        'email': email if email else None,
        'username': username,
        'name': name,
        'passwordHash': password_hash,
        # Trial is started only after card collection via Stripe Checkout.
        'subscriptionStatus': 'trial_pending',
        'plan': None,
        'stripeCustomerId': None,
        'trialUsed': False,
        'trialStartsAt': None,
        'trialEndsAt': None,
        'trialAutoRenewConsent': False,
        'trialAutoRenewConsentAt': None,
        'trialAutoRenewPlan': None,
        'createdAt': now,
        'updatedAt': now,
        'role': role,
    }

    try:
        result = users_collection.insert_one(user_doc)
    except DuplicateKeyError as exc:
        message = str(exc).lower()
        if "email" in message:
            return jsonify({'error': 'An account with this email already exists.'}), 409
        if "username" in message:
            return jsonify({'error': 'An account with this username already exists.'}), 409
        return jsonify({'error': 'An account with these credentials already exists.'}), 409
    user_doc['_id'] = result.inserted_id
    user_doc['role'] = role

    tokens = generate_tokens(user_doc)

    return jsonify({
        'user': serialize_user(user_doc),
        **tokens,
    }), 201


def _price_id_for_plan(plan: str):
    plan = (plan or "").strip().lower()
    if plan in ("consultant", "consultant_monthly", "monthly"):
        return STRIPE_PRICE_CONSULTANT_MONTHLY, "consultant_monthly"
    if plan in ("municipal", "municipal_annual", "annual"):
        return STRIPE_PRICE_MUNICIPAL_ANNUAL, "municipal_annual"
    if plan in ("lifetime", "lifetime_membership", "lifetime-membership"):
        return STRIPE_PRICE_LIFETIME, "lifetime"
    return None, None


@app.route('/api/billing/create-checkout-session', methods=['POST'])
@jwt_required()
def create_checkout_session():
    """
    Creates a Stripe Checkout session for a paid subscription (no trial).
    Trial access is started separately via explicit trial auto-renew consent flow.
    """
    if not STRIPE_SECRET_KEY:
        return jsonify({'error': 'Stripe is not configured.'}), 500

    user_doc = get_current_user()
    if not user_doc:
        return jsonify({'error': 'Authentication required.'}), 401

    payload = request.get_json() or {}
    plan = payload.get('plan') or 'consultant_monthly'
    price_id, plan_key = _price_id_for_plan(plan)
    if plan_key is None:
        return jsonify({'error': f'Unknown plan: {plan}'}), 400
    if not price_id:
        return jsonify({'error': f'Missing Stripe price ID for plan: {plan_key}'}), 500

    email = normalize_email(user_doc.get('email'))
    if not email:
        return jsonify({'error': 'A valid email is required for billing.'}), 400

    success_url = f"{FRONTEND_URL}/start?checkout=success"
    cancel_url = f"{FRONTEND_URL}/?checkout=cancel"

    customer_id = user_doc.get("stripeCustomerId")
    # Lifetime is a one-time purchase (not a subscription).
    if plan_key == "lifetime":
        sold_count = users_collection.count_documents({"plan": "lifetime"})
        if sold_count >= LIFETIME_MEMBERSHIP_LIMIT:
            return jsonify({"error": "Lifetime membership is sold out."}), 409

        session_kwargs = {
            "mode": "payment",
            "client_reference_id": str(user_doc["_id"]),
            "line_items": [{"price": price_id, "quantity": 1}],
            "metadata": {
                "userId": str(user_doc["_id"]),
                "purpose": "lifetime_purchase",
                "plan": "lifetime",
            },
            "payment_intent_data": {
                "metadata": {
                    "userId": str(user_doc["_id"]),
                    "purpose": "lifetime_purchase",
                    "plan": "lifetime",
                },
            },
            "allow_promotion_codes": True,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }

        customer_id = user_doc.get("stripeCustomerId")
        if customer_id:
            session_kwargs["customer"] = customer_id
        else:
            session_kwargs["customer_creation"] = "always"
            session_kwargs["customer_email"] = email

        session = stripe.checkout.Session.create(**session_kwargs)
        return jsonify({"url": session.url})

    session_kwargs = {
        "mode": "subscription",
        "client_reference_id": str(user_doc["_id"]),
        "line_items": [{"price": price_id, "quantity": 1}],
        "subscription_data": {
            "metadata": {
                "userId": str(user_doc["_id"]),
                "plan": plan_key,
            },
        },
        "payment_method_collection": "always",
        "allow_promotion_codes": True,
        "success_url": success_url,
        "cancel_url": cancel_url,
    }

    # Reuse an existing Stripe customer if available (e.g., after card verification)
    if customer_id:
        session_kwargs["customer"] = customer_id
    else:
        session_kwargs["customer_email"] = email

    session = stripe.checkout.Session.create(
        **session_kwargs,
    )

    return jsonify({"url": session.url})


@app.route('/api/billing/create-trial-verification-session', methods=['POST'])
@jwt_required()
def create_trial_verification_session():
    """
    Creates a Stripe Checkout payment session for a refundable $1 card verification.
    On successful verification, we create a 7-day subscription trial that auto-renews
    on the consultant monthly plan unless canceled. Explicit consent is required.
    """
    if not STRIPE_SECRET_KEY:
        return jsonify({'error': 'Stripe is not configured.'}), 500

    user_doc = get_current_user()
    if not user_doc:
        return jsonify({'error': 'Authentication required.'}), 401

    if trial_already_used(user_doc):
        return jsonify({'error': 'Trial already used for this account.'}), 409

    email = normalize_email(user_doc.get('email'))
    if not email:
        return jsonify({'error': 'A valid email is required for billing.'}), 400
    if not STRIPE_PRICE_CONSULTANT_MONTHLY:
        return jsonify({'error': 'Missing Stripe monthly plan configuration (STRIPE_PRICE_CONSULTANT_MONTHLY).'}), 500

    payload = request.get_json() or {}
    auto_renew_consent = to_bool(payload.get('autoRenewConsent'))
    if not auto_renew_consent:
        return jsonify({'error': 'Please accept trial auto-renew terms to continue.'}), 400

    success_url = f"{FRONTEND_URL}/start?trial=success"
    cancel_url = f"{FRONTEND_URL}/?trial=cancel"
    customer_id = user_doc.get("stripeCustomerId")

    session_kwargs = {
        "mode": "payment",
        "client_reference_id": str(user_doc["_id"]),
        "payment_intent_data": {
            # Save payment method for creating the trial subscription after verification.
            "setup_future_usage": "off_session",
            "metadata": {
                "userId": str(user_doc["_id"]),
                "purpose": "trial_autorenew_optin",
                "plan": "consultant_monthly",
                "trialAutoRenewConsent": "true",
            },
        },
        "line_items": [
            {
                "price_data": {
                    "currency": STRIPE_CURRENCY,
                    "unit_amount": STRIPE_TRIAL_VERIFICATION_AMOUNT_CENTS,
                    "product_data": {"name": "Trial verification (refunded)"},
                },
                "quantity": 1,
            }
        ],
        "metadata": {
            "userId": str(user_doc["_id"]),
            "purpose": "trial_autorenew_optin",
            "plan": "consultant_monthly",
            "trialAutoRenewConsent": "true",
        },
        "success_url": success_url,
        "cancel_url": cancel_url,
    }

    if customer_id:
        session_kwargs["customer"] = customer_id
    else:
        session_kwargs["customer_creation"] = "always"
        session_kwargs["customer_email"] = email

    try:
        session = stripe.checkout.Session.create(**session_kwargs)
    except stripe.error.StripeError as exc:
        # Return a structured JSON error so the frontend can show a useful message.
        user_message = getattr(exc, "user_message", None) or str(exc)
        return jsonify({'error': f'Unable to start trial verification. {user_message}'}), 502
    except Exception as exc:
        print(f"Unexpected trial checkout error: {exc}")
        return jsonify({'error': 'Unable to start trial verification. Please try again.'}), 500

    return jsonify({"url": session.url})


@app.route('/api/billing/stripe-webhook', methods=['POST'])
def stripe_webhook():
    """
    Stripe webhook handler to sync subscription/trial status to MongoDB.
    """
    if not STRIPE_WEBHOOK_SECRET:
        return jsonify({'error': 'Stripe webhook secret not configured.'}), 500

    payload = request.data
    sig_header = request.headers.get("Stripe-Signature")
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except Exception as exc:
        print(f"Stripe webhook verification failed: {exc}")
        return jsonify({'error': 'Invalid signature'}), 400

    event_type = event.get("type")
    data_object = (event.get("data") or {}).get("object") or {}
    now = datetime.utcnow()

    def _update_user_by_email_or_id(user_id: str | None, email: str | None, updates: dict):
        query = None
        if user_id:
            try:
                query = {"_id": ObjectId(user_id)}
            except Exception:
                query = None
        if not query and email:
            query = {"email": normalize_email(email)}
        if not query:
            return
        users_collection.update_one(query, {"$set": {**updates, "updatedAt": now}})

    try:
        if event_type == "checkout.session.completed":
            # Checkout session includes the subscription and customer IDs.
            session = data_object
            metadata = session.get("metadata") or {}
            purpose = (metadata.get("purpose") or "").strip().lower()

            # Legacy trial verification checkout (mode=payment with refundable $1)
            if purpose == "trial_verification":
                customer_id = session.get("customer")
                email = session.get("customer_details", {}).get("email") or session.get("customer_email")
                user_id = session.get("client_reference_id") or metadata.get("userId")
                payment_intent_id = session.get("payment_intent")

                # Refund the verification payment (idempotent by event id).
                if payment_intent_id:
                    try:
                        stripe.Refund.create(
                            payment_intent=payment_intent_id,
                            idempotency_key=event.get("id"),
                        )
                    except Exception as refund_exc:
                        print(f"Failed to refund trial verification payment: {refund_exc}")

                trial_start = now
                trial_end = now + timedelta(days=7)

                updates = {
                    "stripeCustomerId": customer_id,
                    "subscriptionStatus": "trialing",
                    "trialStartsAt": trial_start,
                    "trialEndsAt": trial_end,
                    "trialUsed": True,
                    "updatedAt": now,
                }
                _update_user_by_email_or_id(user_id, email, updates)
                return jsonify({'received': True})

            # New trial checkout: 7-day Stripe subscription trial with auto-renew opt-in.
            if purpose == "trial_autorenew_optin":
                customer_id = session.get("customer")
                email = session.get("customer_details", {}).get("email") or session.get("customer_email")
                user_id = session.get("client_reference_id") or metadata.get("userId")
                payment_intent_id = session.get("payment_intent")

                if not STRIPE_PRICE_CONSULTANT_MONTHLY:
                    print("Missing Stripe monthly price ID for trial auto-renew subscription setup (STRIPE_PRICE_CONSULTANT_MONTHLY).")
                    return jsonify({'received': True})

                # Refund the $1 verification charge (idempotent by event id).
                if payment_intent_id:
                    try:
                        stripe.Refund.create(
                            payment_intent=payment_intent_id,
                            idempotency_key=f"{event.get('id')}:trial-refund",
                        )
                    except Exception as refund_exc:
                        print(f"Failed to refund trial verification payment: {refund_exc}")

                subscription_id = None
                trial_start = now
                trial_end = now + timedelta(days=7)
                subscription_status = "trialing"
                plan_key = "consultant_monthly"
                payment_method_id = None

                if payment_intent_id:
                    try:
                        payment_intent = stripe.PaymentIntent.retrieve(payment_intent_id)
                        payment_method_id = payment_intent.get("payment_method")
                    except Exception as payment_intent_exc:
                        print(f"Failed to retrieve verification payment intent: {payment_intent_exc}")

                if customer_id:
                    try:
                        sub_kwargs = {
                            "customer": customer_id,
                            "items": [{"price": STRIPE_PRICE_CONSULTANT_MONTHLY}],
                            "trial_period_days": 7,
                            "metadata": {
                                "userId": str(user_id) if user_id else "",
                                "plan": plan_key,
                                "purpose": "trial_autorenew_optin",
                            },
                            "idempotency_key": event.get("id"),
                        }
                        if payment_method_id:
                            sub_kwargs["default_payment_method"] = payment_method_id
                        sub = stripe.Subscription.create(**sub_kwargs)
                        subscription_id = sub.get("id")
                        subscription_status = sub.get("status") or "trialing"
                        plan_key = (sub.get("metadata") or {}).get("plan") or plan_key
                        trial_start_unix = sub.get("trial_start")
                        trial_end_unix = sub.get("trial_end")
                        if trial_start_unix:
                            trial_start = datetime.utcfromtimestamp(trial_start_unix)
                        if trial_end_unix:
                            trial_end = datetime.utcfromtimestamp(trial_end_unix)
                    except Exception as sub_exc:
                        print(f"Failed to create trial auto-renew subscription: {sub_exc}")
                else:
                    print("Missing customer for trial auto-renew subscription setup.")

                updates = {
                    "stripeCustomerId": customer_id,
                    "stripeSubscriptionId": subscription_id,
                    "plan": plan_key,
                    "subscriptionStatus": subscription_status,
                    "trialStartsAt": trial_start,
                    "trialEndsAt": trial_end,
                    "trialUsed": True,
                    "trialAutoRenewConsent": True,
                    "trialAutoRenewConsentAt": now,
                    "trialAutoRenewPlan": plan_key,
                }
                _update_user_by_email_or_id(user_id, email, updates)
                return jsonify({'received': True})

            # Lifetime membership purchase (mode=payment)
            if purpose == "lifetime_purchase":
                customer_id = session.get("customer")
                email = session.get("customer_details", {}).get("email") or session.get("customer_email")
                user_id = session.get("client_reference_id") or metadata.get("userId")

                sold_count = users_collection.count_documents({"plan": "lifetime"})
                if sold_count >= LIFETIME_MEMBERSHIP_LIMIT:
                    # Do not grant access if sold out; manual resolution/refund may be needed.
                    return jsonify({'received': True})

                updates = {
                    "stripeCustomerId": customer_id,
                    "subscriptionStatus": "active",
                    "plan": "lifetime",
                    "lifetimePurchasedAt": now,
                    "updatedAt": now,
                }
                _update_user_by_email_or_id(user_id, email, updates)
                return jsonify({'received': True})

            subscription_id = session.get("subscription")
            customer_id = session.get("customer")
            email = session.get("customer_details", {}).get("email") or session.get("customer_email")
            user_id = session.get("client_reference_id")

            trial_start = None
            trial_end = None
            subscription_status = None
            plan_key = None

            if subscription_id:
                sub = stripe.Subscription.retrieve(subscription_id)
                subscription_status = sub.get("status")
                trial_start_unix = sub.get("trial_start")
                trial_end_unix = sub.get("trial_end")
                if trial_start_unix:
                    trial_start = datetime.utcfromtimestamp(trial_start_unix)
                if trial_end_unix:
                    trial_end = datetime.utcfromtimestamp(trial_end_unix)
                plan_key = (sub.get("metadata") or {}).get("plan")

            updates = {
                "stripeCustomerId": customer_id,
                "stripeSubscriptionId": subscription_id,
                "plan": plan_key,
                "subscriptionStatus": subscription_status or "active",
            }

            # Mark trial as used if a trial was granted (or if it was ever started).
            if trial_end:
                updates["trialStartsAt"] = trial_start or now
                updates["trialEndsAt"] = trial_end
                updates["trialUsed"] = True
                # If Stripe says trialing, keep it; otherwise it might already be active.
                if updates["subscriptionStatus"] == "trialing":
                    pass
            else:
                # No trial on this checkout (e.g., user already used it)
                updates["trialUsed"] = True if trial_already_used(get_user_by_id(user_id) if user_id else None) else bool(
                    updates.get("trialUsed")
                )

            _update_user_by_email_or_id(user_id, email, updates)

        elif event_type in ("customer.subscription.updated", "customer.subscription.deleted", "customer.subscription.created"):
            sub = data_object
            customer_id = sub.get("customer")
            subscription_id = sub.get("id")
            status = sub.get("status")
            trial_start_unix = sub.get("trial_start")
            trial_end_unix = sub.get("trial_end")
            plan_key = (sub.get("metadata") or {}).get("plan")

            updates = {
                "stripeCustomerId": customer_id,
                "stripeSubscriptionId": subscription_id,
                "subscriptionStatus": status,
                "plan": plan_key,
            }

            if trial_start_unix:
                updates["trialStartsAt"] = datetime.utcfromtimestamp(trial_start_unix)
            if trial_end_unix:
                updates["trialEndsAt"] = datetime.utcfromtimestamp(trial_end_unix)
                updates["trialUsed"] = True

            users_collection.update_one(
                {"stripeCustomerId": customer_id},
                {"$set": {**updates, "updatedAt": now}},
            )

    except Exception as exc:
        print(f"Stripe webhook handler error ({event_type}): {exc}")
        return jsonify({'error': 'Webhook handler error'}), 500

    return jsonify({'received': True})


@app.route('/api/auth/login', methods=['POST'])
def login():
    payload = request.get_json() or {}
    identifier = payload.get('email') or payload.get('username')
    password = payload.get('password')

    if not identifier or not password:
        return jsonify({'error': 'Email/username and password are required.'}), 400

    email = normalize_email(identifier) if '@' in str(identifier) else None

    if email:
        query = {'email': email}
    else:
        query = {'username': identifier}

    user_doc = users_collection.find_one(query)
    if not user_doc or 'passwordHash' not in user_doc:
        return jsonify({'error': 'Invalid credentials.'}), 401

    stored_hash = user_doc['passwordHash']
    if isinstance(stored_hash, bytes):
        stored_hash = stored_hash.decode('utf-8')

    if not bcrypt.checkpw(password.encode('utf-8'), stored_hash.encode('utf-8')):
        return jsonify({'error': 'Invalid email or password.'}), 401

    role = determine_role(user_doc)
    updates = {'updatedAt': datetime.utcnow()}
    if user_doc.get('role') != role:
        updates['role'] = role
    user_doc['role'] = role

    users_collection.update_one(
        {'_id': user_doc['_id']},
        {'$set': updates},
    )

    tokens = generate_tokens(user_doc)

    return jsonify({
        'user': serialize_user(user_doc),
        **tokens,
    })


@app.route('/api/auth/me', methods=['GET'])
@jwt_required()
def auth_me():
    user_doc = get_current_user()
    if not user_doc:
        return jsonify({'error': 'User not found.'}), 404
    return jsonify({'user': serialize_user(user_doc)})


@app.route('/api/auth/refresh-token', methods=['POST'])
@jwt_required(refresh=True)
def refresh_token():
    user_doc = get_current_user()
    if not user_doc:
        return jsonify({'error': 'User not found.'}), 404

    additional_claims = {
        'email': user_doc.get('email'),
        'subscriptionStatus': user_doc.get('subscriptionStatus', 'trialing'),
    }
    access_token = create_access_token(identity=str(user_doc['_id']), additional_claims=additional_claims)

    return jsonify({'accessToken': access_token})


@app.route('/api/auth/forgot-password', methods=['POST'])
def forgot_password():
    payload = request.get_json() or {}
    email = normalize_email(payload.get('email'))

    if not email or '@' not in email:
        return jsonify({'error': 'A valid email is required.'}), 400

    # Always return a generic success response to avoid account enumeration.
    response_body = {'success': True, 'message': PASSWORD_RESET_GENERIC_MESSAGE}

    user_doc = users_collection.find_one({'email': email})
    if not user_doc or 'passwordHash' not in user_doc:
        return jsonify(response_body)

    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_password_reset_token(raw_token)
    now = datetime.utcnow()
    expires_at = now + PASSWORD_RESET_TOKEN_TTL

    users_collection.update_one(
        {'_id': user_doc['_id']},
        {
            '$set': {
                'passwordResetTokenHash': token_hash,
                'passwordResetExpiresAt': expires_at,
                'passwordResetRequestedAt': now,
                'updatedAt': now,
            }
        },
    )

    reset_url = f"{FRONTEND_URL}/reset-password?token={raw_token}"
    email_ok = send_password_reset_email(
        to_email=email,
        reset_url=reset_url,
        name=user_doc.get('name') or '',
    )
    if not email_ok:
        clear_password_reset_fields(user_doc['_id'])
        return jsonify({
            'error': 'Unable to send reset email right now. Please try again later.',
        }), 503

    return jsonify(response_body)


@app.route('/api/auth/reset-password', methods=['POST'])
def reset_password():
    payload = request.get_json() or {}
    token = (payload.get('token') or '').strip()
    new_password = payload.get('password') or ''

    if not token:
        return jsonify({'error': 'Reset token is required.'}), 400
    if not isinstance(new_password, str) or len(new_password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters.'}), 400

    token_hash = hash_password_reset_token(token)
    now = datetime.utcnow()
    user_doc = users_collection.find_one({
        'passwordResetTokenHash': token_hash,
        'passwordResetExpiresAt': {'$gt': now},
    })

    if not user_doc:
        return jsonify({'error': 'This reset link is invalid or has expired.'}), 400

    password_hash = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    users_collection.update_one(
        {'_id': user_doc['_id']},
        {
            '$set': {
                'passwordHash': password_hash,
                'updatedAt': now,
            },
            '$unset': {
                'passwordResetTokenHash': '',
                'passwordResetExpiresAt': '',
                'passwordResetRequestedAt': '',
            },
        },
    )

    return jsonify({
        'success': True,
        'message': 'Password updated. You can sign in with your new password.',
    })


@app.route('/api/contact', methods=['POST'])
def submit_contact():
    payload = request.get_json() or {}
    name = (payload.get('name') or '').strip()
    email = (payload.get('email') or '').strip()
    message = (payload.get('message') or '').strip()
    send_copy = bool(payload.get('sendCopy'))
    honeypot = (payload.get('honeypot') or '').strip()

    if honeypot:
        return jsonify({'success': False, 'message': 'Spam detected.'}), 400

    if not name or not email or not message:
        return jsonify({'success': False, 'message': 'All fields are required.'}), 400

    log_submission_to_file(name, email, message)

    submission_doc = {
        'name': name,
        'email': email,
        'message': message,
        'sendCopy': send_copy,
        'createdAt': datetime.utcnow(),
        'date': datetime.utcnow(),
    }

    saved = False
    try:
        submissions_collection.insert_one(submission_doc)
        saved = True
    except Exception as exc:
        print(f"Failed to persist contact submission: {exc}")

    email_ok, email_error = send_contact_email(
        name, email, message, send_copy=send_copy
    )

    if email_ok:
        return jsonify({'success': True, 'saved': saved, 'emailed': True})

    if email_error == 'email_not_configured':
        message_out = (
            'Your message was saved, but email is not configured on the server '
            '(missing EMAIL_USER/EMAIL_PASS). Please call or try again later.'
        )
    elif email_error == 'smtp_auth_failed':
        message_out = (
            'Your message was saved, but Gmail rejected the sender login. '
            'EMAIL_USER must be a Google account with an App Password '
            '(fernando.davila@civispec.com only works if it is Google Workspace). '
            'Please call 438-824-7573 if urgent.'
        )
    else:
        message_out = (
            'Your message was saved, but the notification email could not be sent. '
            'Please call 438-824-7573 if urgent.'
        )

    # 202 = accepted/saved, but delivery incomplete — frontend should show this clearly.
    return jsonify({
        'success': False,
        'saved': saved,
        'emailed': False,
        'code': email_error or 'email_send_failed',
        'message': message_out,
    }), 202


@app.route('/api/contact', methods=['GET'])
@jwt_required()
def list_contact_submissions():
    user_doc = get_current_user()
    if not user_doc or determine_role(user_doc) != 'admin':
        return jsonify({'error': 'Forbidden'}), 403

    try:
        cursor = submissions_collection.find().sort([('date', -1), ('createdAt', -1)])
        submissions = [s for s in (serialize_submission(doc) for doc in cursor) if s]
        return jsonify(submissions)
    except Exception as exc:
        print(f"Failed to fetch submissions: {exc}")
        return jsonify({'error': 'Failed to fetch submissions'}), 500


def duration_to_minutes(duration_str):
    if not isinstance(duration_str, str):
        return None
    duration_str = duration_str.lower().strip()
    if 'min' in duration_str:
        return int(duration_str.replace('min', '').strip())
    elif 'h' in duration_str:
        return int(float(duration_str.replace('h', '').strip()) * 60)
    return None

def haversine(lat1, lon1, lat2, lon2):
    R = 6371
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def _norm_name_tokens(station):
    """
    Extracts tokens from station name for loose matching against IDF keys.
    """
    raw = station.get("normalizedName") or station.get("name") or ""
    raw = str(raw).lower()
    # keep alphanumerics, turn separators into spaces
    raw = re.sub(r"[^a-z0-9]+", " ", raw).strip()
    tokens = [t for t in raw.split() if len(t) >= 4]  # ignore very short tokens
    return tokens


def _idf_key_seems_to_match_station(station, idf_key: str) -> bool:
    """
    Heuristic: does the IDF key string contain at least one meaningful token
    from the station name? This helps avoid mismatches where a stationId points
    to an IDF file for a different station.
    """
    if not idf_key:
        return False
    key = str(idf_key).lower()
    tokens = _norm_name_tokens(station)
    if not tokens:
        return False
    return any(t in key for t in tokens)


PROVINCE_NAME_TO_CODE = {
    "ALBERTA": "AB",
    "BRITISH COLUMBIA": "BC",
    "COLOMBIE BRITANNIQUE": "BC",
    "MANITOBA": "MB",
    "NEW BRUNSWICK": "NB",
    "NOUVEAU BRUNSWICK": "NB",
    "NEWFOUNDLAND AND LABRADOR": "NL",
    "TERRE NEUVE ET LABRADOR": "NL",
    "NORTHWEST TERRITORIES": "NT",
    "TERRITOIRES DU NORD OUEST": "NT",
    "NUNAVUT": "NU",
    "ONTARIO": "ON",
    "PRINCE EDWARD ISLAND": "PE",
    "ILE DU PRINCE EDOUARD": "PE",
    "QUEBEC": "QC",
    "QUÉBEC": "QC",
    "SASKATCHEWAN": "SK",
    "YUKON": "YT",
    "YUKON TERRITORY": "YT",
}


def _province_code_from_name(name):
    cleaned = (name or "").strip().upper()
    if not cleaned:
        return ""
    cleaned = cleaned.replace(".", " ")
    cleaned = cleaned.replace("-", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return PROVINCE_NAME_TO_CODE.get(cleaned, "")


def _station_matches_province(station, requested_province_code: str) -> bool:
    station_code = (station.get("provinceCode") or "").strip().upper()
    province_name_code = _province_code_from_name(station.get("provinceNameEng"))
    if not province_name_code:
        province_name_code = _province_code_from_name(station.get("provinceNameFre"))

    # If code and name disagree in source metadata, trust the full province name.
    if station_code and province_name_code and station_code != province_name_code:
        return province_name_code == requested_province_code

    if province_name_code:
        return province_name_code == requested_province_code

    return station_code == requested_province_code


def _normalize_country(country_value):
    country = (country_value or "CA").strip().upper()
    if not country:
        return "CA"
    return country


@app.route('/api/stations', methods=['GET'])
def get_stations():
    return jsonify(STATIONS_DATA)

@app.route('/api/nearest-station', methods=['GET'])
def nearest_station():
    try:
        lat = float(request.args.get('lat'))
        lon = float(request.args.get('lon'))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid latitude or longitude."}), 400

    # Optional province filter (helps avoid cross-province duplicates in merged datasets)
    province = (request.args.get("province") or "").strip().upper()

    if not isinstance(STATIONS_DATA, list) or not STATIONS_DATA:
        return jsonify({"error": "Stations data not available."}), 500

    candidates = STATIONS_DATA
    if province:
        candidates = [s for s in STATIONS_DATA if _station_matches_province(s, province)]
        if not candidates:
            candidates = STATIONS_DATA

    closest_station = None
    min_distance = float('inf')
    best_quality = 10  # lower is better
    QUALITY_TIE_DISTANCE_KM = 25.0

    for station in candidates:
        station_lat = station.get('lat')
        station_lon = station.get('lon')

        if station_lat is not None and station_lon is not None:
            try:
                station_lat = float(station_lat)
                station_lon = float(station_lon)
                distance = haversine(lat, lon, station_lat, station_lon)

                # Prefer stations whose stationId maps to an IDF key that matches the station name
                candidate_id = station.get("stationId")
                idf_key = IDF_KEY_MAPPING.get(str(candidate_id)) if candidate_id else None
                if candidate_id and idf_key and _idf_key_seems_to_match_station(station, idf_key):
                    quality = 0
                elif candidate_id and idf_key:
                    quality = 1
                else:
                    quality = 2

                # Distance-first selection avoids extreme mismatches (e.g., 1000+ km away).
                # Only use quality as a tiebreaker among nearby candidates.
                if closest_station is None:
                    best_quality = quality
                    min_distance = distance
                    closest_station = station
                    continue

                if distance < min_distance:
                    best_quality = quality
                    min_distance = distance
                    closest_station = station
                    continue

                if abs(distance - min_distance) <= QUALITY_TIE_DISTANCE_KM:
                    if quality < best_quality or (quality == best_quality and distance < min_distance):
                        best_quality = quality
                        min_distance = distance
                        closest_station = station

            except (ValueError, TypeError):
                continue

    if closest_station:
        station_with_distance = dict(closest_station)
        if min_distance != float('inf'):
            station_with_distance['distance_km'] = round(min_distance, 2)
        return jsonify(station_with_distance)
    else:
        return jsonify({"error": "No stations with valid lat/lon found."}), 404

@app.route('/api/idf/curves', methods=['GET'])
@jwt_required()
def idf_curves():
    user_doc = get_current_user()
    if not user_doc:
        return jsonify({'error': 'Authentication required.'}), 401

    if not user_has_active_access(user_doc):
        return idf_access_denied_response(user_doc)

    try:
        stationId = request.args.get('stationId')
        print(f"Received request for station ID: {stationId}")
        if not stationId:
            return jsonify({"error": "Missing 'stationId' parameter"}), 400

        idf_key = IDF_KEY_MAPPING.get(stationId)
        fallback_meta = None
        effective_station_id = stationId
        
        if not idf_key or idf_key not in IDF_DATA:
            print(f"IDF data not found for station ID: {stationId}. Attempting fallback.")
            fallback = find_nearest_station_with_idf(stationId)
            if fallback:
                fallback_station = fallback['station']
                idf_key = fallback['idf_key']
                fallback_meta = {
                    'requestedStationId': stationId,
                    'requestedStationName': STATION_LOOKUP.get(stationId, {}).get('name'),
                    'usedStationId': fallback_station.get('stationId'),
                    'usedStationName': fallback_station.get('name'),
                    'distanceKm': round(fallback['distance_km'], 2)
                }
                if fallback_station.get("stationId"):
                    effective_station_id = str(fallback_station.get("stationId"))
                print(f"Fallback succeeded: using station {fallback_meta['usedStationId']} ({fallback_meta['usedStationName']}) at {fallback_meta['distanceKm']} km.")
            else:
                print(f"IDF fallback failed for station ID: {stationId}")
                return jsonify({"error": "IDF data not found for this station or nearby stations."}), 404
        
        idf_station_data = IDF_DATA.get(idf_key, [])

        processed_data = []
        
        for entry in idf_station_data:
            duration_str = entry.get('duration')
            duration_in_minutes = duration_to_minutes(duration_str)

            if duration_in_minutes is not None:
                data_point = {
                    'duration': duration_in_minutes
                }
                for rp in ['2', '5', '10', '25', '50', '100']:
                    intensity = entry.get(rp)
                    if intensity is not None:
                        try:
                            data_point[rp] = float(intensity)
                        except (ValueError, TypeError):
                            continue
                
                if len(data_point) > 1:
                    processed_data.append(data_point)

        processed_data.sort(key=lambda x: x['duration'])
        
        # Optional climate-change adjustment
        climate = (request.args.get("climate") or "").strip().lower()
        climate_mode = (request.args.get("climateMode") or "factor").strip().lower()
        climate_meta = None

        if climate in ("qc18", "qc_18", "quebec18"):
            # Québec guidance: +18% uplift (applied to intensities)
            station_meta = STATION_LOOKUP.get(stationId) or {}
            prov = (station_meta.get("provinceCode") or "").strip().upper()
            if prov == "QC":
                applied_count = 0
                for point in processed_data:
                    for rp, val in list(point.items()):
                        if rp == "duration":
                            continue
                        if isinstance(val, (int, float)) and math.isfinite(val):
                            point[rp] = float(val) * 1.18
                            applied_count += 1
                climate_meta = {
                    "requested": climate,
                    "applied": True if applied_count > 0 else False,
                    "mode": "factor",
                    "factor": 1.18,
                    "scope": "QC only",
                    "note": "QC climate-change uplift (+18%) applied to intensities.",
                }
            else:
                climate_meta = {
                    "requested": climate,
                    "applied": False,
                    "reason": f"Station province is {prov or 'unknown'}; qc18 applies only to QC stations.",
                }

        elif climate in ("cc_2050_high", "idf_cc_2050_high", "cmip6_2050_ssp585"):
            station_id_str = str(effective_station_id)
            idf_cc_path = None
            # Prefer compact precomputed factors if available (fast + small)
            factors_path = _idf_cc_factors_index().get(station_id_str)
            if factors_path:
                factors_doc = _load_idf_cc_factors(factors_path) or {}
                factors = factors_doc.get("factors") or {}
                applied_count = 0
                for point in processed_data:
                    dur = point.get("duration")
                    if not isinstance(dur, int):
                        continue
                    row = factors.get(str(dur)) or factors.get(dur) or {}
                    for rp, val in list(point.items()):
                        if rp == "duration":
                            continue
                        f = row.get(str(rp))
                        if isinstance(val, (int, float)) and math.isfinite(val) and isinstance(f, (int, float)) and f > 0:
                            point[rp] = float(val) * float(f)
                            applied_count += 1
                climate_meta = {
                    "requested": climate,
                    "applied": True if applied_count > 0 else False,
                    "mode": "factor",
                    "scenario": "SSP5-8.5",
                    "stationId": factors_doc.get("stationId") or station_id_str,
                    "initialYear": factors_doc.get("initialYear"),
                    "finalYear": factors_doc.get("finalYear"),
                    "source": "idf_cc_factors_json",
                    "note": "Applied precomputed SSP5-8.5 factors (future/historical).",
                }
            else:
                idf_cc_path = _idf_cc_index().get(station_id_str)
            if idf_cc_path:
                export = _load_idf_cc_export(idf_cc_path)
                if export:
                    scenario = "ssp585"
                    future_tables = export.get("scenarios", {}).get(scenario) or []
                    baseline = export.get("baseline") or {}
                    future_median = _idf_cc_ensemble_median(future_tables) or {}

                    applied_count = 0
                    for point in processed_data:
                        dur = point.get("duration")
                        if not isinstance(dur, int):
                            continue
                        base_row = baseline.get(dur) or {}
                        fut_row = future_median.get(dur) or {}
                        for rp, val in list(point.items()):
                            if rp == "duration":
                                continue
                            if not isinstance(val, (int, float)) or not math.isfinite(val):
                                continue
                            # Only apply where we have matching baseline+future values
                            b = base_row.get(str(rp))
                            f = fut_row.get(str(rp))
                            if not isinstance(b, (int, float)) or not isinstance(f, (int, float)) or b <= 0:
                                continue
                            if climate_mode == "override":
                                point[rp] = float(f)
                            else:
                                factor = float(f) / float(b)
                                point[rp] = float(val) * factor
                            applied_count += 1

                    climate_meta = {
                        "requested": climate,
                        "applied": True if applied_count > 0 else False,
                        "mode": climate_mode,
                        "scenario": "SSP5-8.5",
                        "finalYear": export.get("finalYear"),
                        "stationId": export.get("stationId"),
                        "modelsUsed": export.get("modelsPerScenario", {}).get(scenario, 0),
                        "note": "IDF_CC v8 export; ensemble-median SSP5-8.5 vs station baseline used to adjust returned values.",
                    }
            else:
                # Last resort: apply climate factors from nearest station that has them.
                nearest_cc = find_nearest_station_with_idf_cc(station_id_str)
                if nearest_cc:
                    used_station = nearest_cc.get("station") or {}
                    used_id = str(used_station.get("stationId") or "")
                    used_source = nearest_cc.get("source")
                    used_distance = nearest_cc.get("distance_km")

                    if used_source == "idf_cc_factors_json":
                        used_factors_path = _idf_cc_factors_index().get(used_id)
                        factors_doc = _load_idf_cc_factors(used_factors_path) if used_factors_path else None
                        factors = (factors_doc or {}).get("factors") or {}
                        applied_count = 0
                        for point in processed_data:
                            dur = point.get("duration")
                            if not isinstance(dur, int):
                                continue
                            row = factors.get(str(dur)) or factors.get(dur) or {}
                            for rp, val in list(point.items()):
                                if rp == "duration":
                                    continue
                                f = row.get(str(rp))
                                if isinstance(val, (int, float)) and math.isfinite(val) and isinstance(f, (int, float)) and f > 0:
                                    point[rp] = float(val) * float(f)
                                    applied_count += 1
                        climate_meta = {
                            "requested": climate,
                            "applied": True if applied_count > 0 else False,
                            "mode": "factor",
                            "scenario": "SSP5-8.5",
                            "source": "nearest_idf_cc_factors_json",
                            "usedClimateStationId": used_id,
                            "usedClimateStationName": used_station.get("name"),
                            "usedClimateDistanceKm": round(float(used_distance), 2) if used_distance is not None else None,
                            "note": "Applied climate factors from nearest station with IDF_CC factors.",
                        }
                    else:
                        climate_meta = {
                            "requested": climate,
                            "applied": False,
                            "reason": "Nearest station has only export CSV; add factors JSONs (recommended) or provide export under server/data/idf_cc.",
                            "source": "nearest_idf_cc_export_csv",
                            "usedClimateStationId": used_id,
                            "usedClimateStationName": used_station.get("name"),
                            "usedClimateDistanceKm": round(float(used_distance), 2) if used_distance is not None else None,
                        }
                else:
                    climate_meta = {
                        "requested": climate,
                        "applied": False,
                        "reason": "No IDF_CC export/factors found for this stationId (or nearby stations) on server.",
                    }

        response_payload = {"data": processed_data}
        if fallback_meta:
            response_payload['fallback'] = fallback_meta
        if climate_meta:
            response_payload["climate"] = climate_meta
        return jsonify(response_payload)

    except Exception as e:
        print(f"An unexpected error occurred in idf_curves: {e}")
        return jsonify({"error": "An unexpected error occurred."}), 500


@app.route('/api/v2/idf/curves', methods=['GET'])
@jwt_required()
def idf_curves_v2():
    country = _normalize_country(request.args.get("country"))

    if country == "CA":
        return idf_curves()

    if country == "US":
        user_doc = get_current_user()
        if not user_doc:
            return jsonify({'error': 'Authentication required.'}), 401
        if not user_has_active_access(user_doc):
            return idf_access_denied_response(user_doc)
        payload, status_code = get_us_idf_curves(
            lat=request.args.get("lat"),
            lon=request.args.get("lon"),
            station_id=request.args.get("stationId"),
            location_query=request.args.get("q"),
            return_periods=request.args.get("returnPeriods"),
            durations_minutes=request.args.get("durations"),
            data_type=request.args.get("dataType"),
            series=request.args.get("series"),
            estimate=request.args.get("estimate"),
        )
        return jsonify(payload), status_code

    return jsonify({
        "error": "Unsupported country. Use CA or US.",
        "code": "invalid_country",
        "country": country,
    }), 400

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
    #app.run(debug=True, port=5000)