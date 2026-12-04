"""Canvas actions shared by the canvas flows (`web-canvas-*`, Phase 11 step 0).

Observed on the running UI only: roles and labels of the rendered page, plus the public data attributes of the React
Flow library the canvas uses (`.react-flow__node[data-id]`, handles with `data-nodeid`/`data-handlepos`, edges with
`aria-label="Connection from A to B"`). Never Dify's web source.

The canvas saves its draft (`POST .../workflows/draft`) about 5 s after the last change of the graph or the viewport.
A step that changes either runs in `edit(...)`, which waits for that save, so the save belongs to the same step on
every recording.
"""

import contextlib
import re

DRAFT = "*/workflows/draft"


def canvas(w):
    return w.page.get_by_role("region", name="Workflow")


def node(w, title: str):
    """The node whose title is exactly `title`. A node's accessible name is its controls then its content, so the title
    comes right after "Add Node" or "More" (or first): a node that only lists `title` among its variables (an aggregator
    listing "Notion / content") does not match. Sticky notes have neither and fall back to their text."""
    named = w.page.get_by_role("button", name=re.compile(rf"(^|Add Node |More ){re.escape(title)}( |$)"))
    by_name = canvas(w).locator(".react-flow__node").and_(named)
    by_text = canvas(w).locator(".react-flow__node").filter(has=w.page.get_by_text(title, exact=True))
    return by_name.first if by_name.count() else by_text.first


def node_id(w, title: str) -> str:
    return node(w, title).get_attribute("data-id")


def panel(w, title: str | None = None):
    """The node configuration panel (of the node `title`, or whichever is open)."""
    name = f"{title} Node configuration panel" if title else re.compile("Node configuration panel$")
    return w.page.get_by_role("region", name=name)


def close_panel(w):
    open_panel = panel(w)
    if open_panel.count():
        open_panel.first.get_by_role("button", name="Close").click()
        open_panel.first.wait_for(state="detached")


def picker(w, name: str = "Add Node"):
    return w.page.get_by_role("dialog", name=name)


def pick(w, kind: str, tab: str | None = None, name: str = "Add Node"):
    """Choose a block in the open node picker (tab Nodes by default)."""
    dialog = picker(w, name)
    if tab:
        dialog.get_by_role("tab", name=tab).click()
    dialog.get_by_role("button", name=kind, exact=True).first.click()


def add_after(w, title: str, kind: str, tab: str | None = None, handle: str = "source"):
    """Click the outgoing handle of `title` (`handle` = the branch: source, true, false, a class id...) and pick `kind`."""
    canvas(w).locator(f'[data-nodeid="{node_id(w, title)}"][data-handlepos="right"][data-handleid="{handle}"]').click()
    pick(w, kind, tab)


def edges(w) -> list[str]:
    return canvas(w).locator(".react-flow__edge").evaluate_all("els => els.map(e => e.getAttribute('aria-label'))")


def wait_edges(w, check, timeout: float = 10):
    """Wait until the list of edge labels satisfies `check`."""
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        if check(edges(w)):
            return
        w.page.wait_for_timeout(100)
    raise TimeoutError(f"[{w.step_name}] edges never matched: {edges(w)}")


def _edge_point(w, source: str, target: str, t: float) -> tuple[float, float]:
    return w.page.evaluate("""([label, t]) => {
        const p = document.querySelector(`.react-flow__edge[aria-label="${label}"] path`);
        const pt = p.getPointAtLength(p.getTotalLength() * t);
        const m = p.getScreenCTM();
        return [pt.x * m.a + pt.y * m.c + m.e, pt.x * m.b + pt.y * m.d + m.f];
    }""", [f"Connection from {source} to {target}", t])


def insert_on_edge(w, source: str, target: str, kind: str):
    """Hover the edge source -> target and use the add button in its middle to insert `kind` between them."""
    x, y = _edge_point(w, source, target, 0.5)
    w.page.mouse.move(x, y)
    buttons = w.page.locator(".react-flow__edgelabel-renderer").get_by_role("button", name="Add Node")
    best = min(range(buttons.count()), key=lambda k: _distance(buttons.nth(k).bounding_box(), x, y))
    buttons.nth(best).click()
    pick(w, kind)


def _distance(box, x, y) -> float:
    return (box["x"] + box["width"] / 2 - x) ** 2 + (box["y"] + box["height"] / 2 - y) ** 2 if box else 1e12


def select_edge(w, source: str, target: str):
    """Select the edge source -> target from the keyboard (focus it, Enter): a click lands on the add button in its
    middle or on a handle when the nodes are close."""
    canvas(w).locator(f'.react-flow__edge[aria-label="Connection from {source} to {target}"]').focus()
    w.page.keyboard.press("Enter")


def connect(w, source: str, target: str, handle: str = "source"):
    """Drag from the outgoing handle of `source` to the incoming handle of `target`."""
    src = canvas(w).locator(f'[data-nodeid="{node_id(w, source)}"][data-handlepos="right"][data-handleid="{handle}"]')
    dst = canvas(w).locator(f'[data-nodeid="{node_id(w, target)}"][data-handlepos="left"]')
    a, b = src.bounding_box(), dst.bounding_box()
    mouse = w.page.mouse
    mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2)
    mouse.down()
    mouse.move((a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2, steps=5)
    mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=5)
    mouse.up()


def node_menu(w, title: str, item: str):
    """The node's More menu (Run this step, Change Node, Copy, Duplicate, Delete, View Docs)."""
    target = node(w, title)
    target.hover()
    target.get_by_role("button", name="More").click()
    w.page.get_by_role("menuitem", name=re.compile("^" + re.escape(item))).click()


def zoom(w, item: str):
    """The zoom menu at the bottom of the canvas: 200%, 100%, 75%, 50%, 25%, Zoom to Fit, and view toggles."""
    w.page.get_by_role("button", name=re.compile(r"^\d+%$")).click()
    w.page.get_by_role("menuitem", name=re.compile("^" + re.escape(item))).click()


@contextlib.contextmanager
def edit(w, name: str, saves: int = 1, quiet: float = 0.8, timeout: float = 60):
    """A step that changes the graph or the viewport: waits for the draft save(s) it causes."""
    with w.step(name, quiet=quiet, timeout=timeout) as page:
        yield page
        w.wait_request("POST", DRAFT, count=saves)


def settings(w, title: str | None = None):
    """The SETTINGS tab of a node's panel."""
    return panel(w, title).get_by_role("tabpanel", name="SETTINGS")


def pick_variable(w, label: str):
    """Choose `label` ("<name> <type>", e.g. "cau_hoi string") in the open variable picker of a "Set variable" field."""
    w.page.get_by_role("dialog").filter(has=w.page.get_by_role("searchbox", name="Search variable"), visible=True).last.get_by_role(
        "button", name=label, exact=True).click()


def type_variable(w, label: str, trigger: str = "{"):
    """In a prompt editor that has the focus: type the trigger and choose `label` in the variable menu it opens."""
    w.page.keyboard.type(trigger)
    menu = w.page.get_by_role("listbox", name="Typeahead menu").filter(has=w.page.get_by_role("searchbox"), visible=True).last
    menu.get_by_role("button", name=label, exact=True).click()


def next_step(w, title: str, kind: str, branch: int = 0, tab: str | None = None):
    """The panel's "Select Next Step" (branch `branch` of a branching node) and pick `kind`."""
    panel(w, title).get_by_role("button", name="Select Next Step").nth(branch).click()
    pick(w, kind, tab)


def switch_after(scope, text: str):
    """The first switch after the label `text` (switches without an accessible name)."""
    return scope.locator(f'xpath=.//*[normalize-space(text())="{text}"]/following::*[@role="switch"][1]')


def code_editor(scope):
    """Replace the text of the Monaco editor in `scope` (code, template, JSON schema)."""
    return scope.locator(".view-lines").first


def set_code(w, scope, text: str):
    code_editor(scope).click()
    w.page.keyboard.press("Meta+a")
    w.page.keyboard.press("Delete")
    w.page.keyboard.insert_text(text)  # raw text: no auto-indent or bracket completion
