"""Password hashing (bcrypt through passlib) and JWT helpers."""
from datetime import datetime, timedelta, timezone

import jwt
from passlib.context import CryptContext

from app import config

ALGORITHM = "HS256"
MAX_PASSWORD_BYTES = 72
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    """False, never an exception, for any password bcrypt cannot accept."""
    try:
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            return False
        return pwd_context.verify(password, hashed)
    except ValueError:  # includes UnicodeEncodeError and NUL-byte errors
        return False


def create_access_token(user_id: int, role: str, expires_delta: timedelta | None = None) -> str:
    if expires_delta is None:
        expires_delta = timedelta(minutes=config.TOKEN_MINUTES)
    claims = {"sub": str(user_id), "role": role, "exp": datetime.now(timezone.utc) + expires_delta}
    return jwt.encode(claims, config.JWT_SECRET, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Raises jwt.InvalidTokenError for a bad signature, expiry or missing claim."""
    return jwt.decode(
        token, config.JWT_SECRET, algorithms=[ALGORITHM], options={"require": ["sub", "role", "exp"]}
    )
