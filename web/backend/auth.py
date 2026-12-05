"""
Authentication and Role-Based Access Control (RBAC) module.
Uses Python standard library HMAC-SHA256 for zero-dependency secure signed tokens.
"""

from fastapi import Depends, HTTPException, status, Header, Cookie
from typing import Optional
import hmac
import hashlib
import base64
import json
import os
import time
from database import get_db, hash_password

_DEV_FALLBACK_SECRET = "perio_dental_dev_fallback_key_change_in_env"
_raw_secret = os.environ.get("JWT_SECRET_KEY", "").strip()
if os.environ.get("REQUIRE_ENV_SECRET") == "1" and (
    not _raw_secret or _raw_secret in (_DEV_FALLBACK_SECRET, "replace_with_long_random_secret_key") or len(_raw_secret) < 24
):
    raise RuntimeError("JWT_SECRET_KEY must be configured with a strong secret (>= 24 chars) when REQUIRE_ENV_SECRET=1.")

SECRET_KEY = (_raw_secret or _DEV_FALLBACK_SECRET).encode("utf-8")
ACCESS_TOKEN_EXPIRE_SECONDS = 24 * 3600  # 24 hours


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode('utf-8').rstrip('=')


def _b64_decode(data_str: str) -> bytes:
    padding = '=' * (4 - (len(data_str) % 4)) if len(data_str) % 4 else ''
    return base64.urlsafe_b64decode(data_str + padding)


def create_access_token(payload: dict) -> str:
    """Create a signed URL-safe HMAC token."""
    token_data = payload.copy()
    token_data["exp"] = int(time.time()) + ACCESS_TOKEN_EXPIRE_SECONDS

    header_json = json.dumps({"alg": "HS256", "typ": "JWT"}).encode('utf-8')
    payload_json = json.dumps(token_data).encode('utf-8')

    header_b64 = _b64_encode(header_json)
    payload_b64 = _b64_encode(payload_json)

    signature_input = f"{header_b64}.{payload_b64}".encode('utf-8')
    signature = hmac.new(SECRET_KEY, signature_input, hashlib.sha256).digest()
    sig_b64 = _b64_encode(signature)

    return f"{header_b64}.{payload_b64}.{sig_b64}"


def decode_token(token: str) -> Optional[dict]:
    """Verify and decode signed token."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None

        header_b64, payload_b64, sig_b64 = parts
        signature_input = f"{header_b64}.{payload_b64}".encode('utf-8')
        expected_sig = hmac.new(SECRET_KEY, signature_input, hashlib.sha256).digest()
        provided_sig = _b64_decode(sig_b64)

        if not hmac.compare_digest(expected_sig, provided_sig):
            return None

        payload_bytes = _b64_decode(payload_b64)
        payload = json.loads(payload_bytes.decode('utf-8'))

        if payload.get("exp", 0) < time.time():
            return None

        return payload
    except Exception:
        return None


USER_PUBLIC_COLUMNS = (
    "id, national_id, student_code, employee_code, email, phone_number, "
    "full_name, role, department, academic_rank, is_active, last_login_at, created_at"
)


def fetch_user_profile_by_id(user_id: int) -> Optional[dict]:
    """Fetch public profile fields for a user by ID."""
    if not user_id:
        return None
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute(f"SELECT {USER_PUBLIC_COLUMNS} FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_user_by_token(token: Optional[str]) -> Optional[dict]:
    """Validate token and return the corresponding active user dict, or None if invalid."""
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None

    user = fetch_user_profile_by_id(payload.get("user_id"))
    if not user or user.get("is_active") == 0:
        return None
    return user


def get_current_user(
    authorization: Optional[str] = Header(None),
    perio_token: Optional[str] = Cookie(None),
) -> dict:
    """Extract and validate current user from Bearer header or HttpOnly cookie."""
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1].strip()
    elif perio_token:
        token = perio_token.strip()

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="توکن ورود نامعتبر است یا ارسال نشده است."
        )

    payload = decode_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="جلسه شما منقضی شده است. لطفاً مجدداً وارد شوید."
        )

    user = fetch_user_profile_by_id(payload.get("user_id"))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="کاربر یافت نشد.")
    if user.get("is_active") == 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="حساب کاربری شما غیرفعال یا در انتظار تأیید مدیر سامانه است."
        )

    return user


def require_role(allowed_roles: list):
    """Dependency for RBAC verification."""
    def role_checker(current_user: dict = Depends(get_current_user)):
        if current_user["role"] not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="شما مجوز دسترسی به این بخش را ندارید."
            )
        return current_user
    return role_checker
