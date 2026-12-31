"""Store passwords as slow, salted hashes, so a stolen table does not reveal them."""

import hashlib
import hmac
import secrets
import threading

COST, BLOCK, PARALLEL = 2**14, 8, 5
MIN_LENGTH = 12
FEWEST_CHARACTERS = 6
COMMON = ("password", "passwort", "123456", "qwerty", "letmein", "welcome", "abcdef")
AT_ONCE = threading.BoundedSemaphore(4)
LONGEST_WAIT = 5.0


class TooBusy(RuntimeError):
    """More people are signing in than the server can check at the same time."""


def weakness(password: str, username: str) -> str | None:
    """Say why a password is easy to guess. Length matters more than special characters."""
    plain = password.lower()
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(set(plain)) < FEWEST_CHARACTERS:
        return "Use more different characters."
    if username.lower() in plain:
        return "Leave the username out of the password."
    if any(plain.replace(word, "").strip("0123456789!?.*#- ") == "" for word in COMMON):
        return "This password is too common."
    return None


def _scrypt(password: str, salt: bytes) -> bytes:
    """Each check needs 16 MB, so only a few may run together."""
    if not AT_ONCE.acquire(timeout=LONGEST_WAIT):
        raise TooBusy
    try:
        return hashlib.scrypt(
            password.encode("utf-8", "surrogatepass"), salt=salt, n=COST, r=BLOCK, p=PARALLEL,
            maxmem=64 * 1024 * 1024,
        )  # fmt: skip
    finally:
        AT_ONCE.release()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


NOBODY = hash_password(secrets.token_hex(16))


def password_matches(password: str, saved: str | None) -> bool:
    """Do the same slow work for unknown users, so timing does not reveal who exists."""
    salt, expected = (saved or NOBODY).split(":")
    actual = _scrypt(password, bytes.fromhex(salt)).hex()
    return hmac.compare_digest(actual, expected) and saved is not None
