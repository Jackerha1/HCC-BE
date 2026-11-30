"""State snapshots and per-route set comparison (Phase 4 additions to the harness)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paritylib import normalize, state  # noqa: E402


class StateTests(unittest.TestCase):
    def test_class_names_become_uuids(self):
        snap = {"weaviate": [{"class": "Vector_index_8ea45144_c0af_470d_8809_2253a1e104ff_Node"}]}
        self.assertEqual(state.canonical(snap)["weaviate"][0]["class"], "Vector_index_8ea45144-c0af-470d-8809-2253a1e104ff_Node")

    def test_timestamps_become_flags_and_json_text_is_parsed(self):
        row = state._flatten({"created_at": "2026-11-29T00:00:00", "stopped_at": None, "rules": '{"mode": 1}', "indexing_latency": 1.2})
        self.assertEqual(row, {"created_at_set": True, "stopped_at_set": False, "rules": {"mode": 1}})

    def test_keyword_table_lists_are_sorted(self):
        row = state._keyword_table({"keyword_table": {"__data__": {"table": {"xe": ["b", "a"]}}}})
        self.assertEqual(row["keyword_table"]["__data__"]["table"], {"xe": ["a", "b"]})

    def test_profile_for_target(self):
        self.assertEqual(state.profile_for("http://localhost:8000"), "hcc")
        self.assertEqual(state.profile_for("http://localhost"), "dify")


class KeywordTableTests(unittest.TestCase):
    def test_node_ids_become_chunk_positions(self):
        snap = {"documents": [{"id": "d1", "position": 1}],
                "document_segments": [{"id": "s1", "document_id": "d1", "position": 2, "index_node_id": "n1"}],
                "child_chunks": [],
                "dataset_keyword_tables": [{"keyword_table": {"__data__": {"table": {"xe": ["n1"]}}}}]}
        table = state.canonical(snap)["dataset_keyword_tables"][0]["keyword_table"]["__data__"]["table"]
        self.assertEqual(table, {"xe": ["1.2"]})


class SetCompareRequestTests(unittest.TestCase):
    def test_step_scoped_ignore(self):
        rules = normalize.load_rules("m-knowledge-retrieval")
        eco = normalize.for_request(rules, "POST", "/console/api/datasets/x/hit-testing", "eco:hit-testing")
        hq = normalize.for_request(rules, "POST", "/console/api/datasets/x/hit-testing", "hit:semantic")
        self.assertIn("records[].segment", eco["ignore_keys"])
        self.assertNotIn("records[].segment", hq["ignore_keys"])

    def test_only_the_named_route_compares_as_a_set(self):
        rules = normalize.load_rules("k-knowledge-crud")
        batch = normalize.for_request(rules, "GET", "/console/api/datasets/x/batch/2026/indexing-status")
        other = normalize.for_request(rules, "GET", "/console/api/datasets/x/documents")
        self.assertIn("data", batch["set_compare"])
        self.assertNotIn("data", other["set_compare"])

    def test_epoch_strings_are_volatile(self):
        canon = normalize.Canon(normalize.load_rules())
        self.assertEqual(canon.text("1795962261.0"), "<epochstr>")
        self.assertEqual(canon.text("1795962261.0 x"), "1795962261.0 x")


if __name__ == "__main__":
    unittest.main()
