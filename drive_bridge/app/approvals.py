"""Owner approval for deletions.

A request to move something to the trash never acts directly. It creates a
pending request; nothing is moved until the owner approves it on the app page
with an approval PIN that only the owner knows.

- The PIN is stored only as a salted hash in the app's private secret folder.
- Setting the first PIN is allowed once; changing it needs the current PIN.
- After 5 wrong PINs in a row, approvals are locked for 1 hour.
- After 10 wrong PINs in total (since the last correct PIN), approvals are
  locked until the app is restarted, and Home Assistant shows a notification.
- Requests expire after 24 hours. Rejecting a request needs no PIN.
- A forgotten PIN can only be reset by reinstalling the app, which also removes
  the Google connection (so the owner has to sign in to Google again).
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

import oauth

PIN_FILE = os.path.join(oauth.SECRET_DIR, "approval_pin.json")
PENDING_FILE = os.path.join(oauth.SECRET_DIR, "pending.json")
EXPIRE_SECONDS = 24 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 3600
MAX_TOTAL_FAILURES = 10
HARD_LOCK_MESSAGE = ("Too many wrong PINs. Approvals are locked until the app is restarted "
                     "(Settings > Apps > Drive Bridge > Restart).")

_lock = threading.Lock()
_failures = {"count": 0, "total": 0, "locked_until": 0.0, "hard_locked": False}
on_hard_lock = None  # set by the server: called once when the hard lock starts


class ApprovalError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()


def has_pin():
    return os.path.exists(PIN_FILE)


def _valid_pin(pin):
    if not isinstance(pin, str) or not pin.isdigit() or not 4 <= len(pin) <= 12:
        raise ApprovalError(400, "The PIN must be 4 to 12 digits.")


def set_pin(new_pin, current_pin=None):
    _valid_pin(new_pin)
    with _lock:
        if has_pin():
            _check_pin_locked(current_pin)
        salt = secrets.token_hex(16)
        oauth._write_private(PIN_FILE, {"salt": salt, "hash": _hash(new_pin, salt)})


def _check_pin_locked(pin):
    """Verify the PIN. Caller holds _lock."""
    now = time.time()
    if _failures["hard_locked"]:
        raise ApprovalError(423, HARD_LOCK_MESSAGE)
    if now < _failures["locked_until"]:
        raise ApprovalError(429, "Too many wrong PINs. Approvals are locked for an hour.")
    try:
        with open(PIN_FILE) as f:
            stored = json.load(f)
    except (OSError, ValueError):
        raise ApprovalError(403, "No approval PIN is set. Set one on the app page first.")
    if not isinstance(pin, str) or not hmac.compare_digest(_hash(pin, stored["salt"]), stored["hash"]):
        _failures["count"] += 1
        _failures["total"] += 1
        if _failures["total"] >= MAX_TOTAL_FAILURES:
            _failures["hard_locked"] = True
            if on_hard_lock:
                try:
                    on_hard_lock()
                except Exception:
                    pass
            raise ApprovalError(423, HARD_LOCK_MESSAGE)
        if _failures["count"] >= MAX_FAILURES:
            _failures["count"] = 0
            _failures["locked_until"] = now + LOCK_SECONDS
            raise ApprovalError(429, "Too many wrong PINs. Approvals are locked for an hour.")
        raise ApprovalError(403, "Wrong PIN.")
    _failures["count"] = 0
    _failures["total"] = 0


def hard_locked():
    return _failures["hard_locked"]


def _load():
    try:
        with open(PENDING_FILE) as f:
            items = json.load(f)
    except (OSError, ValueError):
        items = []
    now = time.time()
    return [i for i in items if now - i["requested"] < EXPIRE_SECONDS]


def _save(items):
    oauth._write_private(PENDING_FILE, items)


def request(item):
    """Store a pending deletion request. `item` describes the file (no content)."""
    with _lock:
        items = [i for i in _load() if i["file_id"] != item["file_id"]]
        req = dict(item, request_id=secrets.token_hex(6), requested=time.time())
        items.append(req)
        _save(items)
        return req


def pending():
    with _lock:
        items = _load()
        _save(items)
        return items


def take(request_id, pin):
    """Check the PIN and remove the request; return it so the caller can act."""
    with _lock:
        _check_pin_locked(pin)
        items = _load()
        match = [i for i in items if i["request_id"] == request_id]
        if not match:
            raise ApprovalError(404, "This request no longer exists (it may have expired).")
        _save([i for i in items if i["request_id"] != request_id])
        return match[0]


def reject(request_id):
    with _lock:
        items = _load()
        _save([i for i in items if i["request_id"] != request_id])
