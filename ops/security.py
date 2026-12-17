"""Password hashing helpers for the dashboard sign-in gate."""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import os

ALGORITHM = "pbkdf2_sha256"
MIN_ITERATIONS = 100_000
MAX_ITERATIONS = 2_000_000
DEFAULT_ITERATIONS = 390_000
SALT_BYTES = 16


def hash_password(
    password: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    salt: bytes | None = None,
) -> str:
    """Return a salted PBKDF2-SHA256 hash encoded for APP_PASSWORD_HASH."""
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
        raise ValueError("iterations out of range")
    if salt is None:
        salt = os.urandom(SALT_BYTES)
    if len(salt) < SALT_BYTES:
        raise ValueError("salt must be at least 16 bytes")
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return (
        f"{ALGORITHM}:{iterations}:"
        f"{base64.b64encode(salt).decode('ascii')}:"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def verify_password(password: str, encoded: str) -> bool:
    """Verify a password against an encoded PBKDF2-SHA256 hash."""
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    try:
        algorithm, iterations_raw, salt_raw, digest_raw = encoded.split(":")
        if algorithm != ALGORITHM:
            return False
        iterations = int(iterations_raw)
        if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
            return False
        salt = base64.b64decode(salt_raw, validate=True)
        expected = base64.b64decode(digest_raw, validate=True)
    except (ValueError, TypeError):
        return False
    if len(salt) < SALT_BYTES or not expected:
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return hmac.compare_digest(candidate, expected)


def verify_credentials(
    username: str,
    password: str,
    expected_username: str,
    encoded_password: str,
) -> bool:
    """Verify a username (when configured) and password in constant time."""
    password_ok = verify_password(password, encoded_password)
    if not expected_username:
        return password_ok
    candidate_username = (username or "").strip().casefold()
    configured_username = expected_username.strip().casefold()
    username_ok = hmac.compare_digest(
        candidate_username.encode("utf-8"), configured_username.encode("utf-8")
    )
    return username_ok and password_ok


def main() -> None:
    """Prompt for a password and print its encoded hash."""
    password = getpass.getpass("New dashboard password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("passwords do not match")
    if len(password) < 12:
        raise SystemExit("password must be at least 12 characters")
    print(hash_password(password))


def generate_secure_password(length: int = 16) -> str:
    """Generate a secure random password."""
    import secrets
    import string
    
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()_+-=[]{}|;:,.<>?"
    password = ''.join(secrets.choice(alphabet) for _ in range(length))
    return password


if __name__ == "__main__":
    main()
