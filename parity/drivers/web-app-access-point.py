"""web-app-access-point: an app's access points (spec-05b §2).

Web app (switch, copy link, QR code, regenerate the link, embed code, custom frontend, branding settings),
backend Service API (switch, API keys: create, delete) and the app's MCP server (enable with a description
of the app and of each input, regenerate the address, disable). App: the baseline chatbot with a prompt
and one input.
"""

APP = "e360be9d-056b-4a26-9f0a-b979a1dededc"  # "parity v nb18deb72a4 chat" in the web baseline


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(f"/app/{APP}/access-point")
        page.get_by_role("heading", name="Access Point", level=1).wait_for()
    w.shot("access-point")

    # ---- web app
    web = page.get_by_role("region", name="Web App")
    with w.step("webapp:settings-open"):
        web.get_by_role("button", name="Settings").click()
        page.get_by_role("dialog", name="Branding").wait_for()
    w.shot("webapp-settings")
    with w.step("webapp:settings-save"):
        dialog = page.get_by_role("dialog", name="Branding")
        dialog.get_by_role("textbox", name="Web App Description").fill("Trợ lý thử của luồng giao diện")
        dialog.get_by_role("textbox", name="Input placeholder").fill("Nhập câu hỏi")
        dialog.get_by_role("textbox", name="Custom Disclaimer").fill("Câu trả lời chỉ để tham khảo")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    with w.step("webapp:embed"):
        web.get_by_role("button", name="Embed Into Site").click()
        dialog = page.get_by_role("dialog", name="Embed on website")
        dialog.wait_for()
        dialog.get_by_role("tab").nth(1).click()
    w.shot("webapp-embed")
    with w.step("webapp:embed-close"):
        page.keyboard.press("Escape")
    with w.step("webapp:custom-frontend"):
        web.get_by_role("button", name="Custom Frontend").click()
        page.get_by_role("dialog", name="Custom Frontend").wait_for()
        page.keyboard.press("Escape")
    with w.step("webapp:qr"):
        web.get_by_role("button", name="Link QR Code").click()
        page.wait_for_timeout(500)
        page.keyboard.press("Escape")
    with w.step("webapp:regenerate-open"):
        web.get_by_role("button", name="Regenerate").click()
        page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).last.wait_for()
    w.shot("webapp-regenerate")
    with w.step("webapp:regenerate"):
        page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).last.get_by_role("button", name="Confirm").click()
        page.wait_for_timeout(500)
    with w.step("webapp:disable"):
        web.get_by_role("switch", name="Web App").click()
    with w.step("webapp:enable"):
        web.get_by_role("switch", name="Web App").click()

    # ---- backend service API
    api = page.get_by_role("region", name="Backend Service API")
    with w.step("api:keys-open"):
        api.get_by_role("button", name="API Key 0").click()
        page.get_by_role("dialog", name="API Key").wait_for()
    with w.step("api:key-create"):
        page.get_by_role("dialog", name="API Key").get_by_role("button", name="Create new Secret key").click()
        page.wait_for_timeout(800)
    w.shot("api-key-created")
    with w.step("api:key-created-close"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    with w.step("api:key-delete"):
        dialog = page.get_by_role("dialog", name="API Key")
        if not dialog.is_visible():
            api.get_by_role("button", name="API Key 1").click()
            dialog.wait_for()
        dialog.get_by_role("button", name="Delete").first.click()
        page.get_by_role("alertdialog", name="Delete this secret key?").get_by_role("button", name="Delete").click()
        page.wait_for_timeout(500)
    with w.step("api:keys-close"):
        page.keyboard.press("Escape")
    with w.step("api:disable"):
        api.get_by_role("switch", name="Backend Service API").click()
    with w.step("api:enable"):
        api.get_by_role("switch", name="Backend Service API").click()

    # ---- the app's MCP server
    mcp = page.get_by_role("region", name="MCP Server")
    with w.step("mcp:describe-open"):
        mcp.get_by_role("button", name="Add description").click()
        page.get_by_role("dialog", name="Add description to enable MCP server").wait_for()
    w.shot("mcp-describe")
    with w.step("mcp:enable"):
        dialog = page.get_by_role("dialog", name="Add description to enable MCP server")
        dialog.get_by_role("textbox", name="Description").fill("Trợ lý trả lời ngắn trong một câu")
        dialog.get_by_role("textbox").nth(1).fill("Tên người dùng")
        dialog.get_by_role("button", name="Enable MCP Server").click()
        dialog.wait_for(state="detached")
    w.shot("mcp-enabled")
    with w.step("mcp:regenerate"):
        mcp.get_by_role("button", name="Regenerate").click()
        page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).last.get_by_role("button", name="Confirm").click()
        page.wait_for_timeout(500)
    with w.step("mcp:disable"):
        mcp.get_by_role("switch", name="MCP Server").click()
