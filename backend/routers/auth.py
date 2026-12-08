"""登录、刷新令牌、登出、当前用户。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .. import auth as auth_module
from .. import config
from ..schemas import AuthConfigOut, JsonObject, LoginIn, LogoutIn, MeOut, RefreshIn, TokenOut
from ..services import users as user_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _token_response(tenant_id: str, username: str, role: str,
                    user_id: int | None = None) -> TokenOut:
    try:
        access = auth_module.create_token(
            tenant_id, subject=username, role=role, user_id=user_id)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    refresh, _ = user_service.issue_refresh_token(
        tenant_id, username, role, user_id=user_id)
    return TokenOut(
        access_token=access,
        refresh_token=refresh,
        expires_in=config.JWT_EXPIRE_MINUTES * 60,
        tenant_id=tenant_id,
        username=username,
        role=role,
    )


@router.get("/config", response_model=AuthConfigOut)
def auth_config():
    return {
        "auth_enabled": config.AUTH_ENABLED,
        "default_tenant": "default",
    }


@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn):
    try:
        user = user_service.authenticate(
            payload.tenant_id, payload.username, payload.password)
    except user_service.AccountLockedError as exc:
        raise HTTPException(
            429, str(exc), headers={"Retry-After": str(exc.minutes * 60)})
    if not user:
        raise HTTPException(401, "用户名或密码错误")
    return _token_response(payload.tenant_id, user["username"], user["role"], user["id"])


@router.post("/refresh", response_model=TokenOut)
def refresh(payload: RefreshIn):
    try:
        rotated = user_service.rotate_refresh_token(
            payload.tenant_id, payload.refresh_token)
    except user_service.InvalidRefreshToken as exc:
        raise HTTPException(401, str(exc))
    return _token_response(
        payload.tenant_id, rotated["username"], rotated["role"], rotated.get("user_id"))


@router.post("/logout", response_model=JsonObject)
def logout(payload: LogoutIn):
    user_service.revoke_refresh_token(payload.tenant_id, payload.refresh_token)
    return {"status": "ok"}


@router.get("/me", response_model=MeOut)
def me(request: Request):
    identity = getattr(request.state, "identity", None) or {}
    return {
        "tenant_id": identity.get("tenant", "default"),
        "username": identity.get("subject", ""),
        "role": identity.get("role", ""),
    }
