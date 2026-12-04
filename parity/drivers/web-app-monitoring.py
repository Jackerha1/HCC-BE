"""web-app-monitoring: an app's monitoring page (spec-05b §5).

Chatflow statistics over a chosen period, then app tracing: configure two providers (Langfuse, Phoenix:
the harness's fake providers on fake-http), switch the provider in use, turn tracing off and on, edit a
configuration, remove one. Then the statistics of a workflow app (made beforehand, not recorded).
"""

from paritylib import webseed

CHATFLOW = "30b9e1c9-6d24-4d4b-8c34-b72f5585dbd6"
FAKE = "http://host.docker.internal:8093/trace"


def run(w, ctx):
    page = w.page
    w.login()
    workflow = webseed.workflow_app(w, "web monitoring workflow")
    webseed.run_workflow(w, workflow)

    with w.step("open"):
        w.goto(f"/app/{CHATFLOW}/overview")
        page.get_by_role("heading", name="Monitoring", level=1).wait_for()
    w.shot("monitoring")
    with w.step("period"):
        page.get_by_role("main").get_by_role("combobox").click()
        page.get_by_role("option", name="Last 4 weeks").click()
    with w.step("period:all"):
        page.get_by_role("main").get_by_role("combobox").click()
        page.get_by_role("option", name="All time").click()

    # ---- tracing
    panel = page.get_by_role("dialog", name="Tracing")

    def open_panel():
        if not panel.is_visible():
            page.get_by_role("button", name="Tracing app performance").click()
            panel.wait_for()

    def config(provider: str):
        open_panel()
        panel.get_by_role("group", name=provider).get_by_role("button", name="Config").click()
        dialog = page.get_by_role("dialog", name=f"Config {provider}")
        dialog.wait_for()
        return dialog

    with w.step("tracing:open"):
        open_panel()
    w.shot("tracing-providers")
    with w.step("tracing:langfuse-open"):
        dialog = config("Langfuse")
    w.shot("tracing-langfuse")
    with w.step("tracing:langfuse-save"):
        dialog.get_by_role("textbox", name="Secret Key").fill("sk-lf-parity")
        dialog.get_by_role("textbox", name="Public Key").fill("pk-lf-parity")
        dialog.get_by_role("textbox", name="Host").fill(f"{FAKE}/langfuse")
        dialog.get_by_role("button", name="Save & Enable").click()
        dialog.wait_for(state="detached")
    w.shot("tracing-in-service")
    with w.step("tracing:phoenix-save"):
        dialog = config("Phoenix")
        dialog.get_by_role("textbox", name="API Key").fill("phoenix-parity")
        dialog.get_by_role("textbox", name="Project").fill("parity")
        dialog.get_by_role("textbox", name="Endpoint").fill(f"{FAKE}/phoenix")
        dialog.get_by_role("button", name="Save & Enable").click()
        dialog.wait_for(state="detached")
    with w.step("tracing:use-langfuse"):
        open_panel()
        panel.get_by_role("radio", name="Langfuse").click()
    with w.step("tracing:disable"):
        open_panel()
        panel.get_by_role("switch", name="Tracing").click()
    with w.step("tracing:enable"):
        open_panel()
        panel.get_by_role("switch", name="Tracing").click()
    with w.step("tracing:langfuse-edit"):
        dialog = config("Langfuse")
        dialog.get_by_role("textbox", name="Public Key").fill("pk-lf-parity-2")
        dialog.get_by_role("button", name="Save", exact=True).click()
        dialog.wait_for(state="detached")
    with w.step("tracing:phoenix-remove"):
        dialog = config("Phoenix")
        dialog.get_by_role("button", name="Remove").click()
        confirm = page.get_by_role("alertdialog")
        if confirm.count():
            confirm.get_by_role("button").last.click()
        dialog.wait_for(state="detached")
    with w.step("tracing:close"):
        page.keyboard.press("Escape")

    # ---- a workflow app's statistics
    with w.step("workflow:open"):
        w.goto(f"/app/{workflow}/overview")
        page.get_by_role("heading", name="Monitoring", level=1).wait_for()
    w.shot("workflow-monitoring")
    with w.step("workflow:period"):
        page.get_by_role("main").get_by_role("combobox").click()
        page.get_by_role("option", name="Today").click()
