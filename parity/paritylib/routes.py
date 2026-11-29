"""Match concrete request paths against route templates (Flask <conv:name>, FastAPI/Go {name})."""

import re

_FLASK = re.compile(r"<(?:(?P<conv>[a-z_]+)(?:\([^)]*\))?:)?(?P<name>[^>]+)>")
_BRACE = re.compile(r"\{(?P<name>[^}]+)\}")


def template_regex(template: str) -> re.Pattern:
    out, last = [], 0
    for match in sorted([*_FLASK.finditer(template), *_BRACE.finditer(template)], key=lambda m: m.start()):
        out.append(re.escape(template[last:match.start()]))
        conv = match.groupdict().get("conv") or ""
        out.append(".+" if conv == "path" else "[^/]+")
        last = match.end()
    out.append(re.escape(template[last:]))
    return re.compile("^" + "".join(out) + "/?$")


class RouteIndex:
    def __init__(self, rows):
        """rows: iterable of (key, method, template). More literal templates win ties."""
        self.entries = []
        for key, method, template in rows:
            literal = len(_BRACE.sub("", _FLASK.sub("", template)))
            self.entries.append((method.upper(), template_regex(template), literal, key))
        self.entries.sort(key=lambda e: -e[2])

    def match(self, method: str, path: str):
        for verb, regex, _, key in self.entries:
            if verb == method.upper() and regex.match(path):
                return key
        return None
