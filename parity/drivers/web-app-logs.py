"""web-app-logs: an app's logs (spec-05b §3).

Chatflow (the baseline "Trợ lý Hành chính công", 52 conversations): period and annotation filters,
search, sort, pages and page size, a conversation's messages, operator rating, annotating an answer from
the log, the workflow run behind an answer (detail, tracing). Then the log pages of the other app kinds,
each with one run made beforehand through the service API (setup calls, not recorded): a basic chatbot,
a text generator (completion) and a workflow.
"""

from paritylib import webseed

CHATFLOW = "30b9e1c9-6d24-4d4b-8c34-b72f5585dbd6"
CHATBOT = webseed.CHATBOT
NEWEST = "11/29/2026 03:57:31 AM"  # created time of the chatflow's newest conversation in the web baseline
ANSWER = "Vì tài liệu cung cấp"  # start of that conversation's answer


def _seed(w) -> dict:
    """One run of a basic chatbot, a text generator and a workflow, through the service API."""
    webseed.chat_once(w)
    completion = webseed.completion_app(w, "web logs completion")
    webseed.complete_once(w, completion)
    workflow = webseed.workflow_app(w, "web logs workflow")
    webseed.run_workflow(w, workflow)
    return {"completion": completion, "workflow": workflow}


def run(w, ctx):
    page = w.page
    w.login()
    apps = _seed(w)

    # ---- chatflow logs: list, filters, pages
    with w.step("open"):
        w.goto(f"/app/{CHATFLOW}/logs")
        page.get_by_role("heading", name="Logs", level=1).wait_for()
        page.get_by_role("button", name=NEWEST).wait_for()
    w.shot("logs")
    with w.step("filter:period"):
        page.get_by_role("combobox", name="Last 7 Days").click()
        page.get_by_role("option", name="All time").click()
    with w.step("filter:annotation"):
        page.get_by_role("combobox", name="All", exact=True).click()
        page.get_by_role("option", name="Not Annotated").click()
    with w.step("filter:search"):
        page.get_by_role("searchbox", name="Search").fill("giấy phép")
        page.wait_for_timeout(800)
    with w.step("filter:search-clear"):
        page.get_by_role("searchbox", name="Search").fill("")
        page.wait_for_timeout(800)
    with w.step("sort:field"):
        page.get_by_role("button", name="Sort by: Created time").click()
        page.get_by_role("menuitemradio", name="Updated time").click()
    with w.step("sort"):
        page.get_by_role("button", name="Sort ascending").click()
    with w.step("page:2"):
        page.get_by_role("button", name="Go to page 2").click()
    with w.step("page:size-25"):
        page.get_by_role("radio", name="25").click()
    with w.step("sort:reset"):
        page.get_by_role("button", name="Sort descending").click()
    with w.step("sort:field-reset"):
        page.get_by_role("button", name="Sort by: Updated time").click()
        page.get_by_role("menuitemradio", name="Created time").click()
    with w.step("filter:period-reset"):
        page.get_by_role("combobox", name="All time").click()
        page.get_by_role("option", name="Last 7 Days").click()
    with w.step("filter:annotation-reset"):
        page.get_by_role("combobox", name="Not Annotated").click()
        page.get_by_role("option", name="All", exact=True).click()
        page.get_by_role("button", name=NEWEST).wait_for()

    # ---- one conversation
    with w.step("detail:open"):
        page.get_by_role("button", name=NEWEST).click()
        page.get_by_role("dialog", name="Conversation ID").wait_for()
    w.shot("conversation")
    detail = page.get_by_role("dialog", name="Conversation ID")

    def answer_action(name: str):
        detail.get_by_role("paragraph").filter(has_text=ANSWER).hover()
        detail.get_by_role("button", name=name, exact=True).click()

    with w.step("detail:like"):
        detail.get_by_role("button", name="Op. Rate: like").click()
    with w.step("detail:annotate"):
        answer_action("Add annotation")
        page.wait_for_timeout(500)
    with w.step("detail:run-log"):
        answer_action("Log")
        page.get_by_role("dialog", name="Conversation Log").wait_for()
    w.shot("run-detail")
    with w.step("detail:run-tracing"):
        page.get_by_role("dialog", name="Conversation Log").get_by_role("tab", name="TRACING").click()
    w.shot("run-tracing")
    with w.step("detail:run-close"):
        page.keyboard.press("Escape")
    with w.step("detail:close"):
        detail.get_by_role("button", name="Close").click()

    # ---- the other app kinds. Their one run was made just now (Dify keeps the real time while the browser's
    # clock is fixed), so each page first widens the period to all time.
    def other(kind: str, app_id: str, heading: str):
        with w.step(f"{kind}:open"):
            w.goto(f"/app/{app_id}/logs")
            page.get_by_role("heading", name=heading, level=1).wait_for()
        with w.step(f"{kind}:period-all"):
            page.get_by_role("combobox", name="Last 7 Days").click()
            page.get_by_role("option", name="All time").click()
            page.get_by_role("main").get_by_role("table").get_by_role("row").nth(1).wait_for()
        w.shot(f"{kind}-logs")
        with w.step(f"{kind}:detail"):
            page.get_by_role("main").get_by_role("table").get_by_role("row").nth(1).get_by_role("button").first.click()
            page.get_by_role("dialog").first.wait_for()
        w.shot(f"{kind}-detail")

    other("chatbot", CHATBOT, "Logs")
    with w.step("chatbot:detail-close"):
        page.get_by_role("dialog", name="Conversation ID").get_by_role("button", name="Close").click()

    other("completion", apps["completion"], "Logs")
    with w.step("completion:like"):
        page.get_by_role("dialog").first.get_by_role("button", name="like", exact=True).click()
    with w.step("completion:detail-close"):
        page.get_by_role("dialog").first.get_by_role("button", name="Close").click()

    other("workflow", apps["workflow"], "Workflow Logs")
    run_dialog = page.get_by_role("dialog").first
    with w.step("workflow:detail-tab"):
        run_dialog.get_by_role("tab", name="DETAIL").click()
    with w.step("workflow:tracing-tab"):
        run_dialog.get_by_role("tab", name="TRACING").click()
    w.shot("workflow-tracing")
    with w.step("workflow:detail-close"):
        run_dialog.get_by_role("button", name="Close").click()
    with w.step("workflow:filter-status"):
        page.get_by_role("combobox", name="All", exact=True).click()
        page.get_by_role("option", name="Success", exact=True).click()
    with w.step("workflow:search"):
        page.get_by_role("searchbox", name="Search").fill("parity")
        page.wait_for_timeout(800)
