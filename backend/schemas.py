"""HTTP 请求模型：路由层契约，不含业务逻辑。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TenantIn(BaseModel):
    tenant_id: str
    seed_demo: bool = False


class LoginIn(BaseModel):
    tenant_id: str = "default"
    username: str
    password: str


class RefreshIn(BaseModel):
    tenant_id: str = "default"
    refresh_token: str


class LogoutIn(BaseModel):
    tenant_id: str = "default"
    refresh_token: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    tenant_id: str
    username: str
    role: str


class AuthConfigOut(BaseModel):
    auth_enabled: bool
    default_tenant: str


class MeOut(BaseModel):
    tenant_id: str
    username: str
    role: str


class TenantOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    tenant_id: str
    db: str
    is_default: bool


class TenantListOut(BaseModel):
    tenants: list[TenantOut]


class PatrolJobOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    job_id: str
    tenant_id: str | None = None
    patrol_id: str
    status: str
    total: int
    done: int
    failed: int = 0
    results: list[dict] = Field(default_factory=list)
    failures: list[dict] = Field(default_factory=list)
    report: dict | None = None
    error: str | None = None
    created_at: str
    updated_at: str
    cancelled: bool = False


class PatrolJobListOut(BaseModel):
    jobs: list[PatrolJobOut]


class PlotIn(BaseModel):
    code: str
    name: str
    variety: str
    area_mu: float
    tree_count: int
    planting_year: int
    location: str = ""


class OperationIn(BaseModel):
    plot_id: int
    operation_type: str
    operator: str = "果农"
    operation_date: str | None = None
    detail: dict = Field(default_factory=dict)
    images: list[str] = Field(default_factory=list)


class PesticideRecordIn(BaseModel):
    plot_id: int
    pesticide_name: str
    cas_no: str | None = None
    dosage: str = ""
    dilution: str = ""
    application_method: str = "叶面喷雾"
    operator: str = "果农"
    apply_time: str | None = None
    days_to_harvest: int | None = None


class BatchIn(BaseModel):
    plot_id: int
    harvest_date: str
    packaging_seq: int = 1
    harvest_at: str | None = None


class BatchEventIn(BaseModel):
    event: str
    at: str | None = None
    operator: str = "果农"


class MaturityCheckIn(BaseModel):
    ripeness: int = Field(ge=0, le=100)
    note: str = ""
    image_url: str | None = None


class ResidueItemIn(BaseModel):
    name: str
    value: str = ""
    unit: str = ""
    limit: str = ""
    passed: bool | None = None


class ResidueTestIn(BaseModel):
    tested_at: str | None = None
    lab: str = ""
    conclusion: str
    items: list[ResidueItemIn] = Field(default_factory=list)
    report_url: str | None = None
    operator: str = "果农"
    note: str = ""


class DemoRecognitionIn(BaseModel):
    pest_class: str
    plot_id: int | None = None
    confidence: float = 0.92
    days_to_harvest: int | None = None
    patrol_id: str | None = None


class RecognitionHandleIn(BaseModel):
    method: str
    pesticide_name: str | None = None
    cas_no: str | None = None
    dosage: str = ""
    dilution: str = ""
    application_method: str = "叶面喷雾"
    operator: str = "果农"
    apply_time: str | None = None
    days_to_harvest: int | None = None
    operation_type: str | None = None
    operation_date: str | None = None
    detail: dict = Field(default_factory=dict)
    images: list[str] = Field(default_factory=list)
    note: str = ""
    actual_class: str | None = None


class VoidIn(BaseModel):
    reason: str = ""
    operator: str = "果农"


class WeatherRegionIn(BaseModel):
    name: str = ""
