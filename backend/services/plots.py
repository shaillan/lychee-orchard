"""地块档案与农事记录服务。"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime

from .. import maturity
from ..db import get_conn
from ..repositories import plots as plot_repo
from .safety import PlotNotFoundError, check_safety


def today() -> str:
    return date.today().isoformat()


def maturity_for(plot: dict, when: date | None = None) -> dict:
    info = maturity.window_for(plot.get("variety") or "", when)
    info["phenology"] = maturity.phenology(plot.get("variety") or "", when)
    return info


def plot_or_404(conn, plot_id: int) -> dict:
    plot = plot_repo.get_plot(conn, plot_id)
    if not plot:
        raise PlotNotFoundError("地块不存在")
    return plot


def list_plots() -> list[dict]:
    with get_conn() as conn:
        plots = plot_repo.list_plots(conn)
        for p in plots:
            p["safety"] = check_safety(conn, p["id"], today())
            p["maturity"] = maturity_for(p)
        return plots


def get_plot(plot_id: int) -> dict:
    with get_conn() as conn:
        plot = plot_or_404(conn, plot_id)
        plot["operations"] = plot_repo.operations_for_plot(conn, plot_id)
        plot["pesticides"] = plot_repo.pesticides_for_plot(conn, plot_id)
        plot["yields"] = plot_repo.yields_for_plot(conn, plot_id)
        plot["safety"] = check_safety(conn, plot_id, today())
        plot["maturity"] = maturity_for(plot)
        return plot


def create_plot(payload) -> dict:
    with get_conn() as conn:
        try:
            plot_id = plot_repo.insert_plot(conn, payload)
        except sqlite3.IntegrityError:
            raise ValueError("地块编号已存在")
        return {"id": plot_id, **payload.model_dump()}


def add_maturity_check(plot_id: int, payload) -> dict:
    with get_conn() as conn:
        plot = plot_or_404(conn, plot_id)
        detail = {
            "ripeness": payload.ripeness,
            "note": payload.note,
            "image_url": payload.image_url,
        }
        now = datetime.now()
        operation_id = plot_repo.insert_operation(
            conn,
            plot_id=plot_id,
            operation_type="成熟度观察",
            operator="果农",
            operation_date=now.date().isoformat(),
            detail=detail,
            images=[payload.image_url] if payload.image_url else [],
            created_at=now.isoformat(timespec="seconds"),
        )
        return {
            "id": operation_id,
            "plot_id": plot_id,
            "maturity": maturity_for(plot),
            "check": detail,
        }


def list_operations(plot_id: int | None = None, limit: int = 50,
                    before_id: int | None = None) -> list[dict]:
    with get_conn() as conn:
        return plot_repo.list_operations(conn, plot_id, limit, before_id)


def create_operation(payload) -> dict:
    with get_conn() as conn:
        plot_or_404(conn, payload.plot_id)
        op_date = payload.operation_date or today()
        operation_id = plot_repo.insert_operation(
            conn,
            plot_id=payload.plot_id,
            operation_type=payload.operation_type,
            operator=payload.operator,
            operation_date=op_date,
            detail=payload.detail,
            images=payload.images,
        )
        return {"id": operation_id, "operation_date": op_date}
