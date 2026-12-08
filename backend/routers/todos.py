"""今日待办路由。"""
from __future__ import annotations

from fastapi import APIRouter

from ..schemas import JsonList

from ..services import todos as todo_service

router = APIRouter(tags=["todos"])


@router.get("/api/todos", response_model=JsonList)
def todos():
    return todo_service.build_todos()
