"""租户用户、密码哈希与刷新令牌。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from .. import config, tenancy
from ..db import get_conn, init_db, tenant_db_exists

PBKDF2_ITERATIONS = 200_000


class UserExistsError(RuntimeError):
    pass


class InvalidRefreshToken(RuntimeError):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"),
            bytes.fromhex(salt_hex), int(iterations),
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def create_user(
    tenant_id: str,
    username: str,
    password: str,
    *,
    role: str = "farmer",
    display_name: str = "",
) -> dict:
    username = username.strip()
    if not username or len(username) > 64:
        raise ValueError("用户名长度应为 1~64")
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    init_db(tenant_id)
    token = tenancy.use_tenant(tenant_id)
    try:
        with get_conn() as conn:
            if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                raise UserExistsError(f"用户 {username} 已存在")
            conn.execute(
                "INSERT INTO users(username, password_hash, role, display_name, created_at) "
                "VALUES (?,?,?,?,?)",
                (username, hash_password(password), role, display_name,
                 datetime.now().isoformat(timespec="seconds")),
            )
            row = conn.execute(
                "SELECT id, username, role, display_name FROM users WHERE username=?",
                (username,),
            ).fetchone()
    finally:
        tenancy.reset_tenant(token)
    return dict(row)


def authenticate(tenant_id: str, username: str, password: str) -> dict | None:
    if not tenant_db_exists(tenant_id):
        return None
    token = tenancy.use_tenant(tenant_id)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, role, display_name "
                "FROM users WHERE username=?", (username.strip(),),
            ).fetchone()
    finally:
        tenancy.reset_tenant(token)
    if not row or not verify_password(password, row["password_hash"]):
        return None
    return {
        "id": row["id"], "username": row["username"],
        "role": row["role"], "display_name": row["display_name"] or "",
    }


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_refresh_token(tenant_id: str, username: str, role: str) -> tuple[str, str]:
    token = secrets.token_urlsafe(48)
    expires = (datetime.now() + timedelta(days=config.REFRESH_TOKEN_DAYS)).isoformat(
        timespec="seconds")
    context = tenancy.use_tenant(tenant_id)
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO refresh_tokens(token_hash, username, role, expires_at, created_at) "
                "VALUES (?,?,?,?,?)",
                (_token_hash(token), username, role, expires,
                 datetime.now().isoformat(timespec="seconds")),
            )
    finally:
        tenancy.reset_tenant(context)
    return token, expires


def rotate_refresh_token(tenant_id: str, token: str) -> dict:
    if not tenant_db_exists(tenant_id):
        raise InvalidRefreshToken("刷新令牌无效")
    context = tenancy.use_tenant(tenant_id)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM refresh_tokens WHERE token_hash=?", (_token_hash(token),),
            ).fetchone()
            if not row or row["revoked_at"]:
                raise InvalidRefreshToken("刷新令牌无效或已使用")
            if datetime.fromisoformat(row["expires_at"]) < datetime.now():
                raise InvalidRefreshToken("刷新令牌已过期")
            cur = conn.execute(
                "UPDATE refresh_tokens SET revoked_at=? "
                "WHERE token_hash=? AND revoked_at IS NULL",
                (datetime.now().isoformat(timespec="seconds"), row["token_hash"]),
            )
            if cur.rowcount != 1:
                raise InvalidRefreshToken("刷新令牌已被使用")
            username, role = row["username"], row["role"]
    finally:
        tenancy.reset_tenant(context)
    new_token, expires = issue_refresh_token(tenant_id, username, role)
    return {"username": username, "role": role,
            "refresh_token": new_token, "refresh_expires_at": expires}


def revoke_refresh_token(tenant_id: str, token: str) -> None:
    if not tenant_db_exists(tenant_id):
        return
    context = tenancy.use_tenant(tenant_id)
    try:
        with get_conn() as conn:
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                (datetime.now().isoformat(timespec="seconds"), _token_hash(token)),
            )
    finally:
        tenancy.reset_tenant(context)
