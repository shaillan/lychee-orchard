"""今日待办路由。"""
from __future__ import annotations

from fastapi import APIRouter

from ..services import todos as todo_service

router = APIRouter(tags=["todos"])


@router.get("/api/todos")
def todos():
    return todo_service.build_todos()
