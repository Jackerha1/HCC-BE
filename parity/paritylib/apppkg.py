"""App export/import as Dify 1.20.0 does it.

GET /console/api/apps/<id>/export answers application/zip: an .ifpkg archive holding
manifest.yaml (format dify.app, format_version 2, sha256 + size per app file) and app.yaml (the DSL).
POST /console/api/apps/imports takes either that archive as multipart field `file` (plus form
fields such as `name`), or JSON {"mode": "yaml-content", "yaml_content": ...}. It answers 200 when
done, 202 when the import waits for confirmation (POST /apps/imports/<import_id>/confirm) and 400
when it failed.
"""

import io
import zipfile

IMPORT_OK = (200, 202)


def export_package(c, app_id: str) -> bytes:
    return c.get(f"/console/api/apps/{app_id}/export", params={"include_secret": "false"}).content


def app_yaml(package: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        return archive.read("app.yaml").decode("utf-8")


def _finish(c, imported: dict) -> str:
    if imported.get("status") == "pending":
        imported = c.post(f"/console/api/apps/imports/{imported['id']}/confirm").json()
    if imported.get("status") not in ("completed", "completed-with-warnings"):
        raise RuntimeError(f"import failed: {imported}")
    return imported["app_id"]


def import_package(c, package: bytes, name: str) -> str:
    resp = c.post("/console/api/apps/imports", files={"file": ("parity.ifpkg", package, "application/zip")},
                  data={"name": name}, expect=IMPORT_OK)
    return _finish(c, resp.json())


def import_yaml(c, yaml_text: str, name: str) -> str:
    resp = c.post("/console/api/apps/imports", json={"mode": "yaml-content", "yaml_content": yaml_text, "name": name},
                  expect=IMPORT_OK)
    return _finish(c, resp.json())
