"""gen_agent_schemas.py <openapi.json> <out.py> <Root,Root,...>: pydantic v2 models for the schemas the roots reach.

The input is the API description a running Dify 1.20.0 serves at /console/api/openapi.json; the output is
apps/agent_apps/schemas.py (roots: the request payloads of the agent and skill routes, listed in that file).

Rules (pydantic's JSON schema written back to models):
- a property with "default" keeps it; one that is neither required nor defaulted had a default factory
  (the model, list or dict of its type);
- "additionalProperties": false -> extra="forbid", true -> extra="allow";
- enums become `str` Enum classes (values in ENUM_ORDER when given, the schema sorts them);
- anyOf [X, null] -> X | None; allOf [ref] -> ref; oneOf + discriminator -> tagged union;
- string constraints (minLength, maxLength, pattern), numeric bounds, const -> Literal.
"""

import json
import keyword
import re
import sys

ENUM_ORDER = {
    # The order Dify's validation messages list (the API description sorts enum values).
    "ComposerSaveStrategy": ["node_job_only", "save_to_current_version", "save_as_new_version", "save_as_new_agent", "save_to_roster"],
    "ComposerVariant": ["workflow", "agent_app"],
    "FileScanFallbackAction": ["block", "allow"],
    "RBACResourceType": ["app", "dataset", "agent"],
}

# Field names the answers use where a property's name is reserved by pydantic (the property stays the alias
# accepted on input): `metadata_filtering.model_config` is answered as `metadata_model_config` (flow zd).
FIELD_NAMES = {("AgentKnowledgeMetadataFilteringConfig", "model_config"): "metadata_model_config"}

spec = json.load(open(sys.argv[1]))
out_path = sys.argv[2]
roots = sys.argv[3].split(",")
schemas = spec["components"]["schemas"]
REF = re.compile(r"#/components/schemas/([A-Za-z0-9_]+)")


def closure(names):
    seen, stack = [], list(names)
    while stack:
        name = stack.pop()
        if name in seen or name not in schemas:
            continue
        seen.append(name)
        stack.extend(REF.findall(json.dumps(schemas[name])))
    return seen


names = closure(roots)
enums = {n for n in names if "enum" in schemas[n] and schemas[n].get("type") in ("string", None)}
objects = [n for n in names if n not in enums]


def ref_name(node):
    return node["$ref"].rsplit("/", 1)[-1]


def is_object_ref(name):
    s = schemas.get(name, {})
    return name not in enums and (s.get("type") == "object" or "properties" in s)


def py_type(node) -> str:
    if "$ref" in node:
        return ref_name(node)
    if "allOf" in node and len(node["allOf"]) == 1:
        return py_type(node["allOf"][0])
    if "oneOf" in node:
        parts = [py_type(x) for x in node["oneOf"]]
        union = " | ".join(parts)
        disc = (node.get("discriminator") or {}).get("propertyName")
        if disc:
            return f"Annotated[{union}, Field(discriminator={disc!r})]"
        return union
    if "anyOf" in node:
        parts = []
        for x in node["anyOf"]:
            parts.append("None" if x.get("type") == "null" else constrained(x))
        return " | ".join(dict.fromkeys(parts))
    if "const" in node:
        return f"Literal[{node['const']!r}]"
    if "enum" in node:
        return "Literal[" + ", ".join(repr(v) for v in node["enum"]) + "]"
    t = node.get("type")
    if isinstance(t, list):
        return " | ".join("None" if x == "null" else py_type({**node, "type": x}) for x in t)
    if t == "string":
        if node.get("format") == "uuid":
            return "uuid.UUID"
        return "str"
    if t == "integer":
        return "int"
    if t == "number":
        return "float"
    if t == "boolean":
        return "bool"
    if t == "null":
        return "None"
    if t == "array":
        return f"list[{constrained(node.get('items') or {})}]"
    if t == "object" or "additionalProperties" in node:
        extra = node.get("additionalProperties")
        if isinstance(extra, dict) and extra:
            return f"dict[str, {constrained(extra)}]"
        return "dict[str, Any]"
    return "Any"


def constraints(node) -> list[str]:
    out = []
    for key, arg in (("minLength", "min_length"), ("maxLength", "max_length"), ("pattern", "pattern"), ("minimum", "ge"),
                     ("maximum", "le"), ("exclusiveMinimum", "gt"), ("exclusiveMaximum", "lt"), ("minItems", "min_length"),
                     ("maxItems", "max_length")):
        if key in node:
            out.append(f"{arg}={node[key]!r}")
    return out


def constrained(node) -> str:
    base = py_type(node)
    cons = constraints(node)
    if cons and "anyOf" not in node:
        return f"Annotated[{base}, Field({', '.join(cons)})]"
    return base


def field_name(name: str) -> tuple[str, str | None]:
    ident = re.sub(r"\W", "_", name)
    if keyword.iskeyword(ident) or ident.startswith("_") or ident in ("model_config", "schema", "json", "copy", "validate"):
        ident = ident.strip("_") + "_"
    return (ident, name) if ident != name else (name, None)


lines = ['"""Request payloads of the agent and skill routes [Hợp đồng: API description of Dify 1.20.0, /console/api/openapi.json].',
         "",
         "Generated by scripts/gen_agent_schemas.py from the schemas of the running Dify's API description (rules: defaulted",
         "fields keep their default, optional fields without one take a fresh object, closed objects forbid extra keys).",
         "Do not edit by hand: regenerate, then adjust ENUM_ORDER in the generator when a message lists an enum in another",
         "order.",
         "",
         "Roots: " + ", ".join(roots) + '."""',
         "",
         "# ruff: noqa: E501",
         "from __future__ import annotations",
         "",
         "import uuid",
         "from enum import StrEnum",
         "from typing import Annotated, Any, Literal",
         "",
         "from pydantic import BaseModel, ConfigDict, Field",
         ""]
for name in sorted(enums):
    values = ENUM_ORDER.get(name) or schemas[name]["enum"]
    lines += ["", f"class {name}(StrEnum):"]
    symbols = {"<": "LT", "=": "EQ", ">": "GT", "≠": "NE", "≤": "LE", "≥": "GE"}
    for v in values:
        member = symbols.get(str(v)) or re.sub(r"\W", "_", str(v)).upper() or "EMPTY"
        if member.strip("_") == "":
            member = "V_" + str(abs(hash(v)) % 10000)
        if member[0].isdigit():
            member = "V_" + member
        lines.append(f"    {member} = {v!r}")
    lines.append("")

for name in sorted(objects):
    s = schemas[name]
    if "properties" not in s and s.get("type") != "object":
        lines += ["", f"{name} = {py_type(s)}", ""]
        continue
    lines += ["", f"class {name}(BaseModel):"]
    aliased = any(field_name(p)[1] or (name, p) in FIELD_NAMES for p in (s.get("properties") or {}))
    extra = {False: '"forbid"', True: '"allow"'}.get(s.get("additionalProperties"))
    options = ([f"extra={extra}"] if extra else []) + (["validate_by_name=True", "validate_by_alias=True"] if aliased else [])
    if options:
        lines.append(f"    model_config = ConfigDict({', '.join(options)})")
    required = set(s.get("required") or [])
    props = s.get("properties") or {}
    if not props:
        lines.append("    pass")
    for prop, node in props.items():
        ident, alias = (FIELD_NAMES[(name, prop)], prop) if (name, prop) in FIELD_NAMES else field_name(prop)
        if "anyOf" in node:  # the field's constraints apply to its non-null branch: keep the union plain
            typ = " | ".join(dict.fromkeys("None" if x.get("type") == "null" else py_type(x) for x in node["anyOf"]))
        else:
            typ = constrained(node)
        args = []
        if "anyOf" in node:
            # constraints of the non-null branch
            for x in node["anyOf"]:
                if x.get("type") != "null":
                    args += constraints(x)
        if "default" in node:
            enum_default = typ in enums and isinstance(node["default"], str)
            args.insert(0, f"default={typ}({node['default']!r})" if enum_default else f"default={node['default']!r}")
        elif prop not in required:
            inner = node.get("allOf", [node])[0] if "allOf" in node else node
            if "$ref" in inner and is_object_ref(ref_name(inner)):
                args.insert(0, f"default_factory=lambda: {ref_name(inner)}()")
            elif inner.get("type") == "array":
                args.insert(0, "default_factory=list")
            elif inner.get("type") == "object":
                args.insert(0, "default_factory=dict")
            else:
                args.insert(0, "default=None")
        if alias:
            args.append(f"alias={alias!r}")
        if typ.startswith("Annotated[") and "Field(discriminator" not in typ and args:
            # move constraints out of Annotated into the field call
            match = re.match(r"Annotated\[(.*), Field\((.*)\)\]$", typ)
            if match is None:
                raise SystemExit(f"cannot split {name}.{prop}: {typ}")
            typ = match.group(1)
            args = args + [match.group(2)]
        lines.append(f"    {ident}: {typ}" + (f" = Field({', '.join(args)})" if args else ""))
    lines.append("")

lines += ["", "for _model in list(globals().values()):",
          "    if isinstance(_model, type) and issubclass(_model, BaseModel) and _model is not BaseModel:",
          "        _model.model_rebuild()", ""]
# imports the models use, and only those (a file of a few roots may need no ConfigDict or uuid)
body = "\n".join(line for line in lines if not line.startswith(("import ", "from ")))
for index, line in enumerate(lines):
    if line.startswith("import uuid"):
        lines[index] = line if re.search(r"\buuid\b", body) else None
    elif line.startswith("from ") and line != "from __future__ import annotations":
        source, names = line.split(" import ")
        used = [n for n in names.split(", ") if re.search(rf"\b{n}\b", body)]
        lines[index] = f"{source} import {', '.join(used)}" if used else None
lines = [line for line in lines if line is not None]
open(out_path, "w").write("\n".join(lines))
print(len(enums), "enums", len(objects), "objects ->", out_path)
