"""Unit and loopback tests for the parity harness. Run: uv run python -m unittest discover -s tests -v"""

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paritylib import config, modelcache, normalize  # noqa: E402
from paritylib.redact import Redactor  # noqa: E402
from paritylib.replay import Bindings  # noqa: E402
from paritylib.routes import RouteIndex  # noqa: E402


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RedactorTest(unittest.TestCase):
    def test_known_secret_raw_and_base64(self):
        r = Redactor(known={"console_password": "hunter22"})
        b64 = base64.b64encode(b"hunter22").decode()
        self.assertEqual(r.json({"password": b64}), {"password": "{{secret:console_password:b64}}"})
        self.assertEqual(r.text("x hunter22 y"), "x {{secret:console_password}} y")

    def test_sensitive_keys_are_stable_placeholders(self):
        r = Redactor(known={})
        a = r.json({"token": "app-abcdefghijklmnopqrstuvwx", "total_tokens": 12, "prompt_tokens": 3})
        b = r.json({"token": "app-abcdefghijklmnopqrstuvwx"})
        self.assertRegex(a["token"], r"^\{\{secret:h:[0-9a-f]{12}\}\}$")
        self.assertEqual(a["token"], b["token"])
        self.assertEqual(a["total_tokens"], 12)
        self.assertEqual(r.header("Authorization", "Bearer app-abcdefghijklmnopqrstuvwx"), f"Bearer {a['token']}")


class NormalizeTest(unittest.TestCase):
    def setUp(self):
        self.rules = normalize.load_rules()

    def test_python_sets_in_messages_are_sorted(self):
        canon = normalize.Canon(self.rules)
        a = canon.text("App mode is not in the supported list: {'chat', 'agent', 'agent-chat'}")
        b = canon.text("App mode is not in the supported list: {'agent-chat', 'agent', 'chat'}")
        self.assertEqual(a, b)
        self.assertEqual(canon.text("one: {'advanced-chat'}"), "one: {'advanced-chat'}")

    def test_cross_references_survive(self):
        u1, u2, u3 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
        rec = {"status": 200, "headers": {}, "body": {"kind": "json", "value": {"id": u1, "parent": u1, "created_at": 1}}}
        same = {"status": 200, "headers": {}, "body": {"kind": "json", "value": {"id": u2, "parent": u2, "created_at": 2}}}
        broken = {"status": 200, "headers": {}, "body": {"kind": "json", "value": {"id": u2, "parent": u3, "created_at": 2}}}

        def norm(resp):
            return normalize.normalize_response(resp, normalize.Canon(self.rules), self.rules)

        self.assertEqual(normalize.diff(norm(rec), norm(same)), [])
        self.assertTrue(normalize.diff(norm(rec), norm(broken)))

    def test_ping_events_dropped(self):
        body = {"kind": "sse", "events": [{"data": {"event": "ping"}}, {"data": {"event": "message", "answer": "a"}}]}
        out = normalize.normalize_body(body, normalize.Canon(self.rules), self.rules)
        self.assertEqual(len(out["events"]), 1)

    def test_ping_events_kept_where_pings_are_measured(self):
        body = {"kind": "sse", "events": [{"event": "ping"}, {"data": {"event": "message", "answer": "a"}}]}
        kept = normalize.for_request(self.rules, "POST", "/v1/workflows/run", "ping:workflow")
        self.assertEqual(len(normalize.normalize_body(body, normalize.Canon(kept), kept)["events"]), 2)
        other = normalize.for_request(self.rules, "POST", "/v1/workflows/run", "workflow:run")
        self.assertEqual(len(normalize.normalize_body(body, normalize.Canon(other), other)["events"]), 1)


class BindingsTest(unittest.TestCase):
    def test_learn_inside_strings_and_placeholders(self):
        rules = normalize.load_rules()
        b = Bindings(rules)
        rec_id, act_id = "11111111-1111-4111-8111-111111111111", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        b.learn({"url": f"http://x/activate?token={rec_id}&e=1", "token": "{{secret:h:0123456789ab}}"},
                {"url": f"http://x/activate?token={act_id}&e=1", "token": "app-REALREALREALREALREALREA"})
        self.assertEqual(b.apply(f"/apps/{rec_id}"), f"/apps/{act_id}")
        self.assertEqual(b.apply("Bearer {{secret:h:0123456789ab}}"), "Bearer app-REALREALREALREALREALREA")

    def test_learn_when_string_also_holds_the_run_nonce(self):
        b = Bindings(normalize.load_rules())
        b.add("n0000000001", "n9999999999")  # replay starts with recorded nonce -> new nonce
        rec_tok, act_tok = "11111111-1111-4111-8111-111111111111", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        b.learn({"url": f"/activate?email=parity-n0000000001%40example.com&token={rec_tok}"},
                {"url": f"/activate?email=parity-n9999999999%40example.com&token={act_tok}"})
        self.assertEqual(b.apply(rec_tok), act_tok)


class BindingsListAlignmentTest(unittest.TestCase):
    def test_lists_are_aligned_by_content_not_position(self):
        b = Bindings(normalize.load_rules())
        b.add("n0000000001", "n9999999999")
        owner_rec, owner_act = "11111111-1111-4111-8111-111111111111", "11111111-1111-4111-8111-111111111111"
        new_rec, new_act = "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
        recorded = [{"id": new_rec, "email": "parity-n0000000001@example.com"}, {"id": owner_rec, "email": "boss@example.com"}]
        actual = [{"id": owner_act, "email": "boss@example.com"}, {"id": new_act, "email": "parity-n9999999999@example.com"}]
        b.learn(recorded, actual)
        self.assertEqual(b.apply(f"/members/{new_rec}"), f"/members/{new_act}")

    def test_placeholder_resolves_through_vault_to_learned_value(self):
        token_rec, token_act = "44444444-4444-4444-8444-444444444444", "55555555-5555-4555-8555-555555555555"
        b = Bindings(normalize.load_rules(), vault={"{{secret:h:aaaaaaaaaaaa}}": token_rec})
        b.learn({"url": f"/activate?token={token_rec}"}, {"url": f"/activate?token={token_act}"})
        self.assertEqual(b.apply("{{secret:h:aaaaaaaaaaaa}}"), token_act)


class ModelCacheTest(unittest.TestCase):
    def test_volatile_fields_do_not_change_key(self):
        rules = modelcache.load_rules()

        def key(ts, user):
            body = {"model": "m", "user": user, "stream_options": {"include_usage": True},
                    "messages": [{"role": "user", "content": f"Now is {ts}. Question?"}]}
            return modelcache.cache_key(modelcache.normalize_request("POST", "chat/completions", json.dumps(body).encode(), rules))

        self.assertEqual(key("2026-11-29 10:00:00", "a"), key("2026-11-30 11:11:11", "b"))
        self.assertEqual(key(1795000000, "a"), key(1795000099, "b"))


class RerankTieTest(unittest.TestCase):
    def test_equal_scores_become_distinct_in_document_order(self):
        text = json.dumps({"results": [{"index": 3, "relevance_score": 0.5}, {"index": 1, "relevance_score": 0.5}, {"index": 0, "relevance_score": 0.9}]})
        out = json.loads(modelcache.break_rerank_ties(text))["results"]
        scores = {r["index"]: r["relevance_score"] for r in out}
        self.assertEqual(scores[0], 0.9)
        self.assertGreater(scores[1], scores[3])
        self.assertAlmostEqual(scores[3], 0.5 - 1e-6)


class RouteIndexTest(unittest.TestCase):
    def test_literal_route_wins(self):
        index = RouteIndex([("a", "GET", "/console/api/apps/<uuid:app_id>"), ("b", "GET", "/console/api/apps/imports"),
                            ("c", "GET", "/files/<path:rest>")])
        self.assertEqual(index.match("GET", "/console/api/apps/imports"), "b")
        self.assertEqual(index.match("GET", "/console/api/apps/123"), "a")
        self.assertEqual(index.match("GET", "/files/a/b/c"), "c")
        self.assertIsNone(index.match("POST", "/console/api/apps/123"))


class AgentSideRulesTest(unittest.TestCase):
    """Rules of the agent flows: answers compared by shape do not shift the numbering of later values, own wording sent
    to the agent backend is compared for presence, and model-driven side calls judge routes by presence."""

    U = ["%08d-0000-4000-8000-000000000000" % i for i in range(1, 6)]

    def test_shape_compared_answer_keeps_later_numbering(self):
        rules = {**normalize.load_rules(), "shape": [], "sse_drop_events": []}
        rec, act = normalize.Canon(rules), normalize.Canon(rules)
        normalize.normalize_body({"kind": "json", "value": {"ids": [self.U[0]]}}, rec, rules)
        normalize.normalize_body({"kind": "json", "value": {"ids": [self.U[0], self.U[1]]}}, act, rules)
        self.assertEqual(rec.text(self.U[2]), act.text(self.U[3]))

    def test_own_content_rule_applies_to_a_side_call(self):
        from paritylib.replay import normalize_side

        rules = normalize.load_rules("zc-agent-apps")

        def side(prefix):
            body = {"composition": {"layers": [{"name": "agent_soul_prompt", "config": {"prefix": prefix}}]}}
            return {"direction": "api->agent", "request": {"method": "POST", "path": "/runs", "body": {"kind": "json", "value": body}},
                    "response": {"status": 202, "headers": {}, "body": {"kind": "json", "value": {}}}}

        def norm(prefix, step):
            return normalize_side(side(prefix), normalize.Canon(rules), rules, step)

        self.assertEqual(normalize.diff(norm("Dify wording", "build-draft"), norm("HCC wording", "build-draft")), [])
        self.assertTrue(normalize.diff(norm("Dify wording", "service:chat"), norm("HCC wording", "service:chat")))

    def test_optional_agent_calls_judge_routes_by_presence(self):
        from paritylib.replay import Replayer

        def call(direction, path, status):
            return {"parent": 1, "direction": direction, "request": {"method": "POST", "path": path}, "response": {"status": status}}

        replayer = Replayer.__new__(Replayer)
        replayer.rules = {"side_optional": [{"request": "POST /inner/api/agent/*"}]}
        replayer.sides = [call("agent->api", "/inner/api/agent/files/download-request", 404),
                          call("agent->api", "/inner/api/agent/files/download-request", 200),
                          call("agent->api", "/inner/api/agent/tools/invoke", 200)]
        made = [call("agent->api", "/inner/api/agent/files/download-request", 200)]
        checks = replayer._optional_presence(1, "run", made)
        self.assertEqual([path for _d, _m, path, _ok in checks], ["/inner/api/agent/files/download-request"] * 2)


class ModelProxyLoopbackTest(unittest.TestCase):
    """Record against a stub upstream, then replay with the upstream gone."""

    @classmethod
    def setUpClass(cls):
        cls.calls = []

        async def chat(request: Request):
            body = await request.json()
            cls.calls.append(body)
            if body.get("stream"):
                async def gen():
                    for word in ("xin ", "chào"):
                        yield f"data: {json.dumps({'choices': [{'delta': {'content': word}}]})}\n\n"
                    yield "data: [DONE]\n\n"
                return StreamingResponse(gen(), media_type="text/event-stream")
            return JSONResponse({"choices": [{"message": {"content": "xin chào"}}]})

        async def rerank(request: Request):
            body = await request.json()
            cls.calls.append(body)
            ranked = sorted(range(len(body["documents"])), key=lambda i: -len(body["documents"][i]))
            return JSONResponse({"results": [{"index": i, "relevance_score": len(body["documents"][i]) / 10} for i in ranked]})

        cls.upstream_port, cls.proxy_port = free_port(), free_port()
        routes = [Route("/v1/chat/completions", chat, methods=["POST"]), Route("/v1/rerank", rerank, methods=["POST"])]
        server = uvicorn.Server(uvicorn.Config(Starlette(routes=routes),
                                               port=cls.upstream_port, log_level="error"))
        threading.Thread(target=server.run, daemon=True).start()
        cls.cache = tempfile.mkdtemp(prefix="parity-cache-")
        env = {**os.environ, "PARITY_MODEL_CACHE": cls.cache}
        cls.proxy = subprocess.Popen([sys.executable, str(ROOT / "model-proxy" / "server.py"), "--mode", "record",
                                      "--port", str(cls.proxy_port), "--upstream", f"http://127.0.0.1:{cls.upstream_port}/v1"],
                                     env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                httpx.get(f"http://127.0.0.1:{cls.proxy_port}/__proxy__/stats", timeout=0.5)
                break
            except httpx.HTTPError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proxy.terminate()
        cls.proxy.wait(timeout=10)

    def _post(self, body):
        return httpx.post(f"http://127.0.0.1:{self.proxy_port}/v1/chat/completions", json=body, timeout=10)

    def test_rerank_is_independent_of_document_order(self):
        url = f"http://127.0.0.1:{self.proxy_port}/v1/rerank"
        first = httpx.post(url, json={"model": "r", "query": "q", "documents": ["aa", "a", "aaa"]}, timeout=10).json()
        calls = len(self.calls)
        second = httpx.post(url, json={"model": "r", "query": "q", "documents": ["aaa", "aa", "a"]}, timeout=10).json()
        self.assertEqual(len(self.calls), calls)  # served from cache
        self.assertEqual([r["index"] for r in first["results"]], [2, 0, 1])
        self.assertEqual([r["index"] for r in second["results"]], [0, 1, 2])  # same ranking, request's own order

    def test_record_then_replay(self):
        base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        before = len(self.calls)
        first = self._post({**base, "user": "u1"})
        streamed = self._post({**base, "stream": True, "stream_options": {"include_usage": True}})
        self.assertEqual(len(self.calls), before + 2)
        again = self._post({**base, "user": "u2"})  # cache hit despite a different user
        self.assertEqual(len(self.calls), before + 2)
        self.assertEqual(first.json(), again.json())

        httpx.post(f"http://127.0.0.1:{self.proxy_port}/__proxy__/mode", json={"mode": "replay", "reset_stats": True})
        replayed = self._post({**base, "stream": True})
        self.assertEqual(replayed.text, streamed.text)
        miss = self._post({**base, "messages": [{"role": "user", "content": "never recorded"}]})
        self.assertEqual(miss.status_code, 599)
        stats = httpx.get(f"http://127.0.0.1:{self.proxy_port}/__proxy__/stats").json()
        self.assertEqual(stats["upstream_calls"], 0)
        self.assertEqual(len(self.calls), before + 2)
        httpx.post(f"http://127.0.0.1:{self.proxy_port}/__proxy__/mode", json={"mode": "record"})


class WebShapeTest(unittest.TestCase):
    """Request counting inside one step of a browser flow."""

    @staticmethod
    def _request(seq: int, method: str, path: str, field: str) -> dict:
        return {"type": "request", "seq": seq, "step": "update", "method": method, "path": path, "query": [],
                "body": {"kind": "json", "fields": [field]}}

    def test_reads_by_post_count_once_and_writes_keep_their_count(self):
        from paritylib import webshape

        lookup = "/console/api/workspaces/current/plugin/list/installations/ids"
        install = "/console/api/workspaces/current/plugin/install/pkg"
        three = [self._request(i, "POST", lookup, "plugin_ids") for i in range(3)]
        four = [self._request(i, "POST", lookup, "plugin_ids") for i in range(4)]
        self.assertEqual(webshape.compare(three, four, "web-plugins"), [])
        one = [self._request(9, "POST", install, "plugin_unique_identifiers")]
        two = one + [self._request(10, "POST", install, "plugin_unique_identifiers")]
        self.assertEqual(webshape.compare(three + one, three + two, "web-plugins"),
                         ["[update] extra x1: POST /console/api/workspaces/current/plugin/install/pkg [json] plugin_unique_identifiers"])

    def test_content_fields_are_left_out_only_where_a_rule_names_them(self):
        from paritylib import webshape

        draft = "/console/api/rag/pipelines/0d9a5a8e-6a0e-4f43-9a52-3f2a0c1c1a11/workflows/draft"

        def save(step, *fields):
            return {"type": "request", "seq": 1, "step": step, "method": "POST", "path": draft, "query": [],
                    "body": {"kind": "json", "fields": ["graph", "graph.nodes", "graph.nodes[].width", *fields]}}

        flow = "web-knowledge-pipeline-console"
        dify = save("templates:again", "graph.nodes[].data.chunk_structure", "graph.nodes[].selected")
        hcc = save("templates:again", "graph.nodes[].data.code")
        self.assertEqual(webshape.compare([dify], [hcc], flow), [])
        # a field the UI adds itself still counts
        no_width = {**hcc, "body": {"kind": "json", "fields": ["graph", "graph.nodes", "graph.nodes[].data.code"]}}
        self.assertNotEqual(webshape.compare([dify], [no_width], flow), [])
        # outside the steps the rule names, the nodes' data is compared
        blank_dify, blank_hcc = save("blank", "graph.nodes[].data.chunk_structure"), save("blank", "graph.nodes[].data.code")
        self.assertNotEqual(webshape.compare([blank_dify], [blank_hcc], flow), [])

if __name__ == "__main__":
    unittest.main()
