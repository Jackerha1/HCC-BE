"""web-plugins: the integrations shell and plugin management (spec-05d §1).

No marketplace and no GitHub in the browser: it resolves only localhost, so the GitHub install step and
the version list of a marketplace plugin fail on the page, as they do offline. The packages: "General
Chunker" 0.0.16 from the plugin daemon's package store (the baseline has it stored, not installed) and
0.0.17, kept in HCC/backups/plugin-packages (the daemon downloaded it once; a baseline restore removes it).

On the tool plugin page: change who can install and who can debug; look at the debugging key; try a GitHub
repository (its releases cannot be read); install General Chunker 0.0.16 from its package, open its detail
and README, start removing it from the detail and cancel; update it to 0.0.17 from a package (it installs
in the background, or within the dialog when it is quick), open the install tasks and clear them; remove it
from its card. On the model provider page: the version menu and the actions menu of a marketplace plugin;
auto-update of the model plugins: patch versions only, only the selected plugin.
"""

import re
import shutil
import tempfile
from pathlib import Path

from paritylib import config
from paritylib.flowsteps import PACKAGES

KEPT = config.ROOT.parents[1] / "backups" / "plugin-packages"
CHUNKER_OLD, CHUNKER = "general_chunker:0.0.16", "general_chunker:0.0.17"


def _package(folder: Path, name: str) -> Path:
    """Copy a stored package to a file the browser can pick (`<name>-<version>.difypkg`)."""
    source = next(p for store in (PACKAGES, KEPT) for p in (store / "langgenius").glob(f"{name}@*"))
    target = folder / (name.replace(":", "-") + ".difypkg")
    shutil.copyfile(source, target)
    return target


def _install_menu(page, item: str):
    page.get_by_role("main").get_by_role("button", name="Install").first.click()
    return page.get_by_role("menuitem", name=item)


def _upload(page, package: Path):
    with page.expect_file_chooser() as chooser:
        _install_menu(page, "Local Package File").click()
    chooser.value.set_files(str(package))
    page.get_by_role("dialog", name="Install Integration").get_by_role("button", name="Install").wait_for()


def _install(page):
    page.get_by_role("dialog", name="Install Integration").get_by_role("button", name="Install").click()
    done = page.get_by_role("dialog", name="Installation successful")
    done.wait_for(timeout=120_000)
    done.get_by_role("button", name="Close").last.click()
    done.wait_for(state="hidden")


def _card(page, name: str):
    return page.get_by_role("region", name="Tool").get_by_role("button", name=name, exact=True)


def _version(page, version: str, timeout: float = 30_000):
    """The installed plugin's card shows its version (the built-in tools show none)."""
    page.get_by_role("region", name="Tool").get_by_text(version, exact=True).wait_for(timeout=timeout)


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    chunker_old, chunker = _package(folder, CHUNKER_OLD), _package(folder, CHUNKER)
    w.login()
    with w.step("open"):
        w.goto("/integrations/tools/built-in")
        page.get_by_role("status").filter(has_text="4 results").wait_for()  # the four built-in tools
    w.shot("tool-plugins", full_page=True)

    # ---- permissions and debugging
    permissions = page.get_by_role("dialog", name="Permissions")
    with w.step("permissions:open"):
        page.get_by_role("button", name="Permissions").click()
        permissions.wait_for()
    with w.step("permissions:install-everyone"):
        permissions.get_by_role("radio", name="Who can install and manage?: Everyone").click()
        permissions.get_by_role("radio", name="Who can install and manage?: Everyone", checked=True).wait_for()
    with w.step("permissions:debug-admins"):
        permissions.get_by_role("radio", name="Who can debug?: Admins").click()
        permissions.get_by_role("radio", name="Who can debug?: Admins", checked=True).wait_for()
    w.shot("permissions")
    debugging = page.get_by_role("dialog", name="Debugging")
    with w.step("debugging"):
        permissions.get_by_role("button", name="Close").click()
        permissions.wait_for(state="hidden")
        page.get_by_role("button", name="Debugging").click()
        debugging.get_by_role("group", name="Key").wait_for()
        w.shot("debugging")
        debugging.get_by_role("button", name="Close").click()
        debugging.wait_for(state="hidden")

    # ---- install sources
    github = page.get_by_role("dialog", name="Install integration from GitHub")
    with w.step("github"):
        _install_menu(page, "GitHub").click()
        github.get_by_role("textbox", name="GitHub repository").fill("https://github.com/langgenius/dify-official-plugins")
        github.get_by_role("button", name="Next").click()
        page.get_by_role("region", name="Notifications").get_by_text(
            "Unable to retrieve releases. Please try again later.").wait_for()
        w.shot("github")
        github.get_by_role("button", name="Close").click()
        github.wait_for(state="hidden")
    with w.step("package:upload"):
        _upload(page, chunker_old)
    w.shot("install")
    with w.step("package:install", timeout=150):
        _install(page)
        _version(page, "0.0.16")
    w.shot("installed", full_page=True)

    # ---- the detail of an installed plugin
    detail = page.get_by_role("dialog").filter(has_text="general_chunker")
    with w.step("detail:open"):
        _card(page, "General Chunker").click()
        detail.get_by_role("button", name="Need help? Check the README.").wait_for()
    w.shot("detail")
    readme = page.get_by_role("dialog", name="README")
    with w.step("detail:readme"):
        detail.get_by_role("button", name="More actions").click()
        page.get_by_role("menuitem", name="View README").click()
        readme.get_by_role("heading", level=1).wait_for()
    w.shot("readme")
    with w.step("detail:readme-close"):
        readme.get_by_role("button", name="Close").click()
        readme.wait_for(state="hidden")
    remove = page.get_by_role("alertdialog", name="Remove integration")
    with w.step("detail:remove-cancel"):
        detail.get_by_role("button", name="More actions").click()
        page.get_by_role("menuitem", name="Remove").click()
        remove.wait_for()
        remove.get_by_role("button", name="Cancel").click()
        remove.wait_for(state="hidden")
        detail.get_by_role("button", name="Close").click()
        detail.wait_for(state="hidden")

    # ---- update an installed plugin from a package of a newer version
    with w.step("update:upload"):
        _upload(page, chunker)
        page.get_by_role("dialog", name="Install Integration").get_by_text("0.0.16 -> 0.0.17").wait_for()
    w.shot("update")
    with w.step("update", timeout=150):
        # 0.0.17 first sets up its Python environment, downloading its packages (10-15 s here). The dialog asks for
        # the install task again about 10 s after Install: done by then, it turns into "Installation successful";
        # otherwise it closes and the update goes on in the background. Both end with the task listed as installed.
        page.get_by_role("dialog", name="Install Integration").get_by_role("button", name="Install").click()
        page.get_by_role("dialog", name="Install Integration").wait_for(state="hidden")
        done = page.get_by_role("dialog", name="Installation successful")
        done.or_(page.get_by_role("region", name="Tool").get_by_text("0.0.17", exact=True)).first.wait_for(timeout=120_000)
        if done.is_visible():
            done.get_by_role("button", name="Close").last.click()
            done.wait_for(state="hidden")
        _version(page, "0.0.17")
    tasks = page.get_by_role("button", name=re.compile(r"^\d+ integrations installed successfully$"))
    with w.step("tasks:open"):
        tasks.click()
        page.get_by_role("region", name="Installing integrations").wait_for()
    w.shot("tasks")
    with w.step("tasks:clear"):
        page.get_by_role("button", name="Successfully Installed Integrations Clear all").click()
        tasks.wait_for(state="detached")
    with w.step("card:remove"):
        _card(page, "General Chunker").hover()
        _card(page, "General Chunker").locator("xpath=following::button[1]").click()
        remove.wait_for()
        w.shot("remove")
        remove.get_by_role("button", name="Confirm").click()
        _card(page, "General Chunker").wait_for(state="detached")

    # ---- a marketplace plugin, on the model provider page
    providers = page.get_by_role("region", name="Model Provider")
    with w.step("models:open"):
        page.get_by_role("navigation", name="Integrations").get_by_role("link", name="Model Provider").click()
        w.wait_path("/integrations/model-provider")
        providers.get_by_role("button", name="0.4.0").wait_for()
    with w.step("marketplace:versions"):
        providers.get_by_role("button", name="0.4.0").click()
        page.get_by_role("menu", name="Switch Version").get_by_role("menuitem", name="Retry").wait_for()
        w.shot("marketplace-versions")
        page.keyboard.press("Escape")
        page.get_by_role("menu", name="Switch Version").wait_for(state="hidden")
    with w.step("marketplace:actions"):
        providers.get_by_role("button", name="More actions").first.click()
        page.get_by_role("menuitem", name="View on Marketplace").wait_for()
        w.shot("marketplace-actions")
        page.keyboard.press("Escape")
        page.get_by_role("menuitem", name="View on Marketplace").wait_for(state="hidden")

    # ---- auto-update of the model plugins
    auto = page.get_by_role("dialog", name="Auto-update Settings")
    with w.step("auto-update:open"):
        page.get_by_role("button", name="Auto-update Latest").click()
        auto.get_by_role("button", name="Save").wait_for()
    with w.step("auto-update:pick"):
        auto.get_by_role("radio", name="Fix only").click()
        auto.get_by_role("radio", name="Only selected").click()
        auto.get_by_role("button", name="Select integrations").click()
        page.get_by_role("checkbox", name="OpenRouter").click()
        page.keyboard.press("Escape")
        auto.get_by_text("Only the following 1 integration will auto-update").wait_for()
    w.shot("auto-update")
    with w.step("auto-update:save"):
        auto.get_by_role("button", name="Save").click()
        page.get_by_role("button", name="Auto-update Fix only").wait_for()
