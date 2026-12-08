"""数据看板与天气路由。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from .. import config, weather
from ..schemas import DashboardSummaryOut, JsonObject, WeatherRegionIn
from ..services import dashboard as dashboard_service
from ..services.csv_export import csv_response

router = APIRouter(tags=["dashboard"])
logger = logging.getLogger(__name__)


@router.get("/api/dashboard/summary", response_model=DashboardSummaryOut)
def dashboard_summary():
    return dashboard_service.summary()


@router.get("/api/dashboard/compliance", response_model=JsonObject)
def dashboard_compliance(plot_id: int | None = None, limit: int = Query(200, le=500)):
    return dashboard_service.compliance(plot_id, limit)


@router.get("/api/dashboard/compliance.csv")
def dashboard_compliance_csv(plot_id: int | None = None, limit: int = Query(500, le=500)):
    rows = dashboard_service.compliance(plot_id, limit)["rows"]
    header = [
        "地块", "农药名称", "CAS编号", "施药日期", "安全间隔期(天)", "最早采收日期",
        "剩余天数", "状态", "施药方式", "剂量", "操作人", "目标病虫害",
    ]
    body = [[
        r.get("plot_name") or "", r.get("pesticide_name") or "", r.get("cas_no") or "",
        r.get("apply_time") or "", r.get("safe_interval_days") or "",
        r.get("earliest_harvest_date") or "",
        "" if r.get("days_remaining") is None else r["days_remaining"],
        r.get("compliance_label") or "", r.get("application_method") or "",
        r.get("dosage") or "", r.get("operator") or "", r.get("target_pest") or "",
    ] for r in rows]
    return csv_response("pesticide_compliance.csv", header, body)


@router.get("/api/weather/region", response_model=JsonObject)
def weather_region():
    return {"enabled": config.WEATHER_ENABLED, "region": weather.get_region()}


@router.put("/api/weather/region", response_model=JsonObject)
def set_weather_region(payload: WeatherRegionIn):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "请输入地区名")
    if len(name) > 40:
        raise HTTPException(400, "地区名过长（最多 40 字）")
    try:
        matched = weather.geocode(name)
    except Exception:
        logger.warning("地理编码失败：%s", name, exc_info=True)
        raise HTTPException(502, "地理编码服务暂不可用，请稍后再试")
    if not matched:
        raise HTTPException(404, f"未找到「{name}」，请尝试输入城市名（如 广州）")
    region = weather.save_region(
        matched["name"], matched["admin1"], matched["lat"], matched["lon"])
    return {"enabled": config.WEATHER_ENABLED, "matched": matched, "region": region}


@router.get("/api/weather/pest-risk", response_model=JsonObject)
def weather_pest_risk():
    region = weather.get_region()
    return {
        "enabled": config.WEATHER_ENABLED,
        "location": region["label"],
        "region": region,
        "risk": weather.get_pest_risk(region=region),
    }


@router.get("/api/dashboard/yield-trend", response_model=JsonObject)
def yield_trend():
    return dashboard_service.yield_trend()


@router.get("/api/dashboard/pesticide-trend", response_model=JsonObject)
def pesticide_trend():
    return dashboard_service.pesticide_trend()


@router.get("/api/dashboard/pest-trend", response_model=JsonObject)
def pest_trend(weeks: int = 12):
    return dashboard_service.pest_trend(weeks)


@router.get("/api/dashboard/pest-heatmap", response_model=JsonObject)
def pest_heatmap():
    return dashboard_service.pest_heatmap()
