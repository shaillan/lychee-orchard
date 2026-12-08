"""OpenAPI 契约冒烟：关键路径不能被重构误删。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ORCHARD_DB", str(Path(tempfile.mkdtemp(prefix="orchard-openapi-")) / "db.sqlite"))
os.environ.setdefault("VISION_PROVIDER", "mock")
os.environ.setdefault("WEATHER_ENABLED", "0")
os.environ.setdefault("AGENT_TRACE", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.main import app  # noqa: E402


REQUIRED_PATHS = {
    "/api/plots",
    "/api/plots/{plot_id}",
    "/api/recognitions",
    "/api/recognitions/{rid}/handle",
    "/api/patrols/{patrol_id}",
    "/api/patrol/jobs",
    "/api/patrol/jobs/{job_id}",
    "/api/patrol/jobs/{job_id}/events",
    "/api/agent/diagnose",
    "/api/agent/runs/{trace_id}",
    "/api/agent/proposals/{proposal_id}/confirm",
    "/api/trace/{code}",
    "/api/admin/usage",
    "/api/admin/tenants",
    "/api/batches",
    "/api/dashboard/summary",
    "/healthz",
    "/readyz",
    "/metrics",
}


class OpenApiContractTest(unittest.TestCase):
    def test_required_paths_exist(self):
        paths = set(app.openapi()["paths"])
        missing = REQUIRED_PATHS - paths
        self.assertFalse(missing, f"OpenAPI 缺少路径：{sorted(missing)}")

    def test_json_routes_have_response_schema(self):
        skip = {
            "/metrics", "/api/batches/{batch_no}/qrcode",
            "/api/dashboard/compliance.csv", "/", "/dashboard", "/trace",
            "/admin", "/api/patrol/jobs/{job_id}/events",
        }
        missing = []
        for path, operations in app.openapi()["paths"].items():
            if path in skip:
                continue
            for method, operation in operations.items():
                if method not in ("get", "post", "put", "delete"):
                    continue
                schema = (operation.get("responses", {}).get("200", {})
                          .get("content", {}).get("application/json", {}).get("schema"))
                if not schema:
                    missing.append(f"{method.upper()} {path}")
        self.assertFalse(missing, f"缺少 response schema：{missing}")


if __name__ == "__main__":
    unittest.main()
