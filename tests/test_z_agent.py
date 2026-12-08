"""Agent 工具层 / 编排器 / API 测试。

文件名以 test_z_ 开头：`unittest discover` 会先跑 test_core.py，
让 backend.db 的临时数据库只初始化一次，避免两个测试模块抢 ORCHARD_DB。
单独运行时也会自己设置临时库。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

# 兼容 Python 装在盘符根目录的机器（sys.prefix == "E:"）：site-packages 会变成
# 盘符相对路径，随 E: 盘记住的当前目录漂移。与 run.py / tools 里的兜底一致。
_site = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "Lib", "site-packages")
if os.path.isdir(_site) and _site not in sys.path:
    sys.path.insert(0, _site)

from PIL import Image

_TMP = tempfile.mkdtemp(prefix="orchard-agent-test-")
os.environ.setdefault("ORCHARD_DB", str(Path(_TMP) / "agent.db"))
os.environ.setdefault("VISION_PROVIDER", "mock")
os.environ.setdefault("WEATHER_ENABLED", "0")
os.environ.setdefault("AGENT_TRACE", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agent.orchestrator import DiagnosisOrchestrator  # noqa: E402
from backend.agent.planner import (  # noqa: E402
    NativeToolCallingPlanner,
    OpenAICompatPlanner,
    PlannerError,
    PlannerProtocolError,
    PlannerReply,
    ScriptedPlanner,
    parse_action,
)
from backend.agent.registry import ToolContext  # noqa: E402
from backend.agent.schemas import ToolCall  # noqa: E402
from backend.agent.tools import build_default_registry  # noqa: E402
from backend import auth, config, observability  # noqa: E402
from backend.db import get_conn, init_db  # noqa: E402
from backend.seed import seed_if_empty  # noqa: E402
from backend.services import knowledge as knowledge_service  # noqa: E402
from backend.services import proposals as proposal_service  # noqa: E402
from backend.services import safety as safety_service  # noqa: E402
from backend.services import users as user_service  # noqa: E402


def _make_plot(conn, code: str) -> int:
    cur = conn.execute(
        "INSERT INTO plots(code,name,variety,area_mu,tree_count,planting_year,location,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (code, code, "妃子笑", 10, 100, 2015, "测试", date.today().isoformat()),
    )
    return cur.lastrowid


def _make_recognition(conn, plot_id: int, cls: str, confidence: float,
                      status: str = "pending", actual_class: str | None = None,
                      note: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO recognitions(plot_id,user_id,image_url,detected_class,confidence,bbox,"
        "suggestion_text,suggestion_json,is_mock,status,actual_class,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (plot_id, "test", "", cls, confidence, "[]", "", "", 1,
         status, actual_class, date.today().isoformat()),
    )
    return cur.lastrowid


class AgentBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        seed_if_empty()
        with get_conn() as conn:
            cls.plot_id = _make_plot(conn, f"AG{os.getpid()}{cls.__name__}")
        tests = [
            ("荔枝炭疽病", 0.82, "pending", None),
            ("荔枝蒂蛀虫", 0.92, "pending", None),
            ("无法判断", 0.3, "pending", None),
            ("荔枝炭疽病", 0.55, "pending", None),
            ("荔枝蒂蛀虫", 0.92, "handled", None),
            ("无法判断", 0.3, "pending", "荔枝蒂蛀虫"),
        ]
        with get_conn() as conn:
            cls.ids = [
                _make_recognition(conn, cls.plot_id, *row)
                for row in tests
            ]

    def registry(self):
        return build_default_registry()


class ServiceTest(AgentBase):
    def test_safety_and_errors(self):
        with get_conn() as conn:
            cls = "荔枝炭疽病"
            # 造一条 20 天前施用、间隔期 10 天的记录
            conn.execute(
                "INSERT INTO pesticide_records(plot_id,pesticide_name,cas_no,dosage,dilution,"
                "application_method,operator,apply_time,safe_interval_days,target_pest,"
                "days_to_harvest,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.plot_id, "代森锰锌", "8018-01-7", "", "", "叶面喷雾", "测试",
                 (date.today() - timedelta(days=20)).isoformat(), 10, cls, None,
                 date.today().isoformat()),
            )
            safe = safety_service.check_safety(
                conn, self.plot_id, date.today().isoformat())
            self.assertTrue(safe["safe"])
            near = safety_service.check_safety(
                conn, self.plot_id, (date.today() - timedelta(days=19)).isoformat())
            self.assertFalse(near["safe"])
            with self.assertRaises(safety_service.SafetyDateError):
                safety_service.parse_date("2026/01/01")
            with self.assertRaises(safety_service.UnknownPesticideError):
                safety_service.resolve_pesticide("不存在的药")

    def test_knowledge_alias_and_symptom(self):
        self.assertEqual(knowledge_service.search_knowledge("蒂蛀虫")[0]["name"], "荔枝蒂蛀虫")
        items = knowledge_service.search_knowledge("褐色凹陷病斑")
        self.assertTrue(any(item["name"] == "荔枝炭疽病" for item in items))


class RegistryTest(AgentBase):
    def test_unknown_and_bad_args(self):
        reg = self.registry()
        ctx = ToolContext("t", max_total_calls=8)
        res = reg.execute(ToolCall(call_id="1", tool="nope", args={}), ctx)
        self.assertFalse(res.ok)
        self.assertEqual(res.error.code, "unknown_tool")
        res = reg.execute(ToolCall(call_id="2", tool="get_recognition", args={"recognition_id": "x"}), ctx)
        self.assertFalse(res.ok)
        self.assertEqual(res.error.code, "invalid_args")

    def test_max_calls(self):
        reg = self.registry()
        ctx = ToolContext("t", max_total_calls=1)
        first = reg.execute(ToolCall(call_id="1", tool="get_recognition",
                                     args={"recognition_id": 1}), ctx)
        self.assertTrue(first.ok)
        second = reg.execute(ToolCall(call_id="2", tool="get_recognition",
                                      args={"recognition_id": 1}), ctx)
        self.assertFalse(second.ok)
        self.assertEqual(second.error.code, "max_calls_exceeded")


class ToolTest(AgentBase):
    def test_get_recognition_rebuilds_empty_suggestion(self):
        reg = self.registry()
        ctx = ToolContext("t", max_total_calls=8)
        res = reg.execute(ToolCall(call_id="1", tool="get_recognition",
                                   args={"recognition_id": self.ids[0]}), ctx)
        self.assertTrue(res.ok)
        self.assertEqual(res.data["detected_class"], "荔枝炭疽病")
        self.assertTrue(res.data["suggestion"]["recommended_action"])

    def test_pesticides_filtered_by_days(self):
        reg = self.registry()
        ctx = ToolContext("t", max_total_calls=8)
        near = reg.execute(ToolCall(call_id="1", tool="get_pesticides",
                                    args={"pest_class": "荔枝炭疽病", "days_to_harvest": 5}), ctx)
        far = reg.execute(ToolCall(call_id="2", tool="get_pesticides",
                                   args={"pest_class": "荔枝炭疽病", "days_to_harvest": 30}), ctx)
        self.assertTrue(near.ok and far.ok)
        self.assertLess(len(near.data["pesticides"]), len(far.data["pesticides"]))

    def test_weather_disabled(self):
        reg = self.registry()
        res = reg.execute(ToolCall(call_id="1", tool="get_weather_risk", args={}),
                          ToolContext("t"))
        self.assertTrue(res.ok)
        self.assertFalse(res.data["available"])

    def test_proposal_does_not_write(self):
        reg = self.registry()
        ctx = ToolContext("t", max_total_calls=8)
        with get_conn() as conn:
            before = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        res = reg.execute(ToolCall(call_id="1", tool="propose_pesticide_record",
                                   args={"plot_id": self.plot_id,
                                         "pesticide_name": "代森锰锌",
                                         "days_to_harvest": 30}), ctx)
        with get_conn() as conn:
            after = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        self.assertTrue(res.ok)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(before, after)

    def test_proposal_blocked_by_short_interval(self):
        reg = self.registry()
        res = reg.execute(ToolCall(call_id="1", tool="propose_pesticide_record",
                                   args={"plot_id": self.plot_id,
                                         "pesticide_name": "代森锰锌",
                                         "days_to_harvest": 1}), ToolContext("t"))
        self.assertTrue(res.ok)
        self.assertFalse(res.data["allowed"])
        self.assertIn("安全间隔期", res.data["blocked_reason"])


class PlannerTest(AgentBase):
    def test_parse_invalid(self):
        with self.assertRaises(PlannerProtocolError):
            parse_action("not json")

    def test_scripted_exhausted(self):
        planner = ScriptedPlanner(["{\"action\":\"final\",\"answer\":{\"summary\":\"ok\"}}"])
        planner.complete([])
        with self.assertRaises(PlannerError):
            planner.complete([])

    def test_openai_compat_transport_usage(self):
        class Resp:
            status_code = 200

            def json(self):
                return {
                    "model": "fake-model",
                    "choices": [{"message": {"content": "{}"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }

        planner = OpenAICompatPlanner(
            api_key="test", base_url="http://example.invalid", model="fake-model",
            transport=lambda payload: Resp(),
        )
        reply = planner.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(reply.content, "{}")
        self.assertEqual(reply.usage["total_tokens"], 15)
        self.assertEqual(reply.model, "fake-model")

    def test_native_tool_call_adapter(self):
        captured = {}

        class Resp:
            status_code = 200

            def json(self):
                return {
                    "model": "fake-native",
                    "choices": [{"message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "get_pesticides",
                                "arguments": json.dumps({
                                    "pest_class": "荔枝炭疽病",
                                    "days_to_harvest": 30,
                                }, ensure_ascii=False),
                            },
                        }],
                    }}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
                }

        def transport(payload):
            captured.update(payload)
            return Resp()

        planner = NativeToolCallingPlanner(
            self.registry(), api_key="test", base_url="http://example.invalid",
            model="fake-native", transport=transport,
        )
        reply = planner.complete([{"role": "user", "content": "诊断"}])
        action = parse_action(reply.content)
        self.assertEqual(action.action, "tool")
        self.assertEqual(action.tool, "get_pesticides")
        self.assertEqual(action.args["days_to_harvest"], 30)
        self.assertEqual(reply.tool_call_id, "call_1")
        self.assertEqual(reply.assistant_message["tool_calls"][0]["id"], "call_1")
        self.assertEqual(reply.usage["total_tokens"], 12)
        self.assertEqual(captured["tool_choice"], "auto")
        self.assertTrue(any(
            t["function"]["name"] == "get_pesticides" for t in captured["tools"]
        ))


class OrchestratorTest(AgentBase):
    def _run(self, script, rid=None, **kwargs):
        return DiagnosisOrchestrator(
            self.registry(), ScriptedPlanner(script), trace_enabled=False,
        ).run(rid or self.ids[0], **kwargs)

    def test_pesticide_happy_path(self):
        cls = "荔枝炭疽病"
        res = self._run([
            {"action": "tool", "tool": "get_pesticides",
             "args": {"pest_class": cls, "days_to_harvest": 30}},
            {"action": "final", "answer": {
                "summary": "可选用药。", "recommended_action": "pesticide",
                "pest_class": cls, "citations": [f"knowledge:{cls}"], "warnings": [],
            }},
        ], days_to_harvest=30)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.answer.recommended_action, "pesticide")
        self.assertTrue(res.answer.pesticides)

    def test_short_interval_downgrades(self):
        cls = "荔枝炭疽病"
        res = self._run([
            {"action": "tool", "tool": "get_pesticides",
             "args": {"pest_class": cls, "days_to_harvest": 5}},
            {"action": "final", "answer": {
                "summary": "用药。", "recommended_action": "pesticide",
                "pest_class": cls, "citations": [], "warnings": [],
            }},
        ], days_to_harvest=5)
        self.assertIn(res.answer.recommended_action, {"operation", "none"})
        self.assertEqual(res.answer.pesticides, [])
        self.assertTrue(any("安全间隔期" in w for w in res.answer.warnings))

    def test_invalid_json_falls_back(self):
        res = self._run(["not json", "still not json"])
        self.assertEqual(res.status, "degraded")
        self.assertTrue(res.fallback_used)
        self.assertEqual(res.fallback_reason, "planner_protocol_error")

    def test_max_steps_falls_back(self):
        script = [
            {"action": "tool", "tool": "search_knowledge", "args": {"query": "炭疽"}},
            {"action": "tool", "tool": "search_knowledge", "args": {"query": "炭疽"}},
        ]
        res = self._run(script, max_steps=1)
        self.assertEqual(res.status, "max_steps")
        self.assertEqual(res.fallback_reason, "max_steps")

    def test_proposal_stops_and_no_write(self):
        with get_conn() as conn:
            before = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        res = self._run([
            {"action": "tool", "tool": "propose_pesticide_record",
             "args": {"plot_id": self.plot_id, "pesticide_name": "代森锰锌",
                      "days_to_harvest": 30}},
        ])
        with get_conn() as conn:
            after = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        self.assertEqual(res.status, "ok")
        self.assertIsNotNone(res.answer.proposal)
        self.assertTrue(res.answer.proposal.requires_confirmation)
        self.assertEqual(before, after)

    def test_low_confidence_cancels_pesticide(self):
        cls = "荔枝炭疽病"
        res = self._run([
            {"action": "tool", "tool": "get_pesticides",
             "args": {"pest_class": cls, "days_to_harvest": 30}},
            {"action": "final", "answer": {
                "summary": "用药。", "recommended_action": "pesticide",
                "pest_class": cls, "citations": [], "warnings": [],
            }},
        ], rid=self.ids[3], days_to_harvest=30)
        self.assertNotEqual(res.answer.recommended_action, "pesticide")
        self.assertEqual(res.answer.pesticides, [])

    def test_parse_action(self):
        action = parse_action('```json\n{"action":"final","answer":{"summary":"ok"}}\n```')
        self.assertEqual(action.action, "final")

    def test_parse_action_strips_glm_thinking(self):
        content = (
            '<think>示例：{"action":"tool","tool":"get_pesticides","args":{}}</think>'
            '<answer><|begin_of_box|>{"action":"final","answer":'
            '{"summary":"ok","recommended_action":"none"}}<|end_of_box|></answer>'
        )
        action = parse_action(content)
        self.assertEqual(action.action, "final")
        self.assertEqual(action.answer.summary, "ok")

    def test_native_message_flow_uses_tool_role(self):
        class NativePlanner:
            mode = "native"

            def __init__(self):
                self.calls = 0
                self.histories = []

            def complete(self, messages, *, timeout=None):
                self.histories.append([dict(m) for m in messages])
                self.calls += 1
                if self.calls == 1:
                    return PlannerReply(
                        content=json.dumps({
                            "action": "tool", "tool": "get_pesticides",
                            "args": {"pest_class": "荔枝炭疽病", "days_to_harvest": 30},
                        }, ensure_ascii=False),
                        assistant_message={
                            "role": "assistant", "content": None,
                            "tool_calls": [{
                                "id": "call_1", "type": "function",
                                "function": {"name": "get_pesticides",
                                             "arguments": "{}"},
                            }],
                        },
                        tool_call_id="call_1",
                    )
                return PlannerReply(
                    content=json.dumps({"action": "final", "answer": {
                        "summary": "用药。", "recommended_action": "pesticide",
                        "pest_class": "荔枝炭疽病",
                        "citations": ["knowledge:荔枝炭疽病"], "warnings": [],
                    }}, ensure_ascii=False),
                )

        planner = NativePlanner()
        res = DiagnosisOrchestrator(
            self.registry(), planner, trace_enabled=False,
        ).run(self.ids[0], days_to_harvest=30)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.answer.recommended_action, "pesticide")
        second_history = planner.histories[1]
        self.assertTrue(any(
            m.get("role") == "assistant" and m.get("tool_calls") for m in second_history
        ))
        self.assertTrue(any(
            m.get("role") == "tool" and m.get("tool_call_id") == "call_1"
            for m in second_history
        ))


class ProposalFlowTest(AgentBase):
    def _make(self, rid=None, days=30):
        res = DiagnosisOrchestrator(
            self.registry(),
            ScriptedPlanner([{
                "action": "tool", "tool": "propose_pesticide_record",
                "args": {"plot_id": self.plot_id, "pesticide_name": "代森锰锌",
                         "days_to_harvest": days},
            }]),
            trace_enabled=False,
        ).run(rid or self.ids[0], days_to_harvest=days)
        self.assertIsNotNone(res.answer.proposal)
        return res.answer.proposal

    def test_confirm_writes_once_and_is_idempotent(self):
        proposal = self._make()
        self.assertTrue(proposal.proposal_id)
        with get_conn() as conn:
            before = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        first = proposal_service.confirm_proposal(proposal.proposal_id, actor="测试员")
        with get_conn() as conn:
            after = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
            rec = conn.execute("SELECT status, pesticide_record_id FROM recognitions WHERE id=?",
                               (self.ids[0],)).fetchone()
        self.assertEqual(after, before + 1)
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(rec["status"], "handled")
        self.assertEqual(rec["pesticide_record_id"], first["pesticide_record_id"])
        second = proposal_service.confirm_proposal(proposal.proposal_id, actor="测试员")
        self.assertTrue(second.get("idempotent"))
        with get_conn() as conn:
            final = conn.execute("SELECT COUNT(*) c FROM pesticide_records").fetchone()["c"]
        self.assertEqual(final, after)

    def test_reject_blocks_confirm(self):
        proposal = self._make(self.ids[1])
        rejected = proposal_service.reject_proposal(proposal.proposal_id, note="不使用")
        self.assertEqual(rejected["status"], "rejected")
        with self.assertRaises(proposal_service.ProposalStateError):
            proposal_service.confirm_proposal(proposal.proposal_id)

    def test_expired_and_blocked_are_persisted(self):
        with get_conn() as conn:
            rid = _make_recognition(conn, self.plot_id, "荔枝炭疽病", 0.9)
        expired = self._make(rid)
        with get_conn() as conn:
            conn.execute("UPDATE agent_proposals SET expires_at='2000-01-01T00:00:00' "
                         "WHERE proposal_id=?", (expired.proposal_id,))
        with self.assertRaises(proposal_service.ProposalExpiredError):
            proposal_service.confirm_proposal(expired.proposal_id)
        self.assertEqual(proposal_service.get_proposal(expired.proposal_id)["status"], "expired")

        with get_conn() as conn:
            rid2 = _make_recognition(conn, self.plot_id, "荔枝炭疽病", 0.9)
        blocked = self._make(rid2)
        with get_conn() as conn:
            conn.execute("UPDATE agent_proposals SET harvest_date=? WHERE proposal_id=?",
                         (date.today().isoformat(), blocked.proposal_id))
        with self.assertRaises(proposal_service.ProposalBlockedError):
            proposal_service.confirm_proposal(blocked.proposal_id)
        self.assertEqual(proposal_service.get_proposal(blocked.proposal_id)["status"], "blocked")


class PatrolJobTest(AgentBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi.testclient import TestClient
        from backend.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _jpeg(self, color="green") -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), color).save(buf, format="JPEG")
        return buf.getvalue()

    def test_job_runs_in_background(self):
        res = self.client.post(
            "/api/patrol/jobs",
            files=[
                ("files", ("a.jpg", self._jpeg(), "image/jpeg")),
                ("files", ("b.jpg", self._jpeg("brown"), "image/jpeg")),
            ],
            data={"plot_id": str(self.plot_id), "force": "true"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        job = res.json()
        self.assertIn(job["status"], {"queued", "running"})
        job_id = job["job_id"]
        deadline = time.time() + 30
        while time.time() < deadline:
            body = self.client.get(f"/api/patrol/jobs/{job_id}").json()
            if body["status"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.1)
        self.assertEqual(body["status"], "succeeded", body)
        self.assertEqual(body["total"], 2)
        self.assertEqual(body["done"], 2)
        self.assertEqual(len(body["results"]), 2)
        self.assertIsNotNone(body["report"])
        self.assertEqual(body["report"]["patrol_id"], job["patrol_id"])
        report = self.client.get(f"/api/patrols/{job['patrol_id']}")
        self.assertEqual(report.status_code, 200, report.text)

    def test_unknown_job(self):
        self.assertEqual(self.client.get("/api/patrol/jobs/pj_nope").status_code, 404)


class TenantAuthTest(AgentBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi.testclient import TestClient
        from backend.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        self._old = (config.AUTH_ENABLED, config.JWT_SECRET, config.JWT_ISSUER)
        config.AUTH_ENABLED, config.JWT_SECRET = True, "test-tenant-secret-0123456789abcdef"
        config.JWT_ISSUER = "lychee-orchard-test"

    def tearDown(self):
        config.AUTH_ENABLED, config.JWT_SECRET, config.JWT_ISSUER = self._old

    def _headers(self, tenant: str) -> dict:
        token = auth.create_token(tenant, subject=f"user-{tenant}", role="farmer", user_id=1)
        return {"Authorization": f"Bearer {token}"}

    def test_requires_token_and_public_paths(self):
        self.assertEqual(self.client.get("/api/plots").status_code, 401)
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/api/pests").status_code, 200)

    def test_tenant_databases_are_isolated(self):
        a_headers = self._headers("tenant-a")
        b_headers = self._headers("tenant-b")
        created = self.client.post("/api/plots", headers=a_headers, json={
            "code": "TA-01", "name": "A 地块", "variety": "妃子笑",
            "area_mu": 10, "tree_count": 100, "planting_year": 2015,
            "location": "测试",
        })
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["code"], "TA-01")

        a_plots = self.client.get("/api/plots", headers=a_headers).json()
        b_plots = self.client.get("/api/plots", headers=b_headers).json()
        self.assertTrue(any(p["code"] == "TA-01" for p in a_plots))
        self.assertFalse(any(p["code"] == "TA-01" for p in b_plots))

        # 公开溯源页允许带 tenant 查询，不应被鉴权拦截
        public = self.client.get("/api/trace/not-exist?tenant=tenant-a")
        self.assertEqual(public.status_code, 404, public.text)

        # 租户开通是管理员接口
        farmer = self.client.get("/api/admin/tenants", headers=a_headers)
        self.assertEqual(farmer.status_code, 403)
        admin_token = auth.create_token("default", subject="admin", role="admin")
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        created_tenant = self.client.post(
            "/api/admin/tenants", headers=admin_headers,
            json={"tenant_id": "tenant-c", "seed_demo": False},
        )
        self.assertEqual(created_tenant.status_code, 200, created_tenant.text)
        listing = self.client.get("/api/admin/tenants", headers=admin_headers)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertTrue(any(
            t["tenant_id"] == "tenant-c" for t in listing.json()["tenants"]
        ))

    def test_users_in_same_tenant_only_see_own_plots(self):
        user_service.create_user("tenant-e", "u1", "secret123", role="farmer")
        user_service.create_user("tenant-e", "u2", "secret123", role="farmer")

        def login(name):
            res = self.client.post("/api/auth/login", json={
                "tenant_id": "tenant-e", "username": name, "password": "secret123"})
            self.assertEqual(res.status_code, 200, res.text)
            return {"Authorization": "Bearer " + res.json()["access_token"]}

        u1, u2 = login("u1"), login("u2")
        created = self.client.post("/api/plots", headers=u1, json={
            "code": "UE-01", "name": "u1 地块", "variety": "妃子笑",
            "area_mu": 5, "tree_count": 50, "planting_year": 2018,
            "location": "测试",
        })
        self.assertEqual(created.status_code, 200, created.text)
        self.assertTrue(any(p["code"] == "UE-01"
                            for p in self.client.get("/api/plots", headers=u1).json()))
        self.assertFalse(any(p["code"] == "UE-01"
                             for p in self.client.get("/api/plots", headers=u2).json()))

        admin = auth.create_token("tenant-e", subject="admin", role="admin", user_id=999)
        admin_headers = {"Authorization": "Bearer " + admin}
        admin_plots = self.client.get("/api/plots", headers=admin_headers).json()
        self.assertTrue(any(p["code"] == "UE-01" for p in admin_plots))

        u1_dash = self.client.get("/api/dashboard/summary", headers=u1).json()
        u2_dash = self.client.get("/api/dashboard/summary", headers=u2).json()
        admin_dash = self.client.get("/api/dashboard/summary", headers=admin_headers).json()
        self.assertEqual(u1_dash["plots"], 1)
        self.assertEqual(u2_dash["plots"], 0)
        self.assertEqual(admin_dash["plots"], 1)
        u1_todo = self.client.get("/api/todos", headers=u1).json()
        u2_todo = self.client.get("/api/todos", headers=u2).json()
        self.assertTrue(u1_todo)
        self.assertFalse(any("UE-01" in str(t) for t in u2_todo))

    def test_plot_assignment_and_transfer(self):
        user_service.create_user("tenant-f", "owner", "secret123", role="farmer")
        tech = user_service.create_user("tenant-f", "tech", "secret123", role="technician")
        other = user_service.create_user("tenant-f", "other", "secret123", role="farmer")
        admin = auth.create_token("tenant-f", subject="admin", role="admin", user_id=999)
        admin_headers = {"Authorization": "Bearer " + admin}

        def login(name):
            res = self.client.post("/api/auth/login", json={
                "tenant_id": "tenant-f", "username": name, "password": "secret123"})
            self.assertEqual(res.status_code, 200, res.text)
            return {"Authorization": "Bearer " + res.json()["access_token"]}

        owner_headers, tech_headers, other_headers = (
            login("owner"), login("tech"), login("other"))
        created = self.client.post("/api/plots", headers=owner_headers, json={
            "code": "TF-01", "name": "owner 地块", "variety": "妃子笑",
            "area_mu": 5, "tree_count": 50, "planting_year": 2018, "location": "测试",
        })
        self.assertEqual(created.status_code, 200, created.text)
        plot_id = created.json()["id"]

        assigned = self.client.post(
            f"/api/admin/plots/{plot_id}/assign", headers=admin_headers,
            json={"user_id": tech["id"]})
        self.assertEqual(assigned.status_code, 200, assigned.text)
        tech_plots = self.client.get("/api/plots", headers=tech_headers).json()
        self.assertTrue(any(p["code"] == "TF-01" for p in tech_plots))
        self.assertFalse(any(p["code"] == "TF-01"
                             for p in self.client.get("/api/plots", headers=other_headers).json()))

        transferred = self.client.post(
            f"/api/admin/plots/{plot_id}/transfer", headers=admin_headers,
            json={"user_id": other["id"]})
        self.assertEqual(transferred.status_code, 200, transferred.text)
        self.assertFalse(any(p["code"] == "TF-01"
                             for p in self.client.get("/api/plots", headers=owner_headers).json()))
        self.assertTrue(any(p["code"] == "TF-01"
                            for p in self.client.get("/api/plots", headers=other_headers).json()))

    def test_login_lockout(self):
        user_service.create_user("tenant-g", "lockuser", "secret123", role="farmer")
        for _ in range(5):
            res = self.client.post("/api/auth/login", json={
                "tenant_id": "tenant-g", "username": "lockuser", "password": "wrong-pass",
            })
            self.assertEqual(res.status_code, 401)
        locked = self.client.post("/api/auth/login", json={
            "tenant_id": "tenant-g", "username": "lockuser", "password": "wrong-pass",
        })
        self.assertEqual(locked.status_code, 429)
        self.assertTrue(locked.headers.get("Retry-After"))
        still = self.client.post("/api/auth/login", json={
            "tenant_id": "tenant-g", "username": "lockuser", "password": "secret123",
        })
        self.assertEqual(still.status_code, 429)

    def test_login_refresh_and_logout(self):
        user_service.create_user("tenant-d", "farmer", "secret123", role="farmer")
        login = self.client.post("/api/auth/login", json={
            "tenant_id": "tenant-d", "username": "farmer", "password": "secret123",
        })
        self.assertEqual(login.status_code, 200, login.text)
        tokens = login.json()
        self.assertTrue(tokens["access_token"])
        self.assertTrue(tokens["refresh_token"])

        me = self.client.get("/api/auth/me", headers={
            "Authorization": f"Bearer {tokens['access_token']}"})
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json()["username"], "farmer")

        refreshed = self.client.post("/api/auth/refresh", json={
            "tenant_id": "tenant-d", "refresh_token": tokens["refresh_token"]})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        new_tokens = refreshed.json()
        self.assertNotEqual(new_tokens["refresh_token"], tokens["refresh_token"])

        reused = self.client.post("/api/auth/refresh", json={
            "tenant_id": "tenant-d", "refresh_token": tokens["refresh_token"]})
        self.assertEqual(reused.status_code, 401)

        logout = self.client.post("/api/auth/logout", json={
            "tenant_id": "tenant-d", "refresh_token": new_tokens["refresh_token"]})
        self.assertEqual(logout.status_code, 200, logout.text)
        after = self.client.post("/api/auth/refresh", json={
            "tenant_id": "tenant-d", "refresh_token": new_tokens["refresh_token"]})
        self.assertEqual(after.status_code, 401)


class AgentApiTest(AgentBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi.testclient import TestClient
        from backend.main import app
        from backend.agent.router import get_orchestrator

        cls._app = app
        cls._old_override = app.dependency_overrides.get(get_orchestrator)
        cls.client = TestClient(app)
        cls.client.__enter__()

        def build():
            return DiagnosisOrchestrator(
                build_default_registry(),
                ScriptedPlanner([
                    {"action": "final", "answer": {
                        "summary": "请人工复核。", "recommended_action": "none",
                        "pest_class": "荔枝炭疽病", "citations": [], "warnings": [],
                    }},
                ]),
                trace_enabled=False,
            )

        app.dependency_overrides[get_orchestrator] = build

    @classmethod
    def tearDownClass(cls):
        from backend.agent.router import get_orchestrator
        cls.client.__exit__(None, None, None)
        if cls._old_override is None:
            cls._app.dependency_overrides.pop(get_orchestrator, None)
        else:
            cls._app.dependency_overrides[get_orchestrator] = cls._old_override

    def test_diagnose_ok(self):
        res = self.client.post("/api/agent/diagnose", json={
            "recognition_id": self.ids[0], "include_trace": True,
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["trace_id"])
        self.assertTrue(body["tool_calls"])
        run = self.client.get(f"/api/agent/runs/{body['trace_id']}")
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(run.json()["trace_id"], body["trace_id"])
        self.assertTrue(run.json()["steps"])

    def test_proposal_endpoints(self):
        res = DiagnosisOrchestrator(
            build_default_registry(),
            ScriptedPlanner([{
                "action": "tool", "tool": "propose_pesticide_record",
                "args": {"plot_id": self.plot_id, "pesticide_name": "代森锰锌",
                         "days_to_harvest": 30},
            }]),
            trace_enabled=False,
        ).run(self.ids[0], days_to_harvest=30)
        proposal_id = res.answer.proposal.proposal_id
        self.assertTrue(proposal_id)
        detail = self.client.get(f"/api/agent/proposals/{proposal_id}")
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["proposal_id"], proposal_id)
        confirmed = self.client.post(
            f"/api/agent/proposals/{proposal_id}/confirm", json={"actor": "测试员"})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["status"], "confirmed")
        again = self.client.post(
            f"/api/agent/proposals/{proposal_id}/confirm", json={"actor": "测试员"})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertTrue(again.json().get("idempotent"))

    def test_not_found(self):
        res = self.client.post("/api/agent/diagnose", json={"recognition_id": 999999})
        self.assertEqual(res.status_code, 404)

    def test_invalid_body(self):
        res = self.client.post("/api/agent/diagnose", json={"recognition_id": 0})
        self.assertEqual(res.status_code, 422)


class ObservabilityTest(AgentBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi.testclient import TestClient
        from backend.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        observability.metrics.reset()

    def test_metrics_and_request_id(self):
        observability.metrics.on_vision_call({
            "purpose": "first", "status": "ok", "model": "fake",
            "latency_ms": 120, "total_tokens": 30, "image_pixels": 1000,
        })
        observability.metrics.on_agent_event({"event": "run_start", "trace_id": "t1"})
        observability.metrics.on_agent_event({"event": "final", "trace_id": "t1"})
        plots = self.client.get("/api/plots")
        self.assertTrue(plots.headers.get("X-Request-ID"))
        res = self.client.get("/metrics")
        self.assertEqual(res.status_code, 200)
        self.assertIn("orchard_vision_calls_total", res.text)
        self.assertIn("orchard_agent_runs_total", res.text)
        self.assertIn("orchard_http_requests_total", res.text)

    def test_error_envelope_health_and_optional_auth(self):
        res = self.client.get("/api/patrols/patrol-none-99")
        self.assertEqual(res.status_code, 404)
        body = res.json()
        self.assertEqual(body["code"], "not_found")
        self.assertIn("巡园", body["detail"])
        self.assertTrue(body["request_id"])
        health = self.client.get("/healthz")
        self.assertEqual(health.json()["status"], "ok")
        self.assertEqual(health.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(health.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(self.client.get("/readyz").json()["status"], "ready")

        old_enabled, old_key = config.AUTH_ENABLED, config.ADMIN_API_KEY
        config.AUTH_ENABLED, config.ADMIN_API_KEY = True, "test-key"
        try:
            self.assertEqual(self.client.get("/metrics").status_code, 401)
            ok = self.client.get("/metrics", headers={"X-API-Key": "test-key"})
            self.assertEqual(ok.status_code, 200)
        finally:
            config.AUTH_ENABLED, config.ADMIN_API_KEY = old_enabled, old_key

    def test_admin_usage_reads_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            vision_log = Path(tmp) / "vision.jsonl"
            agent_log = Path(tmp) / "agent.jsonl"
            now = date.today().isoformat() + "T10:00:00"
            vision_log.write_text(json.dumps({
                "ts": now, "purpose": "first", "status": "ok", "model": "fake",
                "latency_ms": 100, "prompt_tokens": 10, "completion_tokens": 5,
                "total_tokens": 15, "image_pixels": 2000,
            }) + "\n", encoding="utf-8")
            agent_log.write_text(
                json.dumps({"ts": now, "event": "run_start", "trace_id": "a"}) + "\n" +
                json.dumps({"ts": now, "event": "tool", "trace_id": "a", "tool": "get_pesticides",
                            "latency_ms": 5, "result_summary": {"ok": True}}) + "\n",
                encoding="utf-8",
            )
            old_v, old_a = config.VISION_METRICS_LOG, config.AGENT_TRACE_LOG
            config.VISION_METRICS_LOG, config.AGENT_TRACE_LOG = str(vision_log), str(agent_log)
            try:
                res = self.client.get("/api/admin/usage?days=1")
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["vision"]["calls"], 1)
                self.assertEqual(body["vision"]["tokens"]["total_tokens"], 15)
                self.assertEqual(body["agent"]["runs"], 1)
                self.assertEqual(body["agent"]["by_tool"]["get_pesticides"], 1)
            finally:
                config.VISION_METRICS_LOG, config.AGENT_TRACE_LOG = old_v, old_a


if __name__ == "__main__":
    unittest.main()
