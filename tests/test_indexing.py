"""Chunking, cleaning, extraction and keyword rules of the knowledge base. Each expectation is a
behaviour measured on Dify 1.20.0 with the parity flows k, l and m (see apps/indexing/*.py)."""

import hashlib
import io

from apps.indexing import chunking, clean, extract, keywords, split, tokens
from apps.indexing.model_calls import text_hash
from apps.retrieval import metadata_filter

NBSP = "\xa0"


def test_text_hash_appends_none():
    assert text_hash("Điều 3.") == hashlib.sha256("Điều 3.None".encode()).hexdigest()


def test_automatic_cuts_on_sentence_then_words_with_overlap():
    # A block over 500 characters is cut on ". " first; the long remainder is packed word by word
    # (500 characters, 50 of overlap). Numbered items joined by a no-break space are one word.
    items = [f"{n}.{NBSP}Mục số {n} quy định một nội dung khá dài về giấy phép lái xe để kiểm tra" for n in range(1, 9)]
    block = "Điều 3. Giải thích từ ngữ\n" + "\n".join(items)
    chunks = split.automatic(block)
    assert chunks[0] == "Điều 3."
    assert all(len(c) <= 500 for c in chunks)
    assert chunks[1].startswith("Giải thích từ ngữ\n1.")
    tail = chunks[1].split()[-1]
    assert tail in chunks[2][:60]  # the next chunk starts inside the previous one (overlap)


def test_automatic_keeps_paragraphs_apart_when_they_do_not_fit_together():
    first, second = "A" * 300, "B" * 250
    assert split.automatic(f"{first}\n\n{second}") == [first, second]
    assert split.automatic("ngắn một\n\nngắn hai") == ["ngắn một\n\nngắn hai"]


def test_custom_separator_is_removed_and_parts_are_not_packed():
    text = "phần một\n§§§\nphần hai\n§§§\nphần ba"
    assert split.fixed(text, "\n§§§\n", 1000, 50) == ["phần một", "phần hai", "phần ba"]


def test_custom_overlap_applies_when_indexing_not_in_preview():
    words = " ".join(f"từ{n}" for n in range(60))
    rules = {"pre_processing_rules": [], "segmentation": {"separator": "\n\n", "max_tokens": 50, "chunk_overlap": 20}}
    preview = [c.content for c in chunking.chunk_parts([extract.Part(words)], "custom", rules, "text_model", estimate=True)]
    assert all(len(c) <= 50 for c in preview)
    assert " ".join(preview) == words  # no word repeated in the preview
    indexed = [c.content for c in chunking.chunk_parts([extract.Part(words)], "custom", rules, "text_model")]
    assert len(indexed) > len(preview) and indexed[1].split()[0] in indexed[0]


def test_remove_extra_spaces_and_urls():
    text = "Tra cứu  thêm\n\n\n\ntại https://csgt.bocongan.gov.vn/tra-cuu hoặc thư  a.b@example.vn ![ảnh](https://x/y.png)"
    rules = [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": True}]
    cleaned = clean.clean(text, rules)
    assert "Tra cứu thêm\n\ntại" in cleaned  # rules run in their order: spaces first, then links and addresses
    assert "https://csgt" not in cleaned and "@example.vn" not in cleaned
    assert "![ảnh](https://x/y.png)" in cleaned


def test_leading_punctuation_is_dropped_but_hash_keeps_the_original():
    chunks = chunking.chunk_parts([extract.Part('"Hạng":"A1";"Loại xe":"mô tô"')], "automatic", None, "text_model")
    assert chunks[0].content == 'Hạng":"A1";"Loại xe":"mô tô"'
    assert chunks[0].hash == text_hash('"Hạng":"A1";"Loại xe":"mô tô"')


def test_markdown_sections_are_separate_parts():
    data = "# Luật\n\n## Điều 57. Giấy phép\n\n1. Nội dung\n\n- a) Hạng A1\n".encode()
    parts = extract.extract(data, "md")
    assert [p.text for p in parts] == ["\n\nLuật\n", "\n\nĐiều 57. Giấy phép\n1. Nội dung\n\n- a) Hạng A1"]
    automatic = chunking.chunk_parts(parts, "automatic", None, "text_model")
    assert [c.content for c in automatic] == ["Luật", "Điều 57. Giấy phép\n1. Nội dung\n\n- a) Hạng A1"]


def test_full_doc_parent_is_the_raw_document():
    parts = [extract.Part("\n\nA\n"), extract.Part("\n\nB  C\nD")]
    rules = {
        "parent_mode": "full-doc",
        "pre_processing_rules": [{"id": "remove_extra_spaces", "enabled": True}],
        "segmentation": {"separator": "\n\n", "max_tokens": 500},
        "subchunk_segmentation": {"separator": "\n", "max_tokens": 200},
    }
    [parent] = chunking.chunk_parts(parts, "hierarchical", rules, "hierarchical_model")
    assert parent.content == "\n\n\nA\n\n\n\nB  C\nD"
    assert [c.content for c in parent.children] == ["A", "B  C", "D"]
    [preview] = chunking.chunk_parts(parts, "hierarchical", rules, "hierarchical_model", estimate=True)
    assert preview.content == "\n\nA\n\n\n\nB  C\nD"  # the parts joined by newlines; trailing newlines stay (flow p)


def test_paragraph_parents_split_children_per_line_without_merging():
    rules = {
        "parent_mode": "paragraph",
        "pre_processing_rules": [],
        "segmentation": {"separator": "\n§§§\n", "max_tokens": 4000},
        "subchunk_segmentation": {"separator": "\n", "max_tokens": 512},
    }
    parents = chunking.chunk_parts(
        [extract.Part("Điều 1\nkhoản 1\nkhoản 2\n§§§\nĐiều 2\nkhoản 1")], "hierarchical", rules, "hierarchical_model"
    )
    assert [p.content for p in parents] == ["Điều 1\nkhoản 1\nkhoản 2", "Điều 2\nkhoản 1"]
    assert [c.content for c in parents[0].children] == ["Điều 1", "khoản 1", "khoản 2"]


def test_estimate_cleans_only_custom_rules():
    part = [extract.Part("a  b")]
    assert chunking.chunk_parts(part, "automatic", None, "text_model", estimate=True)[0].content == "a  b"
    assert chunking.chunk_parts(part, "automatic", None, "text_model")[0].content == "a b"
    custom = {
        "pre_processing_rules": [{"id": "remove_extra_spaces", "enabled": True}],
        "segmentation": {"separator": "\n", "max_tokens": 100},
    }
    assert chunking.chunk_parts(part, "custom", custom, "text_model", estimate=True)[0].content == "a b"


def test_csv_and_spreadsheet_rows():
    rows = extract.extract("Hạng,Loại xe\nA1,mô tô\nB,ô tô\n".encode(), "csv")
    assert [p.text for p in rows] == ["Hạng: A1;Loại xe: mô tô", "Hạng: B;Loại xe: ô tô"]
    assert rows[1].metadata == {"source": "", "row": 1}

    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Hạng", "Loại xe"])
    book.active.append(["A1", "mô tô"])
    buf = io.BytesIO()
    book.save(buf)
    assert [p.text for p in extract.extract(buf.getvalue(), "xlsx")] == ['"Hạng":"A1";"Loại xe":"mô tô"']


def test_html_visible_text():
    page = b"<html><head><title>T</title><style>x{}</style><script>alert(1)</script></head><body><h1>A</h1><p>B</p></body></html>"
    assert extract.extract(page, "html")[0].text == "TAB"


def test_tokens_are_gpt2():
    assert tokens.count("Điều 3.") == 9
    assert tokens.count("Đoạn thêm tay để kiểm tra.") == 24


def test_keywords_skip_english_stop_words():
    words = keywords.extract("do do do giấy phép lái xe do Bộ Quốc phòng cấp")
    assert "do" not in words
    assert "xe" in words


def test_metadata_filter_operators():
    values = {"van_ban": "12/2025/TT-BCA", "nam": 2025, "upload_date": 1767225600.0}
    assert metadata_filter.matches(values, {"name": "van_ban", "comparison_operator": "contains", "value": "TT-BCA"})
    assert metadata_filter.matches(values, {"name": "van_ban", "comparison_operator": "start with", "value": "12/"})
    assert not metadata_filter.matches(values, {"name": "nam", "comparison_operator": "<", "value": 2025})
    assert metadata_filter.matches(values, {"name": "nam", "comparison_operator": "≥", "value": 2025})
    assert metadata_filter.matches(values, {"name": "upload_date", "comparison_operator": "before", "value": 1800000000})
    assert metadata_filter.matches(values, {"name": "khac", "comparison_operator": "empty", "value": None})


def test_parents_and_children_keep_their_text_as_cut():
    # Measured on the full GPLX knowledge base (406 parents, 6,879 children): the last parent keeps the
    # document's final newline, children keep leading punctuation and trailing spaces.
    rules = {
        "parent_mode": "paragraph",
        "pre_processing_rules": [],
        "segmentation": {"separator": "\n§§§\n", "max_tokens": 4000},
        "subchunk_segmentation": {"separator": "\n", "max_tokens": 512},
    }
    text = "Điều 1\n(Ban hành kèm theo)\nĐộc lập - Tự do - Hạnh phúc \n§§§\nĐiều 2\n"
    parents = chunking.chunk_parts([extract.Part(text)], "hierarchical", rules, "hierarchical_model")
    assert [p.content for p in parents] == ["Điều 1\n(Ban hành kèm theo)\nĐộc lập - Tự do - Hạnh phúc ", "Điều 2\n"]
    assert [c.content for c in parents[0].children] == ["Điều 1", "(Ban hành kèm theo)", "Độc lập - Tự do - Hạnh phúc "]
    preview = chunking.chunk_parts([extract.Part(text)], "hierarchical", rules, "hierarchical_model", estimate=True)
    assert preview[1].content == "Điều 2"


def test_graphql_document_filter_uses_value_text_list():
    from apps.vdb import weaviate

    assert weaviate._where(None) == ""
    assert weaviate._where(["a", "b"]) == 'where: {path: ["document_id"], operator: ContainsAny, valueText: ["a", "b"]}'
