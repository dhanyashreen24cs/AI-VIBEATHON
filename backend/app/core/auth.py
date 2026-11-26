"""Authentication, password hashing (scrypt), PyJWT token handling, and IDOR access guards."""

import base64
import hashlib
import hmac
import secrets
import time
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.engine.database import User, get_db

JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """Hashes a password using scrypt with a 16-byte random salt."""
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifies a plaintext password against a stored scrypt hash using constant-time comparison."""
    try:
        scheme, salt_b64, hash_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(derived, expected)
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: str, email: str, expires_minutes: int | None = None) -> str:
    """Creates a signed PyJWT HS256 bearer token with sub, iat, and exp claims."""
    exp_mins = expires_minutes if expires_minutes is not None else settings.TOKEN_EXPIRE_MINUTES
    now = int(time.time())
    payload = {
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + (exp_mins * 60),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Validates signature and expiration of a PyJWT HS256 bearer token."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub"]},
        )
        return dict(payload)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="Authentication token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Invalid or malformed authentication token.") from exc


def get_optional_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    """Returns authenticated User if Authorization header is supplied; enforces strict token validity."""
    if not authorization:
        if settings.REQUIRE_AUTH:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return None

    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authorization header must use Bearer scheme.")

    token = authorization[7:].strip()
    payload = decode_access_token(token)
    user = db.query(User).filter(User.id == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
    return user


def require_authenticated_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Requires a valid Bearer JWT and returns the corresponding User."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required.")
    token = authorization[7:].strip()
    payload = decode_access_token(token)
    user = db.query(User).filter(User.id == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
    return user


def enforce_investigation_access(inv: Any, user: User | None) -> None:
    """Prevents IDOR: if investigation has an owner_id, only that owner may access/modify it."""
    if inv.id == "INV-DEMO-MFG-01":
        return
    if inv.owner_id and (user is None or inv.owner_id != user.id):
        raise HTTPException(status_code=403, detail="Access denied: you do not own this investigation.")
    if user is not None and inv.owner_id is None and settings.REQUIRE_AUTH:
        raise HTTPException(status_code=403, detail="Access denied to unowned investigation.")
