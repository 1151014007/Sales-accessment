from functools import lru_cache
import hashlib
import hmac

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return hasher.hash(password)


@lru_cache
def dummy_hash() -> str:
    return hash_password("constant-work-for-an-unknown-account")


def verify_password(encoded: str | None, password: str) -> bool:
    try:
        ok = hasher.verify(encoded or dummy_hash(), password)
        return bool(encoded) and ok
    except (VerificationError, InvalidHashError):
        return False


def digest_token(secret: str, token: str) -> str:
    return hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()
