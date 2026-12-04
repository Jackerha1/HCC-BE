"""web-model-providers: model providers, credentials and default models (spec-05d §2).

Every credential the flow types points at model-proxy (`PROXY_URL`) with a made-up key, and model-proxy
answers the credential checks of `openrouter/auto` (the OpenRouter plugin's check) and of the flow's own
model `parity/kiem-tra-web` itself (CHECK_MODELS): no key reaches a real service. The workspace's real
OpenRouter key ("Admin") and the chatbot's models are only looked at.

Default models: rerank model. OpenRouter: add an API key with model-proxy as its base URL, make it the
active key (its model list opens), rename it, switch back, delete it; switch one of its models off and on. OpenAI-API-compatible:
the model settings of a chatbot model (load balancing is off in the community edition); add a model,
add a second credential to it, use that one, delete the first; remove the model; the credentials list.
"""

from paritylib.flowsteps import PROXY_URL

OPENROUTER, OAI = "OpenRouter", "OpenAI-API-compatible"
KEY = "Khóa qua proxy"
MODEL, MODEL_LABEL = "parity/kiem-tra-web", "Model thử (proxy)"
CRED_1, CRED_2 = "Proxy thử", "Proxy dự phòng"


def _providers(page):
    return page.get_by_role("region", name="Model Provider")


def _keys(page):
    """The API keys of OpenRouter (the first provider), opened if they are not (choosing a key closes them)."""
    keys = page.get_by_role("dialog", name="Configure")
    if not keys.is_visible():
        _providers(page).get_by_role("button", name="Configure").first.click()
    keys.get_by_role("button", name="Add API Key").wait_for()
    return keys


def _model_settings(page, label: str):
    switch = page.get_by_role("switch", name=label)
    switch.hover()
    switch.locator("xpath=preceding::button[1]").click()  # the row's Configure button shows on hover
    settings = page.get_by_role("dialog", name="Config model")
    settings.get_by_role("button", name="Remove Model").wait_for()
    return settings


def _credential_form(form, name: str, key: str):
    form.get_by_role("textbox", name="Authorization Name").fill(name)
    form.get_by_role("textbox", name="Model display name").fill(MODEL_LABEL)
    form.get_by_role("textbox", name="API Key").fill(key)
    form.get_by_role("textbox", name="API Base URL").fill(PROXY_URL)
    form.get_by_role("textbox", name="Model context size").fill("8192")
    form.get_by_role("textbox", name="Upper bound for max tokens").fill("1024")


def run(w, ctx):
    page = w.page
    w.login()
    providers = _providers(page)
    with w.step("open"):
        w.goto("/integrations/model-provider")
        providers.get_by_role("button", name="Add Model").first.wait_for()
    w.shot("providers", full_page=True)

    # ---- default models
    defaults = page.get_by_role("dialog", name="Default Model Settings")
    picker = page.get_by_role("dialog", name="Configure model")
    with w.step("defaults:open"):
        page.get_by_role("button", name="Default Models").click()
        defaults.get_by_role("button", name="Save").wait_for()
    with w.step("defaults:rerank"):
        defaults.get_by_role("button", name="Rerank Model Configure model").click()
        picker.get_by_role("region", name=OAI).get_by_role("button", name="cohere/rerank-v3.5").click()
        defaults.get_by_role("button", name="Rerank Model cohere/rerank-v3.5").wait_for()
    w.shot("defaults")
    with w.step("defaults:save"):
        defaults.get_by_role("button", name="Save").click()
        defaults.wait_for(state="hidden")

    # ---- the API keys of a provider (OpenRouter)
    form = page.get_by_role("dialog", name="API Key Authorization Configuration")
    with w.step("key:open"):
        keys = _keys(page)
    w.shot("keys")
    with w.step("key:add"):
        keys.get_by_role("button", name="Add API Key").click()
        form.get_by_role("textbox", name="Authorization Name").fill(KEY)
        form.get_by_role("textbox", name="API Key").fill("sk-or-parity-web")
        form.get_by_role("textbox", name="API Base URL").fill(PROXY_URL)
        w.shot("key-form")
        form.get_by_role("button", name="Save").click()
        form.wait_for(state="hidden")
    with w.step("key:switch"):
        keys = _keys(page)
        keys.get_by_role("button", name=KEY).click()
        _keys(page).get_by_role("button", name=KEY, pressed=True).wait_for()
    with w.step("key:edit"):
        _keys(page).get_by_role("button", name="Edit").first.click()
        form.get_by_role("textbox", name="Authorization Name").fill(f"{KEY} (dự phòng)")
        form.get_by_role("button", name="Save").click()
        form.wait_for(state="hidden")
    confirm = page.get_by_role("alertdialog", name="Confirm deletion?")
    with w.step("key:switch-back"):
        keys = _keys(page)
        keys.get_by_role("button", name="Admin").click()
        _keys(page).get_by_role("button", name="Admin", pressed=True).wait_for()
    with w.step("key:delete"):
        _keys(page).get_by_role("button", name="Delete").first.click()
        confirm.get_by_role("button", name="Delete").click()
        _keys(page).get_by_role("button", name=f"{KEY} (dự phòng)").wait_for(state="detached")
        page.keyboard.press("Escape")

    # ---- the models of the providers (adding a key opened OpenRouter's list; open the other one)
    with w.step("models:show"):
        page.get_by_role("switch", name="Auto Router").wait_for()
        providers.get_by_role("button", name="Show Models").click()
        page.get_by_role("switch", name="google/gemma-4-31b-it").wait_for()
    with w.step("model:disable"):
        page.get_by_role("switch", name="Auto Router").click()
        page.get_by_role("switch", name="Auto Router", checked=False).wait_for()
    with w.step("model:enable"):
        page.get_by_role("switch", name="Auto Router").click()
        page.get_by_role("switch", name="Auto Router", checked=True).wait_for()
    with w.step("model:settings"):
        settings = _model_settings(page, "google/gemma-4-31b-it")
        w.shot("model-settings")
        settings.get_by_role("button", name="Cancel").click()
        settings.wait_for(state="hidden")

    # ---- add a model with its own credentials (OpenAI-API-compatible)
    add = page.get_by_role("dialog", name="Add model")
    with w.step("add:open"):
        providers.get_by_role("button", name="Add Model").last.click()
        add.get_by_role("textbox", name="Model Name", exact=True).wait_for()
    with w.step("add", timeout=60):
        add.get_by_role("textbox", name="Model Name", exact=True).fill(MODEL)
        add.get_by_role("combobox", name="Model Type").click()
        page.get_by_role("option", name="LLM").click()
        _credential_form(add, CRED_1, "sk-parity-web")
        w.shot("add-model", full_page=True)
        add.get_by_role("button", name="Add").click()
        add.wait_for(state="hidden")
        page.get_by_role("switch", name=MODEL_LABEL).wait_for()
    second = page.get_by_role("dialog", name="Add model credential")
    with w.step("credential:add", timeout=60):
        settings = _model_settings(page, MODEL_LABEL)
        settings.get_by_role("button", name=CRED_1).click()
        page.get_by_role("button", name="Add model credential").click()
        _credential_form(second, CRED_2, "sk-parity-web-2")
        second.get_by_role("button", name="Save").click()
        second.wait_for(state="hidden")
    with w.step("credential:use"):
        settings.get_by_role("button", name=CRED_1).click()
        page.get_by_role("button", name=CRED_2).click()
        settings.get_by_role("button", name=CRED_2).wait_for()
        w.shot("model-auth")
        settings.get_by_role("button", name="Save").click()
        settings.wait_for(state="hidden")
    with w.step("credential:delete"):
        settings = _model_settings(page, MODEL_LABEL)
        settings.get_by_role("button", name=CRED_2).click()
        page.get_by_role("button", name=CRED_1).wait_for()
        page.get_by_role("button", name="Delete").last.click()  # the credential not in use
        page.get_by_role("alertdialog", name="Confirm deletion?").get_by_role("button", name="Confirm").click()
        page.get_by_role("button", name=CRED_1).wait_for(state="detached")
    with w.step("model:remove"):
        settings.get_by_role("button", name="Remove Model").click()
        page.get_by_role("alertdialog", name="Confirm deletion?").get_by_role("button", name="Confirm").click()
        page.get_by_role("switch", name=MODEL_LABEL).wait_for(state="detached")
    with w.step("credentials:list"):
        providers.get_by_role("button", name="Manage Credentials").last.click()
        page.get_by_text("Custom Model Credentials").last.wait_for()
        w.shot("custom-models")
        page.keyboard.press("Escape")
