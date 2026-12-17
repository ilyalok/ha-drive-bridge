"""Google OAuth for a Desktop-app client, with PKCE and a loopback redirect.

The owner opens the sign-in link, approves on Google's page, and the browser is
sent to http://127.0.0.1:<port>/?code=... . Nothing listens on that address, so
the browser shows an error page; the owner copies that page's full address back
into the setup page. The code is exchanged here, on the Home Assistant server.

Secrets are kept only in SECRET_DIR (inside the app's private /data folder),
which Home Assistant's file tools cannot read. No function here returns a secret.
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse

import requests

import redact

SECRET_DIR = os.environ.get("DB_SECRET_DIR", "/data/secret")
CLIENT_FILE = os.path.join(SECRET_DIR, "client.json")
TOKEN_FILE = os.path.join(SECRET_DIR, "token.json")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SCOPE = "https://www.googleapis.com/auth/drive"
REDIRECT_URI = "http://127.0.0.1:8765/"

_lock = threading.Lock()
_pending = {}          # state -> code_verifier (only in memory)
_access = {"token": None, "expires": 0.0}


class AuthError(Exception):
    pass


def _write_private(path, data):
    os.makedirs(SECRET_DIR, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_client():
    data = _read(CLIENT_FILE)
    if data:
        redact.register(data.get("client_secret"))
    return data


def load_token():
    data = _read(TOKEN_FILE)
    if data:
        redact.register(data.get("refresh_token"))
    return data


def save_client(raw_json_text):
    """Accept the JSON file downloaded from Google Cloud (Desktop app client)."""
    try:
        data = json.loads(raw_json_text)
    except ValueError:
        raise AuthError("This is not valid JSON. Paste the whole downloaded file.")
    if not isinstance(data, dict):
        raise AuthError("This is not the Google client file.")
    if "web" in data:
        raise AuthError("This is a Web client. Create a 'Desktop app' client instead.")
    block = data.get("installed") or data
    cid, csecret = block.get("client_id"), block.get("client_secret")
    if not cid or not csecret:
        raise AuthError("client_id or client_secret is missing in this file.")
    redact.register(csecret)
    _write_private(CLIENT_FILE, {"client_id": cid, "client_secret": csecret})


def has_client():
    return load_client() is not None


def connected():
    tok = load_token()
    return bool(tok and tok.get("refresh_token"))


def start():
    """Return the Google sign-in URL. The PKCE verifier stays in memory only."""
    client = load_client()
    if not client:
        raise AuthError("Save the Google client file first (step 1).")
    verifier = secrets.token_urlsafe(64)
    redact.register(verifier)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    with _lock:
        _pending.clear()
        _pending[state] = (verifier, time.time())
    params = {
        "client_id": client["client_id"],
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def finish(pasted_url):
    """Exchange the code found in the address the owner pasted."""
    client = load_client()
    if not client:
        raise AuthError("Save the Google client file first (step 1).")
    query = urllib.parse.urlparse(pasted_url.strip()).query
    q = urllib.parse.parse_qs(query)
    if "error" in q:
        raise AuthError("Google returned an error: " + q["error"][0])
    code = (q.get("code") or [None])[0]
    state = (q.get("state") or [None])[0]
    if not code or not state:
        raise AuthError("No sign-in code found. Paste the full address from the error page.")
    redact.register(code)
    with _lock:
        item = _pending.pop(state, None)
    if not item:
        raise AuthError("This sign-in link is old or not from this page. Start again (step 2).")
    verifier, created = item
    if time.time() - created > 15 * 60:
        raise AuthError("The sign-in took longer than 15 minutes. Start again (step 2).")
    resp = requests.post(TOKEN_URL, data={
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "code": code,
        "code_verifier": verifier,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
    }, timeout=30)
    data = resp.json() if resp.content else {}
    if resp.status_code != 200 or "refresh_token" not in data:
        raise AuthError("Google did not accept the code: " +
                        str(data.get("error_description") or data.get("error") or resp.status_code))
    granted = data.get("scope", "")
    if SCOPE not in granted.split():
        raise AuthError("Drive access was not granted on Google's page. Start again and allow it.")
    redact.register(data["refresh_token"])
    redact.register(data.get("access_token"))
    _write_private(TOKEN_FILE, {"refresh_token": data["refresh_token"], "scope": granted,
                                "created": int(time.time())})
    with _lock:
        _access["token"] = data.get("access_token")
        _access["expires"] = time.time() + int(data.get("expires_in", 0)) - 60


def access_token():
    """Return a valid access token, refreshing it when needed."""
    with _lock:
        if _access["token"] and time.time() < _access["expires"]:
            return _access["token"]
    client, tok = load_client(), load_token()
    if not client or not tok:
        raise AuthError("Not connected to Google. Open the Drive Bridge page to connect.")
    resp = requests.post(TOKEN_URL, data={
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": tok["refresh_token"],
        "grant_type": "refresh_token",
    }, timeout=30)
    data = resp.json() if resp.content else {}
    if resp.status_code != 200 or "access_token" not in data:
        err = data.get("error", str(resp.status_code))
        if err == "invalid_grant":
            raise AuthError("Google access was revoked or expired. Reconnect on the Drive Bridge page.")
        raise AuthError("Could not refresh Google access: " + err)
    redact.register(data["access_token"])
    with _lock:
        _access["token"] = data["access_token"]
        _access["expires"] = time.time() + int(data.get("expires_in", 3600)) - 60
        return _access["token"]


def disconnect():
    """Revoke the token at Google and delete it here."""
    tok = load_token()
    if tok:
        try:
            requests.post(REVOKE_URL, data={"token": tok["refresh_token"]}, timeout=15)
        except requests.RequestException:
            pass
    try:
        os.remove(TOKEN_FILE)
    except FileNotFoundError:
        pass
    with _lock:
        _access["token"] = None
        _access["expires"] = 0.0
