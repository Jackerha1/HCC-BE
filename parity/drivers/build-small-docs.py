"""Small documents for the Phase 4 knowledge flows, cut from the real GPLX texts in HCC/HCC/kb-docs.

One document per file type the knowledge base accepts (txt, md, html, csv, xlsx, docx, pdf), each a
few KB, so a flow indexes in seconds (the OpenAI-API-compatible plugin embeds one text per request).
The text is the legal text itself; the markup around it (headings, tables, lists, a link and an
e-mail address for the URL/e-mail cleaning rule, doubled spaces) exercises the extractors and the
pre-processing rules. Output: fixtures/docs/ (git-ignored with the other fixtures). Deterministic:
running it again writes the same bytes (fixed document dates, no timestamps).

    uv run python drivers/build-small-docs.py
"""

import csv
import io
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT.parents[1] / "HCC" / "kb-docs"
OUT = ROOT / "fixtures" / "docs"
FONT = Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf")
HEADER = re.compile(r"^\[.*hiệu lực.*\]$")


def articles(name: str) -> dict[str, list[str]]:
    """Article title -> its lines, without the KB header lines and §§§ separators (continuations merged)."""
    out: dict[str, list[str]] = {}
    current = None
    for line in (KB / name).read_text().splitlines():
        if line == "§§§" or HEADER.match(line) or line.startswith("Chương "):
            continue
        if line.startswith("Điều "):
            current = line.replace(" (tiếp theo)", "")
            out.setdefault(current, [])
            continue
        if current:
            out[current].append(line)
    return out


def pick(arts: dict, number: int) -> tuple[str, list[str]]:
    for title, lines in arts.items():
        if title.startswith(f"Điều {number}."):
            return title, lines
    raise KeyError(number)


TT12 = articles("12_2025_TT-BCA.txt")
LUAT36 = articles("36_2024_QH15.txt")


def txt_doc() -> bytes:
    parts = []
    for n in (1, 2, 3, 19, 20):
        title, lines = pick(TT12, n)
        parts.append("\n".join([title, *lines]))
    # Blank lines between articles and a run of empty lines: the automatic rules collapse them.
    return ("\n\n".join(parts) + "\n\n\n\n").encode()


def txt_kb_format() -> bytes:
    """The KB build format (header line per article, `\\n§§§\\n` between articles) for custom separators."""
    head = "[Thông tư 12/2025/TT-BCA ngày 28/02/2025 của Bộ Công an — Quy định về sát hạch, cấp giấy phép lái xe — hiệu lực từ 01/03/2025]"
    blocks = []
    for n in (15, 16, 21):
        title, lines = pick(TT12, n)
        blocks.append("\n".join([head, title, *lines]))
    return "\n§§§\n".join(blocks).encode()


def md_doc() -> bytes:
    title, lines = pick(LUAT36, 57)
    out = ["# Luật Trật tự, an toàn giao thông đường bộ 2024", "", f"## {title}", ""]
    for line in lines:
        out.append(f"- {line}" if re.match(r"^[a-zđ]\) ", line) else line)
        out.append("")
    out += ["## Bảng hạng giấy phép lái xe", "", "| Hạng | Loại xe |", "|---|---|"]
    for line in lines:
        m = re.match(r"^[a-zđ]\) Hạng (\S+) cấp cho (.*?);?$", line)
        if m:
            out.append(f"| {m.group(1)} | {m.group(2)[:90]} |")
    out += ["", "Tra cứu  thêm tại https://csgt.bocongan.gov.vn/tra-cuu hoặc gửi thư tới  hotro.gplx@example.vn  để được hỗ trợ.", ""]
    return "\n".join(out).encode()


def html_doc() -> bytes:
    title, lines = pick(TT12, 21)
    body = ["<h1>Thông tư 12/2025/TT-BCA</h1>", f"<h2>{title}</h2>"]
    items = []
    for line in lines:
        if re.match(r"^[a-zđ]\) ", line):
            items.append(f"<li>{line}</li>")
            continue
        if items:
            body.append("<ul>" + "".join(items) + "</ul>")
            items = []
        body.append(f"<p>{line}</p>")
    if items:
        body.append("<ul>" + "".join(items) + "</ul>")
    body.append(
        "<table><tr><th>Bước</th><th>Nơi thực hiện</th></tr>"
        "<tr><td>Nộp hồ sơ</td><td>Công an cấp xã hoặc Phòng Cảnh sát giao thông</td></tr>"
        "<tr><td>Trả kết quả</td><td>Trực tiếp hoặc qua dịch vụ bưu chính</td></tr></table>"
    )
    page = (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Đổi giấy phép lái xe</title>'
        "<style>body{font-family:sans-serif}</style><script>console.log('không phải nội dung')</script></head><body>"
        + "\n".join(body)
        + "</body></html>\n"
    )
    return page.encode()


def license_rows() -> list[list[str]]:
    _, lines = pick(LUAT36, 57)
    rows = []
    for line in lines:
        m = re.match(r"^[a-zđ]\) Hạng (\S+) cấp cho (.*?);?$", line)
        if m:
            rows.append([m.group(1), m.group(2)])
    return rows


def csv_doc() -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["Hạng", "Loại xe được điều khiển"])
    writer.writerows(license_rows())
    return buf.getvalue().encode()


def xlsx_doc() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Hạng GPLX"
    ws.append(["Hạng", "Loại xe được điều khiển"])
    for row in license_rows():
        ws.append(row)
    ws2 = wb.create_sheet("Tuổi")
    title, lines = pick(LUAT36, 59)
    ws2.append(["Điều", "Nội dung"])
    for line in lines[:8]:
        ws2.append([title.split(".")[0], line])
    buf = io.BytesIO()
    wb.save(buf)
    return _fixed_zip(buf.getvalue())


def docx_doc() -> bytes:
    from docx import Document

    doc = Document()
    doc.core_properties.author = "parity"
    doc.add_heading("Thủ tục đổi giấy phép lái xe", level=1)
    title, lines = pick(TT12, 21)
    doc.add_heading(title, level=2)
    for line in lines:
        if re.match(r"^[a-zđ]\) ", line):
            doc.add_paragraph(line, style="List Bullet")
        else:
            doc.add_paragraph(line)
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Hạng", "Loại xe được điều khiển"
    for code, text in license_rows()[:5]:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = code, text
    doc.add_paragraph("Hết trích dẫn.")
    buf = io.BytesIO()
    doc.save(buf)
    return _fixed_zip(buf.getvalue())


def pdf_doc() -> bytes:
    from datetime import UTC, datetime

    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 1, 1, tzinfo=UTC))
    pdf.add_font("ArialUnicode", fname=str(FONT))
    pdf.set_font("ArialUnicode", size=11)
    for numbers in ((4,), (5, 6)):
        pdf.add_page()
        for n in numbers:
            title, lines = pick(TT12, n)
            pdf.multi_cell(0, 6, title, new_x="LMARGIN", new_y="NEXT")
            for line in lines[:12]:
                pdf.multi_cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _fixed_zip(data: bytes) -> bytes:
    """Rewrite an OOXML zip with a fixed timestamp on every entry (and fixed core dates), so the
    file and its hash are the same on every run."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            content = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                content = re.sub(rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", b"2026-01-01T00:00:00Z", content)
            fixed = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(fixed, content)
    return out.getvalue()


DOCS = {
    "tt12-dieu-1-3-19-20.txt": txt_doc,
    "tt12-kb-format.txt": txt_kb_format,
    "luat36-dieu-57.md": md_doc,
    "tt12-doi-gplx.html": html_doc,
    "hang-gplx.csv": csv_doc,
    "hang-gplx.xlsx": xlsx_doc,
    "tt12-thu-tuc.docx": docx_doc,
    "tt12-trich.pdf": pdf_doc,
}


def build() -> dict[str, Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, make in DOCS.items():
        path = OUT / name
        path.write_bytes(make())
        paths[name] = path
    return paths


if __name__ == "__main__":
    for name, path in build().items():
        print(f"{path.stat().st_size:>7}  {name}")
