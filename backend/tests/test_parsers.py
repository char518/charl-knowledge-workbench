"""入库解析器最小 fixture 回归（R-09）。"""
from pathlib import Path

import pytest

from app import ingest


def _md(tmp_path):
    p = tmp_path / "t.md"
    p.write_text("# 标题\n\n正文段落。\n\n| 城市 | 标准 |\n| --- | --- |\n| 一线 | 550 |\n", encoding="utf-8")
    return p


def test_parse_markdown_table_protected(tmp_path):
    parsed = ingest.parse_file(_md(tmp_path), "md")
    assert parsed["kind"] == "markdown"
    blocks = ingest.parse_markdown_blocks(parsed["text"])
    assert any(b["type"] == "table" for b in blocks)
    sections = ingest.build_sections(blocks)
    chunks = ingest.split_chunks(sections, "structure")
    assert any(c["protected"] and c["type"] == "table" for c in chunks)


def test_parse_html_strips_script(tmp_path):
    p = tmp_path / "t.html"
    p.write_text("<html><script>bad()</script><table><tr><th>a</th></tr><tr><td>1</td></tr></table><p>可见文本</p></html>", encoding="utf-8")
    parsed = ingest.parse_file(p, "html")
    assert "bad()" not in parsed["text"] and "可见文本" in parsed["text"]
    assert parsed["tables"] >= 1


def test_parse_csv(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("城市,标准\n一线,550\n", encoding="utf-8")
    parsed = ingest.parse_file(p, "csv")
    assert "550" in parsed["text"]


def test_parse_docx(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_heading("制度", level=1)
    doc.add_paragraph("_docx_marker_ 正文。")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "城市"
    t.cell(0, 1).text = "标准"
    t.cell(1, 0).text = "一线"
    t.cell(1, 1).text = "550"
    p = tmp_path / "t.docx"
    doc.save(str(p))
    parsed = ingest.parse_file(p, "docx")
    assert "_docx_marker_" in parsed["text"] and "550" in parsed["text"]


def test_parse_xlsx(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["城市", "标准"])
    ws.append(["一线", 550])
    p = tmp_path / "t.xlsx"
    wb.save(str(p))
    parsed = ingest.parse_file(p, "xlsx")
    assert "550" in parsed["text"] and parsed["tables"] >= 1


def test_parse_pptx(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "_pptx_marker_"
    p = tmp_path / "t.pptx"
    prs.save(str(p))
    parsed = ingest.parse_file(p, "pptx")
    assert "_pptx_marker_" in parsed["text"]


def test_parse_pdf_native(tmp_path):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "_pdf_marker_ native text layer " * 6)
    p = tmp_path / "t.pdf"
    doc.save(str(p))
    doc.close()
    parsed = ingest.parse_file(p, "pdf")
    assert "_pdf_marker_" in parsed["text"]
    assert parsed["mode"] == "native" and parsed["pages"] == 1


def test_reject_bad_extension(tmp_path):
    p = tmp_path / "t.exe"
    p.write_bytes(b"MZ")
    with pytest.raises(ValueError):
        ingest.ingest_buffer("t.exe", b"MZ", kb="default")
