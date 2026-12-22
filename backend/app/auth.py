"""Single-user credentials, signed sessions and process-local login limits."""
import base64
import getpass
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time
import warnings

COOKIE = "seattle_session"
TTL = 7 * 86400
IDLE = 86400
ITERATIONS = 600_000


def hash_password(password):
    if not password:
        raise ValueError("Empty password")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def parse_hash(encoded):
    algorithm, rounds, salt, digest = encoded.split("$")
    rounds = int(rounds)
    salt = base64.b64decode(salt, validate=True)
    digest = base64.b64decode(digest, validate=True)
    if (algorithm != "pbkdf2_sha256" or not 200_000 <= rounds <= 2**31 - 1
            or not salt or len(digest) != 32):
        raise ValueError
    return rounds, salt, digest


def verify_password(password, encoded):
    try:
        rounds, salt, expected = parse_hash(encoded)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
    return bool(password) and hmac.compare_digest(actual, expected)


def mode():
    encoded = os.getenv("APP_PASSWORD_HASH")
    secret = os.getenv("APP_SESSION_SECRET")
    if encoded is None and secret is None and os.getenv("APP_ENV") == "development":
        return "local"
    if os.getenv("APP_ENV") != "development":
        # Reject obvious low-diversity placeholders. Generate with token_urlsafe(48).
        if not secret or len(secret.strip()) < 32 or len(set(secret.strip())) < 12:
            return "closed"
    if secret and secret.strip() and encoded:
        try:
            parse_hash(encoded)
            return "session"
        except ValueError:
            pass
    return "closed"


def secure_cookie():
    default = "false" if os.getenv("APP_ENV") == "development" else "true"
    return os.getenv("APP_COOKIE_SECURE", default).lower() not in ("false", "0")


def signature(payload):
    return hmac.new(os.environ["APP_SESSION_SECRET"].encode(), payload.encode(), "sha256").hexdigest()


def sign_session():
    issued = int(time.time())
    payload = f"{issued}.{issued + TTL}.{secrets.token_hex(16)}"
    return f"{payload}.{signature(payload)}"


def verify_session(token):
    try:
        payload, mac = token.rsplit(".", 1)
        if not hmac.compare_digest(signature(payload).encode(), mac.encode()):
            return False
        issued, expires, _ = payload.split(".")
        return int(issued) <= time.time() < int(expires) == int(issued) + TTL
    except ValueError:
        return False


def positive_setting(name, default):
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


_attempts = {}
_lock = threading.Lock()


def login(ip, password):
    """Reserve a slot before hashing so concurrent guesses also count."""
    limit = positive_setting("APP_LOGIN_MAX_ATTEMPTS", 5)
    window = positive_setting("APP_LOGIN_LOCK_SECONDS", 300)
    with _lock:
        now = time.monotonic()
        for key, (_, until) in list(_attempts.items()):
            if until <= now:
                del _attempts[key]
        count, _ = _attempts.get(ip, (0, 0))
        if count >= limit:
            return 429
        _attempts[ip] = (count + 1, now + window)
    if not verify_password(password, os.environ["APP_PASSWORD_HASH"]):
        return 401
    with _lock:
        _attempts.pop(ip, None)
    return 200


if __name__ == "__main__":
    if sys.argv[1:] != ["hash-password"]:
        sys.exit("Usage: python -m backend.app.auth hash-password")
    warnings.simplefilter("error", getpass.GetPassWarning)
    try:
        password = getpass.getpass()
        if not password or password != getpass.getpass("Confirm password: "):
            sys.exit("Enter matching nonempty passwords.")
    except (EOFError, getpass.GetPassWarning):
        sys.exit("A private interactive terminal is required.")
    print(hash_password(password))
