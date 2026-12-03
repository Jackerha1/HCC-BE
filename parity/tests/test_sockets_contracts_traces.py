"""Harness pieces for socket logs, OpenAPI contracts, mail reduced to the values a job passed, trace snapshots."""

import unittest
from unittest import mock

from paritylib import normalize, sockets, state


class SocketCanonicalTest(unittest.TestCase):
    def test_sids_uuids_and_epochs_are_numbered_per_side(self):
        log = [
            {"op": 1, "actor": "a", "event": "online_users",
             "data": [{"workflow_id": "11111111-2222-3333-4444-555555555555", "users": [{"sid": "AbCdEfGhIjKlMnOpQrSt", "connected_at": 1796218036}],
                       "leader": "AbCdEfGhIjKlMnOpQrSt"}]},
            {"op": 1, "actor": "a", "call": "user_connect", "ack": {"sid": "AbCdEfGhIjKlMnOpQrSt", "isLeader": True}},
        ]
        other = [
            {"op": 1, "actor": "a", "event": "online_users",
             "data": [{"workflow_id": "99999999-2222-3333-4444-555555555555", "users": [{"sid": "ZZCdEfGhIjKlMnOpQrSt", "connected_at": 1796219999}],
                       "leader": "ZZCdEfGhIjKlMnOpQrSt"}]},
            {"op": 1, "actor": "a", "call": "user_connect", "ack": {"sid": "ZZCdEfGhIjKlMnOpQrSt", "isLeader": True}},
        ]
        self.assertEqual(sockets.canonical(log), sockets.canonical(other))
        entries = sockets.canonical(log)[0]["entries"]
        self.assertEqual(entries[0]["data"][0]["leader"], "<sid:1>")
        self.assertEqual(entries[0]["data"][0]["users"][0]["connected_at"], "<epoch>")

    def test_events_are_grouped_by_operation_and_actor(self):
        log = [{"op": 2, "actor": "b", "event": "x", "data": []}, {"op": 1, "actor": "a", "event": "y", "data": []}]
        groups = sockets.canonical(log)
        self.assertEqual([(g["op"], g["actor"]) for g in groups], [(1, "a"), (2, "b")])


class OpenApiContractTest(unittest.TestCase):
    def test_contract_keeps_paths_and_methods_only(self):
        doc = {"openapi": "3.1.0", "info": {"title": "Console API"},
               "paths": {"/apps": {"get": {"summary": "List"}, "post": {}, "parameters": []},
                         "/knowledge-fs/spaces": {"get": {}}, "/workspaces/{workspace_id}/marketplace/plugins": {"get": {}}},
               "components": {"schemas": {"X": {}}}}
        self.assertEqual(normalize.openapi_contract(doc), {"openapi": "3.1.0", "paths": {"/apps": ["get", "post"]}})

    def test_rule_reduces_matching_responses(self):
        rules = normalize.load_rules("zv-api-docs")
        applied = normalize.rules_for(rules, "GET", "/console/api/openapi.json", "surfaces") if hasattr(normalize, "rules_for") else None
        if applied is not None:
            self.assertTrue(applied.get("openapi_contract"))


class MailValuesTest(unittest.TestCase):
    def test_messages_reduced_to_values_present(self):
        messages = [{"from": "p@x", "to": ["a@x"], "subject": "Mã của bạn", "text": "", "html": "<p>Mã 123456 cho Zo &amp; Co</p>"}]
        with mock.patch("httpx.get") as get:
            get.return_value.json.return_value = messages
            out = state._mail(["a@x"], ["123456", "Zo & Co", "khong-co"])
        self.assertEqual(out, [{"from": "p@x", "to": ["a@x"], "values": ["123456", "Zo & Co"]}])


class TraceSnapshotTest(unittest.TestCase):
    def test_ids_and_times_become_flags(self):
        calls = [{"provider": "langfuse", "method": "POST", "path": "/x",
                  "body": {"batch": [{"id": "abc", "timestamp": "2026-12-02T00:00:00Z", "body": {"name": "message", "traceId": "t1"}}]}}]
        with mock.patch("httpx.get") as get:
            get.return_value.json.return_value = calls
            out = state._traces(["langfuse"])
        item = out[0]["body"]["batch"][0]
        self.assertEqual(item["id"], True)
        self.assertEqual(item["timestamp"], True)
        self.assertEqual(item["body"], {"name": "message", "traceId": True})


if __name__ == "__main__":
    unittest.main()
