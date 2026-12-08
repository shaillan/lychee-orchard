"""用药安全间隔期与登记药剂校验。

从 backend/main.py 抽出的最小公共逻辑：
- HTTP 路由和 Agent 工具都需要同一套计算，避免两处规则漂移；
- 本模块不依赖 FastAPI，错误类型由调用方翻译成 HTTP 状态码或工具错误。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .. import access
from ..rules import PESTICIDE_BY_CAS, PESTICIDE_BY_NAME


class SafetyDateError(ValueError):
    """日期格式不合法。"""


class UnknownPesticideError(ValueError):
    """农药不在登记库中，或 CAS 与名称不匹配。"""


class PlotNotFoundError(LookupError):
    """地块不存在。"""


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(str(value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        raise SafetyDateError(f"日期格式应为 YYYY-MM-DD：{value}")


def require_plot(conn, plot_id: int) -> dict:
    row = conn.execute("SELECT * FROM plots WHERE id=?", (plot_id,)).fetchone()
    if not row or not access.can_access_plot(conn, plot_id):
        raise PlotNotFoundError("地块不存在")
    return dict(row)


def resolve_pesticide(name: str | None = None, cas_no: str | None = None) -> dict:
    """按 CAS 优先、名称兜底查登记库；CAS 校验失败时报错而不是静默改用药。"""
    known = PESTICIDE_BY_CAS.get(cas_no or "") or PESTICIDE_BY_NAME.get(name or "")
    if not known:
        raise UnknownPesticideError("农药名称/CAS 编号未在登记库中找到，请核对包装信息后重试")
    if cas_no and known["cas_no"] != cas_no:
        raise UnknownPesticideError(f"CAS 编号与农药「{known['name']}」不匹配，请核对")
    return dict(known)


def check_safety(conn, plot_id: int, harvest_date: str) -> dict:
    """计算该地块在指定采收日是否满足所有用药的安全间隔期。

    返回形状与 main.check_safety 保持一致，现有接口与测试不需要改。
    """
    hd = parse_date(harvest_date)
    rows = conn.execute(
        "SELECT * FROM pesticide_records WHERE plot_id=? AND voided_at IS NULL "
        "ORDER BY apply_time DESC",
        (plot_id,),
    ).fetchall()
    for r in rows:
        applied = parse_date(r["apply_time"])
        elapsed = (hd - applied).days
        remain = int(r["safe_interval_days"] or 0) - elapsed
        if remain > 0:
            return {
                "safe": False,
                "remaining_days": remain,
                "last_application": dict(r),
                "message": (
                    f"{r['apply_time']} 施用「{r['pesticide_name']}」，"
                    f"安全间隔期 {r['safe_interval_days']} 天，"
                    f"距采收日仅 {elapsed} 天，还需等待 {remain} 天"
                ),
            }
    return {
        "safe": True,
        "remaining_days": 0,
        "last_application": dict(rows[0]) if rows else None,
        "message": "所有用药均已过安全间隔期，可采收",
    }


def build_pesticide_payload(
    *,
    plot_id: int,
    pesticide_name: str = "",
    cas_no: str | None = None,
    dosage: str = "",
    dilution: str = "",
    application_method: str = "叶面喷雾",
    operator: str = "果农",
    apply_time: str | None = None,
    days_to_harvest: int | None = None,
) -> dict:
    """构造一条待确认的用药台账 payload；不写数据库。

    与 main._write_pesticide 使用同一套登记库与安全间隔期规则，
    周一实现 propose 工具时直接复用，避免“建议”和“实际写库”两套逻辑。
    """
    known = resolve_pesticide(pesticide_name, cas_no)
    applied = apply_time or date.today().isoformat()
    parse_date(applied)
    safe_days = int(known["safe_interval_days"])
    earliest = (parse_date(applied) + timedelta(days=safe_days)).isoformat()
    return {
        "plot_id": plot_id,
        "pesticide_name": known["name"],
        "cas_no": known["cas_no"],
        "dosage": dosage or known.get("dosage_hint", ""),
        "dilution": dilution,
        "application_method": application_method,
        "operator": operator,
        "apply_time": applied,
        "safe_interval_days": safe_days,
        "earliest_harvest_date": earliest,
        "days_to_harvest": days_to_harvest,
        "warning": f"安全间隔期 {safe_days} 天，{earliest} 之后方可采收",
    }
