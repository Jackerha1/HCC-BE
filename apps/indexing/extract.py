"""Text extraction from uploaded files [Hợp đồng: the text a knowledge document is chunked from].

Each extractor returns a list of parts (text, metadata); chunking runs on each part on its own,
so a CSV row, a spreadsheet row, a PDF page or a Markdown section never shares a chunk with the
next one. Behaviour measured on Dify 1.20.0 (parity flow k):
  txt   the whole file
  md    one part per header section: "\n\n<header text without #>\n<section text>"
  html  the visible text (BeautifulSoup get_text, html.parser)
  csv   one part per row: "<column>: <value>" joined by ";", metadata row
  xlsx  one part per row of every sheet: "\"<column>\":\"<value>\"" joined by ";" (empty cells left out)
  docx  paragraphs and tables in document order, one per line; tables as Markdown tables
  pdf   one part per page (pdfium text, lines end with \\r\\n), metadata page
"""

import csv
import io
import re
from dataclasses import dataclass, field

from charset_normalizer import from_bytes


@dataclass
class Part:
    text: str
    metadata: dict = field(default_factory=dict)


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        best = from_bytes(data).best()
        return str(best) if best else data.decode("utf-8", "replace")


def text_file(data: bytes) -> list[Part]:
    return [Part(decode(data))]


HEADER = re.compile(r"^#+\s")


def markdown(data: bytes) -> list[Part]:
    sections: list[tuple[str | None, list[str]]] = []
    header: str | None = None
    lines: list[str] = []
    for line in decode(data).splitlines():
        if HEADER.match(line):
            if header is not None or lines:
                sections.append((header, lines))
            header, lines = line.lstrip("#").strip(), []
        else:
            lines.append(line)
    if header is not None or lines:
        sections.append((header, lines))
    parts = []
    for head, body in sections:
        content = "\n".join(body).strip()
        parts.append(Part(content if head is None else f"\n\n{head}\n{content}"))
    return parts


def html(data: bytes) -> list[Part]:
    from bs4 import BeautifulSoup

    return [Part(BeautifulSoup(decode(data), "html.parser").get_text().strip())]


def csv_file(data: bytes) -> list[Part]:
    import pandas as pd

    frame = pd.read_csv(io.StringIO(decode(data)), on_bad_lines="skip")
    parts = []
    for index, row in frame.iterrows():
        content = ";".join(f"{str(col).strip()}: {str(row[col]).strip()}" for col in frame.columns)
        parts.append(Part(content, {"source": "", "row": index}))
    return parts


def xlsx(data: bytes) -> list[Part]:
    import pandas as pd

    parts = []
    sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, engine="openpyxl")
    for frame in sheets.values():
        frame = frame.dropna(how="all")
        for _, row in frame.iterrows():
            cells = [f'"{key}":"{value}"' for key, value in row.items() if pd.notna(value)]
            parts.append(Part(";".join(cells)))
    return parts


def _markdown_table(table) -> str:
    rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in rows[0]) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def docx(data: bytes) -> list[Part]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(data))
    out: list[str] = []
    for element in document.element.body.iterchildren():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "p":
            out.append(Paragraph(element, document).text)
        elif tag == "tbl":
            out.append(_markdown_table(Table(element, document)))
    return [Part("\n".join(out))]


def pdf(data: bytes) -> list[Part]:
    import pypdfium2

    document = pypdfium2.PdfDocument(data)
    parts = []
    try:
        for number, page in enumerate(document):
            textpage = page.get_textpage()
            parts.append(Part(textpage.get_text_range(), {"page": number}))
            textpage.close()
            page.close()
    finally:
        document.close()
    return parts


EXTRACTORS = {
    "txt": text_file,
    "text": text_file,
    "md": markdown,
    "markdown": markdown,
    "mdx": markdown,
    "htm": html,
    "html": html,
    "csv": csv_file,
    "xlsx": xlsx,
    "xls": xlsx,
    "docx": docx,
    "pdf": pdf,
}


def extract(data: bytes, extension: str) -> list[Part]:
    handler = EXTRACTORS.get(extension.lower().lstrip("."))
    if handler is None:
        return text_file(data)
    return handler(data)


__all__ = ["Part", "extract", "EXTRACTORS", "csv"]
