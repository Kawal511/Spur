"""Store passwords as slow, salted hashes, so a stolen table does not reveal them."""

import hashlib
import hmac
import secrets

COST, BLOCK, PARALLEL = 2**14, 8, 5
MIN_LENGTH = 12


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=COST, r=BLOCK, p=PARALLEL, maxmem=64 * 1024 * 1024
    )


def hash_password(password: str) -> str:
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password needs at least {MIN_LENGTH} characters")
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


NOBODY = hash_password(secrets.token_hex(16))


def password_matches(password: str, saved: str | None) -> bool:
    """Do the same slow work for unknown users, so timing does not reveal who exists."""
    salt, expected = (saved or NOBODY).split(":")
    actual = _scrypt(password, bytes.fromhex(salt)).hex()
    return hmac.compare_digest(actual, expected) and saved is not None
