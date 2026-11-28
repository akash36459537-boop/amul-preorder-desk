"""Authentication and role dependencies."""
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.security import decode_access_token

# Reads the raw header. In /docs, press Authorize and enter: Bearer <token>
authorization_header = APIKeyHeader(name="Authorization", auto_error=False)


def _unauthorized() -> HTTPException:
    return HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})


def get_current_user(
    authorization: str | None = Depends(authorization_header),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise _unauthorized()
    try:
        claims = decode_access_token(authorization[len("Bearer "):])
        user = db.get(User, int(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError, OverflowError):
        raise _unauthorized()
    if user is None:
        raise _unauthorized()
    return user


def require_roles(*roles: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Access Denied")
        return user

    return checker
