"""Flow (d): export the chatflow as .ifpkg, import it, check dependencies, export again. See flows/d-dsl-export-import.md."""

from paritylib import apppkg


def run(c, ctx):
    source = ctx.state["proxy_app_id"]
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))

    c.step("export")
    package = apppkg.export_package(c, source)

    c.step("import")
    app_id = apppkg.import_package(c, package, f"parity dsl {ctx.nonce}")
    try:
        c.step("check-dependencies")
        c.get(f"/console/api/apps/imports/{app_id}/check-dependencies")

        c.step("inspect")
        c.get(f"/console/api/apps/{app_id}")
        c.get(f"/console/api/apps/{app_id}/workflows/draft")

        c.step("re-export")
        apppkg.export_package(c, app_id)

        c.step("import-yaml")  # the same DSL through the JSON mode of the import API
        yaml_app = apppkg.import_yaml(c, apppkg.app_yaml(package), f"parity dsl yaml {ctx.nonce}")
        c.get(f"/console/api/apps/{yaml_app}")
        c.delete(f"/console/api/apps/{yaml_app}")
    finally:
        c.step("cleanup")
        c.delete(f"/console/api/apps/{app_id}")
