"""web-contacts: the workspace's human input contacts (spec-05e §4).

The Contacts page lists the workspace's members (type Workspace) and its external contacts (type External, reached by
email). The flow adds an external contact with an avatar (after the form rejects a malformed email), meets the
duplicate-email error, edits the contact (an avatar picked then reset, then a new avatar saved), opens a workspace
member's contact, adds two more contacts, filters by type, searches (with no match, then clears the filters), removes
one contact from its panel and two with the bulk bar.
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

NAME, EMAIL = "Nguyễn Văn An", "an.nguyen@example.com"
RENAMED = "Nguyễn Văn Bình"
OTHERS = [("Trần Thị Cúc", "cuc.tran@example.com"), ("Lê Văn Dũng", "dung.le@example.com")]
CONTACT_PATH = r"/contacts/[0-9a-f-]{36}$"


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    first = webseed.png_file(folder / "avatar.png")
    second = webseed.png_file(folder / "avatar-2.png", rgb=(220, 90, 40))
    w.login()
    _add(page, w, first)
    _edit(page, w, second)
    _browse(page, w)
    _remove(page, w)


def _main(page):
    return page.get_by_role("main")


def _table(page):
    return _main(page).get_by_role("region", name="Contacts")


def _panel(page, name: str):
    return _main(page).get_by_role("region", name=name, exact=True)


def _pick(page, dialog, image: Path):
    """The avatar button opens the file picker; the picked image is uploaded at once."""
    with page.expect_file_chooser() as chooser:
        dialog.get_by_role("button", name="Edit Avatar").click()
    chooser.value.set_files(str(image))
    dialog.get_by_role("button", name="Reset").wait_for()


def _add_dialog(page):
    _main(page).get_by_role("button", name="Add external contact").click()
    dialog = page.get_by_role("dialog", name="Add External Contact")
    dialog.wait_for()
    return dialog


def _submit_new(page, name: str, email: str):
    dialog = _add_dialog(page)
    dialog.get_by_role("textbox", name="Name").fill(name)
    dialog.get_by_role("textbox", name="Email").fill(email)
    dialog.get_by_role("button", name="Add").click()
    dialog.wait_for(state="detached")
    _panel(page, name).wait_for()


def _contact_menu(page, name: str, item: str):
    _panel(page, name).get_by_role("button", name="More contact actions").click()
    page.get_by_role("menuitem", name=item).click()


def _add(page, w, avatar: Path):
    with w.step("list:open"):
        w.goto("/contacts")
        _table(page).get_by_role("button", name=re.compile(r"^Admin ")).wait_for()
    w.shot("contacts")
    dialog = page.get_by_role("dialog", name="Add External Contact")
    with w.step("add:open"):
        _add_dialog(page)
    with w.step("add:avatar"):
        _pick(page, dialog, avatar)
    with w.step("add:invalid"):
        dialog.get_by_role("textbox", name="Name").fill(NAME)
        dialog.get_by_role("textbox", name="Email").fill("nguyen-van-an")
        dialog.get_by_role("button", name="Add").click()
        dialog.get_by_text("Enter a valid email address.").wait_for()
    w.shot("add-invalid")
    with w.step("add"):
        dialog.get_by_role("textbox", name="Email").fill(EMAIL)
        dialog.get_by_role("button", name="Add").click()
        dialog.wait_for(state="detached")
        _panel(page, NAME).wait_for()
    w.shot("detail")
    with w.step("add:duplicate"):
        _add_dialog(page)
        dialog.get_by_role("textbox", name="Name").fill("Trùng email")
        dialog.get_by_role("textbox", name="Email").fill(EMAIL)
        dialog.get_by_role("button", name="Add").click()
        dialog.get_by_text("An external contact with this email already exists.").wait_for()
    w.shot("add-duplicate")
    with w.step("add:cancel"):
        dialog.get_by_role("button", name="Cancel").click()
        dialog.wait_for(state="detached")


def _edit(page, w, avatar: Path):
    dialog = page.get_by_role("dialog", name="Edit External Contact")
    with w.step("edit:open"):
        _contact_menu(page, NAME, "Edit")
        dialog.wait_for()
    with w.step("edit:avatar"):
        _pick(page, dialog, avatar)
    with w.step("edit:avatar-reset"):
        dialog.get_by_role("button", name="Reset").click()
        dialog.get_by_role("button", name="Reset").wait_for(state="detached")
    w.shot("edit")
    with w.step("edit:save"):
        dialog.get_by_role("textbox", name="Name").fill(RENAMED)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
        _panel(page, RENAMED).wait_for()
    with w.step("edit:avatar-open"):
        _contact_menu(page, RENAMED, "Edit")
        dialog.wait_for()
    with w.step("edit:avatar-save"):
        _pick(page, dialog, avatar)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")


def _browse(page, w):
    with w.step("member:open"):
        _table(page).get_by_role("button", name=re.compile(r"^Admin ")).click()
        _panel(page, "Admin").get_by_role("heading", name="Channels").wait_for()
    w.shot("member")
    with w.step("member:close"):
        _panel(page, "Admin").get_by_role("button", name="Close").click()
        _panel(page, "Admin").wait_for(state="detached")
    for index, (name, email) in enumerate(OTHERS, start=2):
        with w.step(f"add-{index}"):
            _submit_new(page, name, email)
    with w.step("panel:close"):
        _panel(page, OTHERS[-1][0]).get_by_role("button", name="Close").click()
        _panel(page, OTHERS[-1][0]).wait_for(state="detached")
    main = _main(page)
    for group in ("External", "Workspace", "All"):
        with w.step(f"filter:{group.lower()}"):
            main.get_by_role("radio", name=re.compile(f"^{group}")).click()
            main.get_by_role("radio", name=re.compile(f"^{group}"), checked=True).wait_for()
    search = main.get_by_role("searchbox", name="Search name or email")
    with w.step("search"):
        search.fill("bình")
        main.get_by_role("status").filter(has_text="Results: 1").wait_for()
    with w.step("search:none"):
        search.fill("zzz")
        main.get_by_role("heading", name="No matching contacts").wait_for()
    w.shot("no-match")
    with w.step("search:clear"):
        main.get_by_role("button", name="Clear filters").click()
        main.get_by_role("status").filter(has_text="Results: 4").wait_for()


def _remove(page, w):
    alert = page.get_by_role("alertdialog")
    with w.step("remove:open"):
        _table(page).get_by_role("button", name=re.compile(f"^{RENAMED} ")).click()
        _contact_menu(page, RENAMED, "Remove")
        alert.get_by_role("heading", name=f"Remove {RENAMED}?").wait_for()
    with w.step("remove"):
        alert.get_by_role("button", name="Remove").click()
        alert.wait_for(state="detached")
        _main(page).get_by_role("status").filter(has_text="Results: 3").wait_for()
    main = _main(page)
    with w.step("bulk:select"):
        main.get_by_role("checkbox", name="Select all removable contacts").click()
        main.get_by_text("2 Selected").wait_for()
    w.shot("bulk")
    with w.step("bulk:open"):
        main.get_by_role("button", name="Remove", exact=True).click()
        alert.get_by_role("heading", name="Remove contacts (2)?").wait_for()
    w.shot("bulk-remove")
    with w.step("bulk:remove"):
        alert.get_by_role("button", name="Remove").click()
        alert.wait_for(state="detached")
        main.get_by_role("radio", name="External 0").wait_for()
