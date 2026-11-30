"""From a document's extracted parts to its chunks, for every process rule mode [Hợp đồng].

  automatic     default rules (remove extra spaces, 500 characters, overlap 50), recursive splitting
  custom        the user's separator, maximum length, overlap and pre-processing rules (a preview leaves
                the overlap out)
  hierarchical  parents (each part cut on the parent separator, or the whole document for
                `full-doc`), each parent cut into children on the child separator
Lengths are counted in characters. A chunk keeps the hash of its text before leading punctuation
is dropped (index_node_hash); the stored text is the stripped one.

An estimate (preview before indexing) cleans the text for `custom` and paragraph-mode `hierarchical`
rules, not for `automatic` ones, as Dify 1.20.0 does; full-doc parents are never cleaned. Indexing
always cleans with the rules saved for the document.
"""

import json
from dataclasses import dataclass, field

from . import clean, split
from .extract import Part
from .model_calls import text_hash

AUTOMATIC_RULES: dict = {
    "pre_processing_rules": [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": False}],
    "segmentation": {"delimiter": "\n", "max_tokens": 500, "chunk_overlap": 50},
}


@dataclass
class Chunk:
    content: str
    hash: str
    metadata: dict = field(default_factory=dict)
    children: list["Chunk"] = field(default_factory=list)
    raw: str = ""


def stored_rules(mode: str, rules: dict | None) -> dict | None:
    """The rules a process rule row keeps (automatic mode stores the defaults)."""
    return AUTOMATIC_RULES if mode == "automatic" else rules


def separator_of(segmentation: dict) -> str:
    value = segmentation.get("separator", segmentation.get("delimiter", "\n"))
    return value.replace("\\n", "\n") if isinstance(value, str) else "\n"


def _chunks(texts: list[str], metadata: dict) -> list[Chunk]:
    out = []
    for text in texts:
        content = clean.strip_leading_symbols(text).strip()
        if content:
            out.append(Chunk(content, text_hash(text), dict(metadata), raw=text))
    return out


def chunk_parts(parts: list[Part], mode: str, rules: dict | None, doc_form: str, *, estimate: bool = False) -> list[Chunk]:
    rules = rules or {}
    # A preview cleans custom and paragraph-mode text with the given rules and leaves automatic text as
    # it is (flows b and k); full-doc parents are never cleaned (below).
    if mode == "automatic":
        effective = None if estimate else AUTOMATIC_RULES
    else:
        effective = rules
    pre = (effective or {}).get("pre_processing_rules") or []
    if (doc_form == "hierarchical_model" or mode == "hierarchical") and rules.get("parent_mode") == "full-doc":
        # Full-doc parents are built from the raw parts (no cleaning).
        return _full_doc([(clean.base(part.text), part.metadata) for part in parts], rules, estimate)
    texts = [(clean.clean(part.text, pre), part.metadata) for part in parts]
    if doc_form == "hierarchical_model" or mode == "hierarchical":
        return _hierarchical(texts, rules, estimate)
    if mode == "automatic":
        seg = AUTOMATIC_RULES["segmentation"]
        return [c for text, meta in texts for c in _chunks(split.automatic(text, seg["max_tokens"], seg["chunk_overlap"]), meta)]
    seg = rules.get("segmentation") or {}
    size = int(seg.get("max_tokens") or 500)
    # Parts are hashed as cut (a trailing newline included) and stored stripped; the chunk overlap applies
    # when indexing, a preview shows the chunks without it (measured, flows k and n).
    overlap = 0 if estimate else int(seg.get("chunk_overlap") or 0)
    return [c for text, meta in texts for c in _chunks(split.fixed(text, separator_of(seg), size, overlap, strip=False), meta)]


def _full_doc(texts: list[tuple[str, dict]], rules: dict, estimate: bool) -> list[Chunk]:
    """The whole document is one parent: every part prefixed with a newline, nothing stripped. A preview
    shows the parts joined by newlines (the same text without its first newline; flows k and p)."""
    whole = "".join("\n" + text for text, _ in texts)
    if not whole.strip():
        return []
    parent = Chunk(whole[1:] if estimate else whole, text_hash(whole), dict(texts[0][1]) if texts else {}, raw=whole)
    return _with_children([parent], rules)


def _hierarchical(texts: list[tuple[str, dict]], rules: dict, estimate: bool = False) -> list[Chunk]:
    """Parents keep their text as cut (a document's last parent keeps its final newline; no leading
    punctuation is dropped); a preview shows them stripped."""
    seg = rules.get("segmentation") or {}
    size = int(seg.get("max_tokens") or 500)
    parents = []
    for text, meta in texts:
        for piece in split.fixed(text, separator_of(seg), size, 0, strip=False):
            parents.append(Chunk(piece.strip() if estimate else piece, text_hash(piece), dict(meta), raw=piece))
    return _with_children(parents, rules)


def _with_children(parents: list[Chunk], rules: dict) -> list[Chunk]:
    """Children are cut from the parent on the child separator and kept as cut (leading punctuation and
    trailing spaces stay; empty pieces are dropped)."""
    sub = rules.get("subchunk_segmentation") or {}
    child_size = int(sub.get("max_tokens") or 200)
    for parent in parents:
        parent.children = [Chunk(t, text_hash(t), dict(parent.metadata), raw=t)
                           for t in split.fixed(parent.raw, separator_of(sub), child_size, 0, strip=False) if t]
    return parents


def rules_text(mode: str, rules: dict | None) -> str | None:
    value = stored_rules(mode, rules)
    return json.dumps(value, ensure_ascii=False) if value is not None else None
