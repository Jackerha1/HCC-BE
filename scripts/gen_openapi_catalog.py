"""gen_openapi_catalog.py <catalog.json> <out.json>: HCC-BE's operation catalog of the CLI API (/openapi/v1/_catalog).

The input is the catalog a running Dify 1.20.0 serves at /openapi/v1/_catalog. Its contract is kept: operation keys,
method, path, how each input binds (path, query, body, file), effect, kind, deprecated / internal flags and the input
schema's fields and types. Its wording is not: summaries, example titles and field descriptions are replaced by
HCC-BE's own short phrases, and example values by neutral placeholders. Operations of the parts this plan leaves out
(KnowledgeFS, the marketplace) are dropped.
"""

import json
import sys

LEFT_OUT = ("knowledge-fs", "/marketplace")
VERBS = {"get": "Xem", "list": "Liệt kê", "describe": "Xem", "create": "Tạo", "update": "Cập nhật", "delete": "Xóa", "run": "Chạy",
         "check": "Kiểm tra", "import": "Nhập", "export": "Xuất", "publish": "Xuất bản", "restore": "Khôi phục", "stop": "Dừng",
         "install": "Cài", "invite": "Mời", "switch": "Chuyển", "submit": "Gửi", "upload": "Tải lên", "reset": "Đặt lại",
         "set": "Đặt", "revoke": "Thu hồi", "confirm": "Xác nhận"}


def own_summary(key: str) -> str:
    parts = key.replace("-", "_").split(".")
    verb = VERBS.get(parts[0], parts[0].capitalize())
    return f"{verb} {' '.join(p.replace('_', ' ') for p in parts[1:])}".strip()


def own_schema(schema):
    if isinstance(schema, dict):
        out = {}
        for key, value in schema.items():
            if key == "description" and isinstance(value, str):
                out[key] = "Giá trị của tham số"
            elif key == "examples" and isinstance(value, list):
                out[key] = value  # value samples of a field's type
            else:
                out[key] = own_schema(value)
        return out
    if isinstance(schema, list):
        return [own_schema(v) for v in schema]
    return schema


def neutral(value):
    """Example inputs keep their shape; sample text becomes a placeholder (ids are placeholders already)."""
    if isinstance(value, dict):
        return {k: neutral(v) for k, v in value.items()}
    if isinstance(value, list):
        return [neutral(v) for v in value]
    if isinstance(value, str) and not value.startswith("<"):
        return "<giá trị>"
    return value


def main():
    ops = json.load(open(sys.argv[1]))["ops"]
    out = {}
    for key, op in sorted(ops.items()):
        if any(part in op.get("path", "") for part in LEFT_OUT):
            continue
        item = {k: v for k, v in op.items() if k not in ("summary", "examples", "input")}
        item["summary"] = own_summary(key)
        examples = enumerate(op.get("examples") or [], 1)
        item["examples"] = [{"input": neutral(example.get("input") or {}), "title": f"Ví dụ {n}"} for n, example in examples]
        item["input"] = own_schema(op.get("input") or {})
        out[key] = item
    json.dump({"ops": out}, open(sys.argv[2], "w"), ensure_ascii=False, indent=1, sort_keys=True)
    print(f"{len(out)} operations -> {sys.argv[2]}")


if __name__ == "__main__":
    main()
