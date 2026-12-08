"""鉴权与租户解析。

- 默认 `AUTH_ENABLED=0`：本地演示零配置，所有请求落在 default 租户；
- 打开后：`Authorization: Bearer <JWT>` 解析 tenant_id/role；
  也兼容 `X-API-Key: <ADMIN_API_KEY>` 访问管理接口；
- 溯源页/溯源码查询属于消费者公开访问，允许用 `?tenant=` 指定租户。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Header, HTTPException, Request

from . import config
from .tenancy import DEFAULT_TENANT, TenantError, normalize_tenant

_PUBLIC_EXACT = {
    "/", "/dashboard", "/trace", "/admin", "/healthz", "/readyz",
    "/docs", "/redoc", "/openapi.json", "/api/pests", "/api/pesticides",
    "/api/trace-verify", "/favicon.ico",
    "/api/auth/config", "/api/auth/login", "/api/auth/refresh", "/api/auth/logout",
}
_PUBLIC_PREFIXES = ("/static/", "/assets/", "/api/trace/")


def _is_public(path: str) -> bool:
    return path in _PUBLIC_EXACT or path.startswith(_PUBLIC_PREFIXES)


def create_token(
    tenant: str = DEFAULT_TENANT,
    *,
    subject: str = "demo",
    role: str = "farmer",
    user_id: int | None = None,
    expires_minutes: int | None = None,
) -> str:
    if not config.JWT_SECRET:
        raise RuntimeError("JWT_SECRET 未配置")
    tenant = normalize_tenant(tenant)
    now = datetime.now(timezone.utc)
    payload = {
        "tenant_id": tenant,
        "sub": subject,
        "role": role,
        "user_id": user_id,
        "iss": config.JWT_ISSUER,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes or config.JWT_EXPIRE_MINUTES),
    }
    return jwt.encode(
        payload, config.JWT_SECRET, algorithm=config.JWT_ALGORITHM,
        headers={"kid": config.JWT_KEY_ID},
    )


def decode_token(token: str) -> dict:
    if not config.JWT_SECRET:
        raise HTTPException(503, "鉴权已开启但未配置 JWT_SECRET")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("kid") and header["kid"] != config.JWT_KEY_ID:
            raise HTTPException(401, "访问令牌密钥版本已失效")
        claims = jwt.decode(
            token,
            config.JWT_SECRET,
            algorithms=[config.JWT_ALGORITHM],
            issuer=config.JWT_ISSUER,
            options={"require": ["exp", "tenant_id"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "登录已过期，请重新登录")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "无效的访问令牌")
    try:
        normalize_tenant(claims.get("tenant_id"))
    except TenantError as exc:
        raise HTTPException(401, str(exc))
    return claims


def resolve_identity(request: Request) -> dict:
    """返回 {tenant, role, subject}；不通过时抛 401。"""
    if not config.AUTH_ENABLED or request.method == "OPTIONS":
        return {"tenant": DEFAULT_TENANT, "user_id": None, "role": "local", "subject": "local"}

    path = request.url.path
    authorization = request.headers.get("Authorization", "")
    if _is_public(path):
        # 登录用户访问公开路径时，仍以 JWT 的租户为准；匿名访问才看 ?tenant=。
        if authorization.lower().startswith("bearer "):
            claims = decode_token(authorization.split(" ", 1)[1].strip())
            return {
                "tenant": normalize_tenant(claims.get("tenant_id")),
                "user_id": claims.get("user_id"),
                "role": str(claims.get("role") or "farmer"),
                "subject": str(claims.get("sub") or ""),
            }
        try:
            tenant = normalize_tenant(request.query_params.get("tenant"))
        except TenantError as exc:
            raise HTTPException(400, str(exc))
        return {"tenant": tenant, "user_id": None, "role": "public", "subject": "public"}

    if authorization.lower().startswith("bearer "):
        claims = decode_token(authorization.split(" ", 1)[1].strip())
        return {
            "tenant": normalize_tenant(claims.get("tenant_id")),
            "user_id": claims.get("user_id"),
            "role": str(claims.get("role") or "farmer"),
            "subject": str(claims.get("sub") or ""),
        }

    api_key = request.headers.get("X-API-Key", "")
    if config.ADMIN_API_KEY and secrets.compare_digest(api_key, config.ADMIN_API_KEY):
        return {"tenant": DEFAULT_TENANT, "user_id": None, "role": "admin", "subject": "api-key"}

    raise HTTPException(401, "需要登录（Authorization: Bearer <token>）")


def require_user(request: Request) -> None:
    if not config.AUTH_ENABLED:
        return
    identity = getattr(request.state, "identity", None) or {}
    if identity.get("role") in ("farmer", "admin", "local"):
        return
    raise HTTPException(403, "需要登录用户")


def require_admin(
    request: Request,
    x_api_key: str | None = Header(default=None),
) -> None:
    if not config.AUTH_ENABLED:
        return
    identity = getattr(request.state, "identity", None)
    if identity and identity.get("role") == "admin":
        return
    if config.ADMIN_API_KEY and x_api_key and secrets.compare_digest(
        x_api_key, config.ADMIN_API_KEY
    ):
        return
    raise HTTPException(403, "需要管理员权限")
