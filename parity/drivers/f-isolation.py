"""Flow (f): workspace isolation. The owner of workspace A calls every Phase 2 route that takes an id
with ids that belong to workspace B (and B's owner does the reverse for A's ids).

See flows/f-isolation.md. Needs `parity setup-isolation` once (workspace B, its owner, app, dataset).
Everything the flow creates is deleted at the end, except uploaded files.
"""

import base64

ZERO = "00000000-0000-0000-0000-000000000000"
ANY = None


def _png() -> bytes:
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00\x00\xff" * 4 for _ in range(4))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def run(c, ctx):
    state = ctx.state
    a_app, a_dataset = state["proxy_app_id"], state["proxy_dataset_id"]
    b_app, b_dataset, b_workspace = state["tenant_b_app_id"], state["tenant_b_dataset_id"], state["tenant_b_workspace_id"]

    b = c.as_actor("tenant-b")
    created_b = {}
    try:
        # ------------------------------------------------ workspace B creates its own resources
        b.step("b-login")
        b.console_login(ctx.secret("tenant_b_email"), ctx.secret("tenant_b_password"))
        b_me = b.get("/console/api/account/profile").json()["id"]
        b.get("/console/api/workspaces")
        b.get("/console/api/account/personal-access-token-resources")
        b.step("b-create")
        created_b["tag"] = b.post("/console/api/tags", json={"name": f"b-tag-{ctx.nonce}", "type": "app"}).json()
        b.post("/console/api/tag-bindings", json={"tag_ids": [created_b["tag"]["id"]], "target_id": b_app, "type": "app"})
        created_b["file"] = b.post("/console/api/files/upload", files={"file": ("b.txt", b"tenant b upload\n", "text/plain")},
                                   expect=(201,)).json()
        created_b["image"] = b.post("/console/api/files/upload", files={"file": ("b.png", _png(), "image/png")}, expect=(201,)).json()
        created_b["app_key"] = b.post(f"/console/api/apps/{b_app}/api-keys", expect=(201,)).json()
        created_b["dataset_key"] = b.post(f"/console/api/datasets/{b_dataset}/api-keys", expect=(201,)).json()
        created_b["pat"] = b.post("/console/api/account/personal-access-tokens", json={"name": f"b-pat-{ctx.nonce}"}, expect=(201,)).json()
        created_b["rat"] = b.post("/console/api/resource-access-tokens", json={"name": f"b-rat-{ctx.nonce}", "resources": [
            {"type": "app", "id": b_app}]}, expect=(201,)).json()["data"][0]

        # ------------------------------------------------ owner of A uses B's ids
        c.step("a-login")
        c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
        a_me = c.get("/console/api/account/profile").json()["id"]

        c.step("a-lists")
        c.get("/console/api/workspaces")
        c.get("/console/api/tags", params={"type": "app"})
        c.get("/console/api/resource-access-tokens")
        c.get("/console/api/account/personal-access-tokens")
        c.get("/console/api/account/personal-access-token-workspaces")
        c.get("/console/api/account/personal-access-token-resources")
        c.get("/console/api/workspaces/current/members")

        c.step("a-uses-b-ids")
        c.post("/console/api/workspaces/switch", json={"tenant_id": b_workspace}, expect=ANY)
        c.get(f"/console/api/apps/{b_app}/api-keys", expect=ANY)
        c.post(f"/console/api/apps/{b_app}/api-keys", expect=ANY)
        c.delete(f"/console/api/apps/{b_app}/api-keys/{created_b['app_key']['id']}", expect=ANY)
        c.delete(f"/console/api/apps/{a_app}/api-keys/{created_b['app_key']['id']}", expect=ANY)
        c.get(f"/console/api/datasets/{b_dataset}/api-keys", expect=ANY)
        c.post(f"/console/api/datasets/{b_dataset}/api-keys", expect=ANY)
        c.delete(f"/console/api/datasets/{a_dataset}/api-keys/{created_b['dataset_key']['id']}", expect=ANY)
        c.patch(f"/console/api/tags/{created_b['tag']['id']}", json={"name": "taken over"}, expect=ANY)
        c.delete(f"/console/api/tags/{created_b['tag']['id']}", expect=ANY)
        c.post("/console/api/tag-bindings", json={"tag_ids": [created_b["tag"]["id"]], "target_id": a_app, "type": "app"}, expect=ANY)
        c.post("/console/api/tag-bindings/remove", json={"tag_ids": [created_b["tag"]["id"]], "target_id": b_app, "type": "app"}, expect=ANY)
        c.get(f"/console/api/files/{created_b['file']['id']}/preview", expect=ANY)
        c.get("/console/api/account/avatar", params={"avatar": created_b["image"]["id"]}, expect=ANY)
        c.put(f"/console/api/workspaces/current/members/{b_me}/update-role", json={"role": "admin"}, expect=ANY)
        c.delete(f"/console/api/workspaces/current/members/{b_me}", expect=ANY)
        c.post(f"/console/api/workspaces/current/members/{b_me}/owner-transfer", json={"token": ZERO}, expect=ANY)
        c.get(f"/console/api/account/personal-access-tokens/{created_b['pat']['id']}", expect=ANY)
        c.patch(f"/console/api/account/personal-access-tokens/{created_b['pat']['id']}", json={"name": "taken over", "version": 1}, expect=ANY)
        c.delete(f"/console/api/account/personal-access-tokens/{created_b['pat']['id']}", expect=ANY)
        c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{"type": "app", "id": b_app}]}, expect=ANY)
        c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{"type": "knowledge", "id": b_dataset}]}, expect=ANY)
        c.patch(f"/console/api/resource-access-tokens/{created_b['rat']['token_id']}",
                json={"name": "taken over", "resources": [{"type": "app", "id": a_app}]}, expect=ANY)
        c.delete(f"/console/api/resource-access-tokens/{created_b['rat']['token_id']}/relations/{created_b['rat']['relation_id']}", expect=ANY)

        # ------------------------------------------------ B uses A's ids
        b.step("b-uses-a-ids")
        b.get(f"/console/api/apps/{a_app}/api-keys", expect=ANY)
        b.get(f"/console/api/datasets/{a_dataset}/api-keys", expect=ANY)
        b.put(f"/console/api/workspaces/current/members/{a_me}/update-role", json={"role": "admin"}, expect=ANY)
        b.post("/console/api/tag-bindings", json={"tag_ids": [created_b["tag"]["id"]], "target_id": a_app, "type": "app"}, expect=ANY)

        # ------------------------------------------------ B's resources are untouched
        b.step("b-check")
        b.get("/console/api/tags", params={"type": "app"})
        b.get(f"/console/api/apps/{b_app}/api-keys")
        b.get(f"/console/api/datasets/{b_dataset}/api-keys")
        b.get(f"/console/api/account/personal-access-tokens/{created_b['pat']['id']}")
        b.get("/console/api/resource-access-tokens")
        b.get(f"/console/api/files/{created_b['file']['id']}/preview")
        b.get("/console/api/workspaces/current/members")
    finally:
        b.step("b-cleanup")
        if "rat" in created_b:
            b.delete(f"/console/api/resource-access-tokens/{created_b['rat']['token_id']}/relations/{created_b['rat']['relation_id']}", expect=ANY)
        if "pat" in created_b:
            b.delete(f"/console/api/account/personal-access-tokens/{created_b['pat']['id']}", expect=ANY)
        if "dataset_key" in created_b:
            b.delete(f"/console/api/datasets/{b_dataset}/api-keys/{created_b['dataset_key']['id']}", expect=ANY)
        if "app_key" in created_b:
            b.delete(f"/console/api/apps/{b_app}/api-keys/{created_b['app_key']['id']}", expect=ANY)
        if "tag" in created_b:
            b.delete(f"/console/api/tags/{created_b['tag']['id']}", expect=ANY)
        b.post("/console/api/logout")
        b.close()
    c.step("a-cleanup")
    for tag in c.get("/console/api/tags", params={"type": "app"}).json():
        if ctx.nonce in tag["name"] or tag["name"] == "taken over":
            c.delete(f"/console/api/tags/{tag['id']}", expect=ANY)
    c.post("/console/api/logout")
