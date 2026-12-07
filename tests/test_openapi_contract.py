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


if __name__ == "__main__":
    unittest.main()
