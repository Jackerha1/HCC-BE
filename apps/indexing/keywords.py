"""Keyword index of `economy` datasets: jieba TF-IDF keywords per segment and a keyword table
per dataset (table `dataset_keyword_tables`) [Hợp đồng: KEYWORD_STORE=jieba, keyword_number].

Measured on Dify 1.20.0 (parity flow m): a segment keeps the `keyword_number` best jieba TF-IDF
keywords plus the word pieces of multi-word keywords; English stop words never become keywords
(e.g. "do"). The table maps each keyword to the index node ids of its segments and is stored as
{"__type__": "keyword_table", "__data__": {"index_id": <dataset id>, "summary": null, "table": {...}}}.
A keyword search ranks segments by how many query keywords they share; Dify returns them with
score 0.
"""

import json
import logging
import re
from collections import defaultdict
from functools import lru_cache

from django.db import IntegrityError, transaction

from apps.datasets.models import Dataset, DatasetKeywordTable, DocumentSegment

WORD = re.compile(r"\w+")
# Common English function words (written for this project). Vietnamese text reaches jieba as short
# Latin fragments ("do", "an", "in"...), and those fragments must not become keywords.
ENGLISH_STOP_WORDS = frozenset(
    """
a about above after again against all am an and any are aren't as at be because been before being below between both but by
can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further had hadn't has
hasn't have haven't having he he'd he'll he's her here here's hers herself him himself his how how's i i'd i'll i'm i've if in
into is isn't it it's its itself let's me more most mustn't my myself no nor not of off on once only or other ought our ours
ourselves out over own same shan't she she'd she'll she's should shouldn't so some such than that that's the their theirs them
themselves then there there's these they they'd they'll they're they've this those through to too under until up very was
wasn't we we'd we'll we're we've were weren't what what's when when's where where's which while who who's whom why why's with
won't would wouldn't you you'd you'll you're you've your yours yourself yourselves
""".split()
)


@lru_cache(maxsize=1)
def _tfidf():
    import jieba
    import jieba.analyse

    jieba.setLogLevel(logging.WARNING)
    extractor = jieba.analyse.TFIDF()
    extractor.stop_words = set(extractor.stop_words) | ENGLISH_STOP_WORDS
    return extractor


def extract(text: str, limit: int | None = 10) -> set[str]:
    found = _tfidf().extract_tags(sentence=text, topK=limit)
    out = set(found)
    for keyword in found:
        pieces = WORD.findall(keyword)
        if len(pieces) > 1:
            out.update(p for p in pieces if p not in ENGLISH_STOP_WORDS)
    return out


def _load(dataset: Dataset) -> tuple[DatasetKeywordTable | None, dict[str, set[str]]]:
    row = DatasetKeywordTable.objects.filter(dataset_id=dataset.id).first()
    if row is None:
        return None, {}
    data = json.loads(row.keyword_table or "{}").get("__data__") or {}
    return row, {k: set(v) for k, v in (data.get("table") or {}).items()}


def _locked(dataset: Dataset) -> DatasetKeywordTable:
    """The dataset's keyword table row, locked for this transaction. Index tasks of one dataset run in
    parallel (one per document), so the row is created once (a concurrent insert loses on the unique
    dataset_id and reads the winner's row) and every read-modify-write holds the row lock."""
    if not DatasetKeywordTable.objects.filter(dataset_id=dataset.id).exists():
        try:
            with transaction.atomic():
                DatasetKeywordTable.objects.create(dataset_id=dataset.id, keyword_table=_text(dataset, {}), data_source_type="database")
        except IntegrityError:
            pass
    return DatasetKeywordTable.objects.select_for_update().get(dataset_id=dataset.id)


def _table(row: DatasetKeywordTable) -> dict[str, set[str]]:
    data = json.loads(row.keyword_table or "{}").get("__data__") or {}
    return {k: set(v) for k, v in (data.get("table") or {}).items()}


def _text(dataset: Dataset, table: dict[str, set[str]]) -> str:
    return json.dumps(
        {
            "__type__": "keyword_table",
            "__data__": {"index_id": str(dataset.id), "summary": None, "table": {k: list(v) for k, v in table.items() if v}},
        },
        ensure_ascii=False,
    )


def _save(dataset: Dataset, row: DatasetKeywordTable | None, table: dict[str, set[str]]) -> None:
    text = _text(dataset, table)
    if row is None:
        DatasetKeywordTable.objects.create(dataset_id=dataset.id, keyword_table=text, data_source_type="database")
    else:
        DatasetKeywordTable.objects.filter(id=row.id).update(keyword_table=text)


def add_segments(dataset: Dataset, segments, given: dict | None = None) -> None:
    """Index segments: their own keywords when given (segment API), else extracted ones."""
    limit = dataset.keyword_number or 10
    found = {}
    for segment in segments:
        found[segment] = set((given or {}).get(str(segment.id)) or []) or extract(segment.content, limit)
    with transaction.atomic():
        row = _locked(dataset)
        table = _table(row)
        for segment, words in found.items():
            for word in words:
                table.setdefault(word, set()).add(segment.index_node_id)
            DocumentSegment.objects.filter(id=segment.id).update(keywords=list(words))
        _save(dataset, row, table)


def remove_nodes(dataset: Dataset, node_ids) -> None:
    node_ids = {str(n) for n in node_ids if n}
    if not node_ids:
        return
    if not DatasetKeywordTable.objects.filter(dataset_id=dataset.id).exists():
        return
    with transaction.atomic():
        row = _locked(dataset)
        table = _table(row)
        for word in list(table):
            table[word] -= node_ids
        _save(dataset, row, table)


def drop(dataset: Dataset) -> None:
    DatasetKeywordTable.objects.filter(dataset_id=dataset.id).delete()


def search(dataset: Dataset, query: str, top_k: int) -> list[str]:
    """Index node ids sharing the most keywords with the query, best first."""
    _, table = _load(dataset)
    counts: dict[str, int] = defaultdict(int)
    for word in extract(query, dataset.keyword_number or 10):
        for node_id in table.get(word, ()):
            counts[node_id] += 1
    return sorted(counts, key=lambda n: counts[n], reverse=True)[:top_k]
