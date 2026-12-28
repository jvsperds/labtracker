import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Request, Response, status

from app import config
from app.db import get_db

# Simple sliding-window login rate limiter per client IP
_LOGIN_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_RATE_WINDOW_SECONDS = 300
_RATE_MAX_ATTEMPTS = 10


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, dk_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**14,
            r=8,
            p=1,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _token_digest(raw_token: str) -> str:
    return hmac.new(
        config.APP_SECRET_KEY.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def check_login_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    cutoff = now - _RATE_WINDOW_SECONDS
    recent = [t for t in _LOGIN_ATTEMPTS[client_ip] if t > cutoff]
    _LOGIN_ATTEMPTS[client_ip] = recent
    if len(recent) >= _RATE_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait a few minutes and try again.",
        )


def record_failed_login(client_ip: str) -> None:
    _LOGIN_ATTEMPTS[client_ip].append(time.monotonic())


def clear_failed_logins(client_ip: str) -> None:
    _LOGIN_ATTEMPTS.pop(client_ip, None)


def create_session(conn, user_id: int) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    digest = _token_digest(raw_token)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=config.SESSION_TTL_DAYS)
    conn.execute(
        """
        INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (digest, user_id, csrf_token, now.isoformat(), expires.isoformat()),
    )
    conn.commit()
    return raw_token, csrf_token


def set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=config.SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        max_age=config.SESSION_TTL_DAYS * 86400,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=config.SESSION_COOKIE_NAME, path="/")


def get_session_user(request: Request) -> Optional[dict]:
    raw_token = request.cookies.get(config.SESSION_COOKIE_NAME)
    if not raw_token:
        return None
    digest = _token_digest(raw_token)
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.is_admin, u.is_active,
                   s.csrf_token, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (digest, now_iso),
        ).fetchone()
    if not row:
        return None
    return dict(row)


def require_user(request: Request) -> dict:
    user = get_session_user(request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        header_csrf = request.headers.get("X-CSRF-Token", "")
        if not header_csrf or not hmac.compare_digest(header_csrf, user["csrf_token"]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing CSRF token.",
            )
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )
    return user
