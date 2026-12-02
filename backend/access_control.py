"""
GlossIQ users, roles, role requests, the sign-in activity log, admin emails and saved
integration credentials.

Roles
  Admin        full access, can assign any role to anyone
  Member       can do everything in the glossary (approve, reject, suggest, edit) but cannot
               manage users and cannot see the activity log
  Contributor  read only (the role every new registration gets)

Every admin can see the activity log (who signed in and out, and when) and assign roles.

Everything is kept in JSON files next to this module (git-ignored where it holds secrets).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import threading
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import requests

ROLE_ADMIN, ROLE_MEMBER, ROLE_CONTRIBUTOR = "Admin", "Member", "Contributor"
DEFAULT_ROLE = ROLE_CONTRIBUTOR
_PERM_KEYS = ("can_read", "can_approve", "can_reject", "can_suggest", "can_edit_glossary", "can_manage_rbac")
ROLES = {
    ROLE_ADMIN:       dict.fromkeys(_PERM_KEYS, True),
    ROLE_MEMBER:      {**dict.fromkeys(_PERM_KEYS, True), "can_manage_rbac": False},
    ROLE_CONTRIBUTOR: {**dict.fromkeys(_PERM_KEYS, False), "can_read": True},
}
ROLE_HELP = {
    ROLE_ADMIN: "Full access, including user and role management.",
    ROLE_MEMBER: "Can read, suggest, approve, reject and edit the glossary. No user management.",
    ROLE_CONTRIBUTOR: "Read-only access.",
}
# Roles from earlier versions of GlossIQ
_LEGACY = {"Administrator": ROLE_ADMIN, "Developer": ROLE_MEMBER, "Reader": ROLE_CONTRIBUTOR}

_DIR = os.path.dirname(os.path.abspath(__file__))
REQUESTS_PATH = os.path.join(_DIR, "role_requests.json")
ACTIVITY_PATH = os.path.join(_DIR, "activity_log.json")
INTEGRATIONS_PATH = os.path.join(_DIR, "saved_integrations.json")
_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def norm(email):
    return (email or "").strip().lower()


# ── Roles ──────────────────────────────────────────────────────────────────────────────────────
def apply_role(record, role):
    """Set a user's role and that role's permissions."""
    record["role"] = role
    record.update(ROLES[role])
    return record


def migrate(users, roles):
    """Bring a loaded RBAC store to the three roles. Returns (users, roles, changed)."""
    changed = roles != ROLES
    roles = {k: dict(v) for k, v in ROLES.items()}
    for key, rec in users.items():
        role = _LEGACY.get(rec.get("role"), rec.get("role"))
        if role not in ROLES:
            role = DEFAULT_ROLE
        if rec.get("role") != role or any(rec.get(k) != v for k, v in ROLES[role].items()):
            apply_role(rec, role)
            changed = True
        rec.setdefault("email", key)
    return users, roles, changed


# ── Passwords ──────────────────────────────────────────────────────────────────────────────────
_ITER = 200_000


def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITER)
    return f"pbkdf2${_ITER}${salt.hex()}${dk.hex()}"


def check_password(record, password):
    """True if `password` matches. Older records kept the password as plain text."""
    stored = (record or {}).get("password")
    if not stored or not password:
        return False
    if stored.startswith("pbkdf2$"):
        _, it, salt, dk = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(got, dk)
    return hmac.compare_digest(stored, password)


def needs_rehash(record):
    return bool(record.get("password")) and not record["password"].startswith("pbkdf2$")


def new_user(name, email, password=None, auth="password"):
    return apply_role({"name": name.strip() or norm(email), "email": norm(email),
                       "password": hash_password(password) if password else None,
                       "auth": auth, "created_at": _now()}, DEFAULT_ROLE)


# ── Role requests ─────────────────────────────────────────────────────────────────────────────
def list_requests(status=None):
    rows = _read(REQUESTS_PATH, [])
    return [r for r in rows if status is None or r["status"] == status]


def pending_request_for(email):
    return next((r for r in list_requests("PENDING") if r["email"] == norm(email)), None)


def create_request(email, name, current_role, requested_role, reason):
    with _lock:
        rows = _read(REQUESTS_PATH, [])
        req = {"id": uuid.uuid4().hex[:12], "email": norm(email), "name": name, "current_role": current_role,
               "requested_role": requested_role, "reason": reason.strip(), "status": "PENDING",
               "created_at": _now(), "decided_by": None, "decided_at": None}
        rows.append(req)
        _write(REQUESTS_PATH, rows)
    return req


def decide_request(req_id, approve, admin_email):
    with _lock:
        rows = _read(REQUESTS_PATH, [])
        req = next((r for r in rows if r["id"] == req_id and r["status"] == "PENDING"), None)
        if req:
            req.update(status="APPROVED" if approve else "REJECTED", decided_by=norm(admin_email), decided_at=_now())
            _write(REQUESTS_PATH, rows)
    return req


# ── Activity log (sign-in / sign-out) ─────────────────────────────────────────────────────────
IDLE_MINUTES = 30   # a session with no activity for this long counts as ended at its last activity


def start_session(email, name, method, project=""):
    sid = uuid.uuid4().hex
    with _lock:
        rows = _read(ACTIVITY_PATH, [])
        rows.append({"id": sid, "email": norm(email), "name": name, "method": method, "project": project,
                     "signed_in": _now(), "last_seen": _now(), "signed_out": None, "ended_by": None})
        _write(ACTIVITY_PATH, rows[-5000:])
    return sid


def touch_session(sid):
    """Record activity, at most once a minute per session."""
    if not sid:
        return
    with _lock:
        rows = _read(ACTIVITY_PATH, [])
        row = next((r for r in reversed(rows) if r["id"] == sid), None)
        if not row or row["signed_out"]:
            return
        if datetime.fromisoformat(_now()) - datetime.fromisoformat(row["last_seen"]) >= timedelta(minutes=1):
            row["last_seen"] = _now()
            _write(ACTIVITY_PATH, rows)


def resume_session(sid):
    """True if `sid` is still an open, recent session (e.g. after a page refresh); it is touched."""
    if not sid:
        return False
    row = next((r for r in reversed(_read(ACTIVITY_PATH, [])) if r["id"] == sid), None)
    if not row or row["signed_out"] or \
            datetime.now(timezone.utc) - datetime.fromisoformat(row["last_seen"]) > timedelta(minutes=IDLE_MINUTES):
        return False
    touch_session(sid)
    return True


def end_session(sid):
    if not sid:
        return
    with _lock:
        rows = _read(ACTIVITY_PATH, [])
        row = next((r for r in reversed(rows) if r["id"] == sid), None)
        if row and not row["signed_out"]:
            row["signed_out"] = row["last_seen"] = _now()
            row["ended_by"] = "Signed out"
            _write(ACTIVITY_PATH, rows)


def list_sessions():
    """Newest first, each with an `out` time and a `state` (Active / Signed out / Timed out)."""
    now = datetime.now(timezone.utc)
    out = []
    for r in reversed(_read(ACTIVITY_PATH, [])):
        r = dict(r)
        if r["signed_out"]:
            r["out"], r["state"] = r["signed_out"], "Signed out"
        elif now - datetime.fromisoformat(r["last_seen"]) > timedelta(minutes=IDLE_MINUTES):
            r["out"], r["state"] = r["last_seen"], "Timed out"
        else:
            r["out"], r["state"] = None, "Active"
        out.append(r)
    return out


# ── Email to admins ───────────────────────────────────────────────────────────────────────────
def send_email(to_list, subject, body, settings, graph_app=None):
    """Send by SMTP if configured, else by Microsoft Graph sendMail with the app registration.
    Returns (ok, message). Never raises."""
    to_list = [t for t in dict.fromkeys(to_list) if t]
    if not to_list:
        return False, "No recipients"
    settings = dict(settings or {})
    # also accept the key names the rejection emails use (sender_email / sender_password)
    if settings.get("sender_email"):
        settings.setdefault("sender", settings["sender_email"])
        settings.setdefault("smtp_user", settings["sender_email"])
    if settings.get("sender_password"):
        settings.setdefault("smtp_password", settings["sender_password"])
    sender = settings.get("sender")
    if not sender:
        return False, "No sender address set in [email] sender"
    smtp_error = None
    if settings.get("smtp_host"):
        try:
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = sender, ", ".join(to_list), subject
            msg.set_content(body)
            with smtplib.SMTP(settings["smtp_host"], int(settings.get("smtp_port", 587)), timeout=20) as s:
                s.starttls()
                if settings.get("smtp_user"):
                    s.login(settings["smtp_user"], settings.get("smtp_password", ""))
                s.send_message(msg)
            return True, f"Emailed {', '.join(to_list)}"
        except Exception as e:
            smtp_error = f"SMTP failed: {e}"   # try Microsoft Graph next, if it is set up
    if graph_app and graph_app.get("client_id") and graph_app.get("client_secret") and graph_app.get("tenant_id"):
        try:
            tok = requests.post(
                f"https://login.microsoftonline.com/{graph_app['tenant_id']}/oauth2/v2.0/token",
                data={"grant_type": "client_credentials", "client_id": graph_app["client_id"],
                      "client_secret": graph_app["client_secret"], "scope": "https://graph.microsoft.com/.default"},
                timeout=20).json().get("access_token")
            if not tok:
                return False, "Could not get a Microsoft Graph token"
            r = requests.post(
                f"https://graph.microsoft.com/v1.0/users/{requests.utils.quote(sender)}/sendMail",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": {"subject": subject, "body": {"contentType": "Text", "content": body},
                                  "toRecipients": [{"emailAddress": {"address": t}} for t in to_list]},
                      "saveToSentItems": False},
                timeout=20)
            if r.status_code == 202:
                return True, f"Emailed {', '.join(to_list)}"
            return False, ((smtp_error + ". ") if smtp_error else "") +                 f"Graph sendMail refused ({r.status_code}): the app needs the Mail.Send application permission"
        except Exception as e:
            return False, f"Email failed: {e}"
    return False, smtp_error or "Email is not set up (no SMTP or Microsoft app settings)"


# ── Saved integration credentials, per user, encrypted with the server key ─────────────────────
def save_integration(user, name, creds, seal):
    with _lock:
        data = _read(INTEGRATIONS_PATH, {})
        data.setdefault(norm(user), {})[name] = {"sealed": seal(creds), "saved_at": _now()}
        _write(INTEGRATIONS_PATH, data)


def load_integrations(user, unseal):
    """{connector name: creds} saved by this user (entries that no longer decrypt are skipped)."""
    out = {}
    for name, rec in _read(INTEGRATIONS_PATH, {}).get(norm(user), {}).items():
        creds = unseal(rec.get("sealed"))
        if creds:
            out[name] = creds
    return out


def forget_integration(user, name):
    with _lock:
        data = _read(INTEGRATIONS_PATH, {})
        if data.get(norm(user), {}).pop(name, None) is not None:
            _write(INTEGRATIONS_PATH, data)
