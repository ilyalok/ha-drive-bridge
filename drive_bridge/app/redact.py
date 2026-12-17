"""Remove secrets from any text before it leaves the app (responses and logs).

Two layers:
1. Known secret values (client secret, refresh token, current access token,
   PKCE verifier) are registered at runtime and replaced wherever they appear.
2. Patterns of Google secrets are replaced even if they were never registered.
"""
import re
import threading

MASK = "***"

_PATTERNS = [
    re.compile(r"ya29\.[0-9A-Za-z\-_\.]+"),          # Google access tokens
    re.compile(r"1//[0-9A-Za-z\-_]+"),               # Google refresh tokens
    re.compile(r"GOCSPX-[0-9A-Za-z\-_]+"),           # Google client secrets
    re.compile(r"\b4/[0-9A-Za-z\-_]{10,}"),          # OAuth authorization codes
    re.compile(
        r'("?(?:access_token|refresh_token|client_secret|id_token|code_verifier)"?\s*[:=]\s*"?)'
        r'([^"&\s,}]+)',
        re.IGNORECASE,
    ),
]

_known = set()
_lock = threading.Lock()


def register(value):
    """Register a secret value so it is always masked."""
    if value and isinstance(value, str) and len(value) >= 8:
        with _lock:
            _known.add(value)


def text(value):
    """Return value as a string with all secrets masked."""
    s = value if isinstance(value, str) else str(value)
    with _lock:
        known = sorted(_known, key=len, reverse=True)
    for secret in known:
        if secret in s:
            s = s.replace(secret, MASK)
    for i, pattern in enumerate(_PATTERNS):
        if i == len(_PATTERNS) - 1:
            s = pattern.sub(lambda m: m.group(1) + MASK, s)
        else:
            s = pattern.sub(MASK, s)
    return s
