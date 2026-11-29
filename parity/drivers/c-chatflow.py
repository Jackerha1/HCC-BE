"""Flow (c): edit, publish and chat with the "Trợ lý Hành chính công" chatflow. See flows/c-chatflow.md."""

import json
import runpy
import time

THINK_TIME = 1.5  # a user reads the answer before asking again; Dify mixes up history for turns < 1 s apart

from paritylib import apppkg


def _stream(c, key, body):
    resp = c.post("/v1/chat-messages", json={**body, "response_mode": "streaming"}, headers={"Authorization": f"Bearer {key}"})
    events = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    return next((e for e in events if e.get("event") == "message_end"), {})


def run(c, ctx):
    cases = runpy.run_path(str(ctx.eval_script))["CASES"]
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))

    c.step("import")
    package = apppkg.export_package(c, ctx.state["proxy_app_id"])
    app_id = apppkg.import_package(c, package, f"parity chatflow {ctx.nonce}")
    try:
        c.get(f"/console/api/apps/{app_id}")

        c.step("edit-draft")
        draft = c.get(f"/console/api/apps/{app_id}/workflows/draft").json()
        features = dict(draft["features"])
        features["opening_statement"] = (features.get("opening_statement") or "") + " (parity)"
        graph = json.loads(json.dumps(draft["graph"]))
        graph["nodes"][0]["position"]["x"] += 10  # the draft hash covers the graph, not the features
        payload = {"graph": graph, "features": features, "hash": draft["hash"],
                   "conversation_variables": draft.get("conversation_variables", [])}
        c.post(f"/console/api/apps/{app_id}/workflows/draft", json=payload)

        # Saving again with the hash read before the first save: the graph changed since, so Dify
        # answers 409 draft_workflow_not_sync. (A features-only change keeps the hash, no conflict.)
        c.step("draft-conflict")
        conflict = c.post(f"/console/api/apps/{app_id}/workflows/draft", json=payload, expect=(200, 409))
        ctx.log(f"stale-hash save -> {conflict.status_code} {conflict.text[:120]}")
        c.get(f"/console/api/apps/{app_id}/workflows/draft")

        c.step("publish")
        c.post(f"/console/api/apps/{app_id}/workflows/publish", json={"marked_name": f"parity {ctx.nonce}", "marked_comment": "flow c"})
        c.get(f"/console/api/apps/{app_id}/workflows/publish")

        c.step("api-key")
        key_row = c.post(f"/console/api/apps/{app_id}/api-keys").json()
        key = key_row["token"]
        auth = {"Authorization": f"Bearer {key}"}

        c.step("service-meta")
        c.get("/v1/info", headers=auth)
        c.get("/v1/parameters", headers=auth)
        c.get("/v1/site", headers=auth, expect=(200, 403, 404))

        user = f"parity-{ctx.nonce}"
        conversation = ""
        for index, (question, _must, _must_not, follow) in enumerate(cases, 1):
            time.sleep(THINK_TIME)
            c.step(f"chat-blocking-{index}")
            body = {"inputs": {}, "query": question, "response_mode": "blocking", "user": user,
                    "conversation_id": conversation if follow else ""}
            conversation = c.post("/v1/chat-messages", json=body, headers=auth).json()["conversation_id"]

        for index in (1, 4):
            time.sleep(THINK_TIME)
            c.step(f"chat-streaming-{index}")
            end = _stream(c, key, {"inputs": {}, "query": cases[index - 1][0], "user": user, "conversation_id": ""})
            conversation = end.get("conversation_id", conversation)

        time.sleep(3)  # conversation names are finalised by a background thread after the first turn
        c.step("history")
        conversations = c.get("/v1/conversations", params={"user": user, "limit": 20}, headers=auth).json()["data"]
        messages = c.get("/v1/messages", params={"user": user, "conversation_id": conversations[0]["id"], "limit": 20}, headers=auth).json()["data"]
        c.post(f"/v1/messages/{messages[-1]['id']}/feedbacks", json={"rating": "like", "user": user}, headers=auth)

        c.step("revoke-key")
        c.delete(f"/console/api/apps/{app_id}/api-keys/{key_row['id']}")
    finally:
        c.step("cleanup")
        c.delete(f"/console/api/apps/{app_id}")
