"""Flow h-plugins: plugin management in workspace B, from a .difypkg file (no marketplace).

Workspace B starts and ends without plugins, so every recording starts from the same state and
workspace A (the live chatbot) is never touched. The package is the OpenAI-API-compatible plugin
Dify's daemon already stores (plugin_packages/), so installing it into B reuses the runtime of
workspace A: no new Python environment, no extra disk.

Covers: permission, debugging key, auto-upgrade settings, upload/install from package, task
polling and cleanup, the lists and lookups of an installed plugin (manifest, readme, icon,
asset, latest versions), uninstall, and the error branches of every install source (bad
package, bad bundle, unknown identifier, GitHub release that does not exist).
"""

from paritylib.flowsteps import OAI_ID as PLUGIN_ID
from paritylib.flowsteps import OAI_UID as UID
from paritylib.flowsteps import P, install, login_b, require_clean, uninstall


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    c.get(f"{P}/tasks", params={"page": 1, "page_size": 100})
    c.get(f"{P}/installed-ids", params={"category": "model"})
    c.get(f"{P}/installed-ids", expect=None)                          # 422: category missing
    c.get(f"{P}/model/list", params={"page": 1, "page_size": 100})
    c.get(f"{P}/tool/list", params={"page": 1, "page_size": 100})

    c.step("permission")
    c.get(f"{P}/permission/fetch")
    c.post(f"{P}/permission/change", json={"install_permission": "everyone", "debug_permission": "admins"})
    c.get(f"{P}/permission/fetch")
    c.post(f"{P}/permission/change", json={"install_permission": "nobody"}, expect=None)  # invalid value
    c.post(f"{P}/permission/change", json={"install_permission": "admins", "debug_permission": "everyone"})

    c.step("debugging-key")
    c.get(f"{P}/debugging-key")
    c.get(f"{P}/debugging-key")

    c.step("auto-upgrade")
    c.get(f"{P}/auto-upgrade/fetch", params={"category": "model"})
    c.get(f"{P}/auto-upgrade/fetch", expect=None)
    fix_only = {"strategy_setting": "fix_only", "upgrade_time_of_day": 3600, "upgrade_mode": "all",
                "exclude_plugins": [], "include_plugins": []}
    c.post(f"{P}/auto-upgrade/change", json={"category": "model", **fix_only}, expect=None)    # 422: fields not wrapped
    c.post(f"{P}/auto-upgrade/change", json={"category": "model", "auto_upgrade": fix_only})
    c.get(f"{P}/auto-upgrade/fetch", params={"category": "model"})
    c.post(f"{P}/auto-upgrade/exclude", json={"category": "model", "plugin_id": PLUGIN_ID})
    c.get(f"{P}/auto-upgrade/fetch", params={"category": "model"})
    c.post(f"{P}/auto-upgrade/change", json={"category": "model", "auto_upgrade": {"strategy_setting": "nope"}}, expect=None)
    # Back to the settings a new workspace has, so the next recording starts from the same state.
    c.post(f"{P}/auto-upgrade/change", json={"category": "model", "auto_upgrade": {
        "strategy_setting": "disabled", "upgrade_time_of_day": 79200, "upgrade_mode": "exclude",
        "exclude_plugins": [], "include_plugins": []}})
    c.get(f"{P}/auto-upgrade/fetch", params={"category": "model"})
    c.get(f"{P}/auto-upgrade/fetch", params={"category": "tool"})

    c.step("upload-errors")
    c.post(f"{P}/upload/pkg", files={"pkg": ("broken.difypkg", b"not a zip file", "application/octet-stream")}, expect=None)
    c.post(f"{P}/upload/pkg", expect=None)                            # no file
    c.post(f"{P}/upload/bundle", files={"bundle": ("broken.difybndl", b"not a bundle", "application/octet-stream")}, expect=None)
    c.post(f"{P}/install/pkg", json={"plugin_unique_identifiers": ["langgenius/nope:0.0.1@" + "0" * 64]}, expect=None)
    c.post(f"{P}/install/pkg", json={}, expect=None)
    c.get(f"{P}/fetch-manifest", params={"plugin_unique_identifier": "langgenius/nope:0.0.1@" + "0" * 64}, expect=None)

    c.step("github-errors")
    release = {"repo": "langgenius/dify-official-plugins", "version": "0.0.0-parity-missing", "package": "missing.difypkg"}
    c.post(f"{P}/upload/github", json=release, expect=None)
    c.post(f"{P}/install/github", json={**release, "plugin_unique_identifier": "langgenius/nope:0.0.1@" + "0" * 64}, expect=None)
    c.post(f"{P}/install/github", json={}, expect=None)
    upgrade = {**release, "original_plugin_unique_identifier": UID, "new_plugin_unique_identifier": UID}
    c.post(f"{P}/upgrade/github", json=upgrade, expect=None)
    c.post(f"{P}/upload/github", json={}, expect=None)

    # install/github only needs a package the daemon already stores (upload/github is the step that
    # downloads the release), so with the stored package it succeeds without reaching GitHub.
    c.step("install-github-source")
    task = c.post(f"{P}/install/github", json={**release, "plugin_unique_identifier": UID}).json()
    if not task.get("all_installed"):
        c.poll(f"{P}/tasks/{task['task_id']}", lambda d: d.get("task", {}).get("status") in ("success", "failed"), interval=1)
    c.get(f"{P}/list", params={"page": 1, "page_size": 100})
    uninstall(c, step="uninstall-github-source")
    c.post(f"{P}/tasks/delete_all")

    task_id = install(c)

    c.step("installed")
    c.get(f"{P}/list", params={"page": 1, "page_size": 100})
    c.get(f"{P}/installed-ids", params={"category": "model"})
    c.post(f"{P}/list/installations/ids", json={"plugin_ids": [PLUGIN_ID, "langgenius/nope"]})
    c.post(f"{P}/list/latest-versions", json={"plugin_ids": [PLUGIN_ID]}, expect=None)
    c.get(f"{P}/model/list", params={"page": 1, "page_size": 100})
    c.get(f"{P}/fetch-manifest", params={"plugin_unique_identifier": UID})
    c.get(f"{P}/readme", params={"plugin_unique_identifier": UID, "language": "en-US"}, expect=None)
    c.get(f"{P}/readme", params={"plugin_unique_identifier": UID}, expect=None)
    manifest = c.get(f"{P}/fetch-manifest", params={"plugin_unique_identifier": UID}).json()["manifest"]
    workspace = c.get("/console/api/workspaces").json()["workspaces"]
    tenant_id = next(w["id"] for w in workspace if w.get("current"))
    c.get(f"{P}/icon", params={"tenant_id": tenant_id, "filename": manifest["icon"]}, expect=None)
    c.get(f"{P}/icon", params={"tenant_id": tenant_id, "filename": "missing.svg"}, expect=None)
    c.get(f"{P}/asset", params={"plugin_unique_identifier": UID, "file_name": manifest["icon"]}, expect=None)
    c.get(f"{P}/asset", params={"plugin_unique_identifier": UID, "file_name": "_assets/" + manifest["icon"]}, expect=None)
    c.get(f"{P}/asset", params={"plugin_unique_identifier": UID, "file_name": "missing.txt"}, expect=None)
    c.post(f"{P}/install/pkg", json={"plugin_unique_identifiers": [UID]}, expect=None)  # already installed

    c.step("tasks")
    c.get(f"{P}/tasks", params={"page": 1, "page_size": 100})
    if task_id:
        c.post(f"{P}/tasks/{task_id}/delete/{UID}", expect=None)
        c.get(f"{P}/tasks/{task_id}", expect=None)
        c.post(f"{P}/tasks/{task_id}/delete", expect=None)
        c.get(f"{P}/tasks/{task_id}", expect=None)
    c.post(f"{P}/tasks/delete_all")
    c.get(f"{P}/tasks", params={"page": 1, "page_size": 100})

    uninstall(c)
    c.step("after-uninstall")
    c.post(f"{P}/uninstall", json={"plugin_installation_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.post(f"{P}/uninstall", json={}, expect=None)
    c.get(f"{P}/list", params={"page": 1, "page_size": 100})
    c.get(f"{P}/installed-ids", params={"category": "model"})
    c.post(f"{P}/tasks/delete_all")
