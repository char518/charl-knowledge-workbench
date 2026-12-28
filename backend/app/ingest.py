import base64
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from . import config, db, storage
from .embeddings import get_embedding_provider
from .errors import public_error_message
from .text import (
    blob_to_vector,
    cosine,
    count_tokens,
    embed_hash,
    escape_html,
    extract_table,
    keywords_of,
    normalize_text,
    tokenize_fts,
    vector_to_blob,
)

logger = logging.getLogger(__name__)
INGEST_LOCK = threading.RLock()  # 仅保护工具编译等全局动作
_DOC_LOCKS: dict[str, threading.Lock] = {}
_DOC_LOCKS_GUARD = threading.Lock()


def _doc_lock(doc_id: str) -> threading.Lock:
    with _DOC_LOCKS_GUARD:
        lk = _DOC_LOCKS.get(doc_id)
        if lk is None:
            lk = threading.Lock()
            _DOC_LOCKS[doc_id] = lk
        return lk

ALLOWED_STRATEGIES = {"auto", "structure", "semantic", "sliding", "table", "qa", "parent_child"}
ALLOWED_EXTS = {"md", "markdown", "txt", "pdf", "docx", "doc", "csv", "tsv", "html", "htm",
                "png", "jpg", "jpeg", "webp", "tiff", "bmp", "xlsx", "xls", "pptx"}
STRATEGY_LABEL = {
    "auto": "自动判断",
    "structure": "按章节结构",
    "semantic": "语义聚合",
    "sliding": "固定窗口",
    "table": "表格优先",
    "qa": "QA 问答对",
    "parent_child": "父子分段",
}

_vector_store = None


def set_vector_store(store):
    global _vector_store
    _vector_store = store


def get_vector_store():
    return _vector_store


def ext_of(name: str) -> str:
    return str(name).rsplit(".", 1)[-1].lower() if "." in str(name) else ""


def file_kind(ext: str) -> str:
    ext = ext.lower()
    if ext in ("md", "markdown"):
        return "markdown"
    if ext == "pdf":
        return "pdf"
    if ext in ("docx", "doc"):
        return "docx"
    if ext in ("png", "jpg", "jpeg", "webp", "tiff", "bmp"):
        return "image"
    if ext in ("csv", "tsv"):
        return "csv"
    if ext in ("xlsx", "xls"):
        return "xlsx"
    if ext == "pptx":
        return "pptx"
    if ext in ("html", "htm"):
        return "html"
    return "text"


def make_sample_artifacts():
    ensure_tools()
    out_dir = config.SAMPLES_DIR / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    scan = out_dir / "visitor-meeting-notice-scan.png"
    price = out_dir / "price-policy-2026.pdf"
    if not config.ARTIFACT_BIN.exists():
        return {"scan": scan, "price": price}
    try:
        if not scan.exists():
            subprocess.run([str(config.ARTIFACT_BIN), "image", str(scan)], check=True, timeout=30, capture_output=True)
        if not price.exists():
            subprocess.run([str(config.ARTIFACT_BIN), "pdf", str(price)], check=True, timeout=30, capture_output=True)
    except Exception as exc:
        logger.warning("sample artifact generation failed: %s", exc)
    return {"scan": scan, "price": price}


# ------------------------- OCR -------------------------

def ensure_tools():
    with INGEST_LOCK:
        _ensure_tools_locked()


def _ensure_tools_locked():
    if config.OCR_BIN.exists():
        return
    if not config.OCR_AUTO_BUILD:
        return
    src = config.TOOLS_DIR / "ocr.m"
    if not src.exists():
        return
    try:
        subprocess.run(
            ["clang", "-fobjc-arc", "-O2", "-framework", "Foundation", "-framework", "Vision",
             "-framework", "AppKit", "-framework", "CoreGraphics", "-o", str(config.OCR_BIN), str(src)],
            check=True, timeout=60, capture_output=True,
        )
    except Exception as exc:
        logger.warning("Vision OCR build failed: %s", exc)


def _run_rapidocr(image_path: str) -> str:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        try:
            from rapidocr import RapidOCR  # type: ignore
        except Exception:
            raise RuntimeError("RapidOCR 未安装")
    engine = getattr(_run_rapidocr, "_engine", None)
    if engine is None:
        engine = RapidOCR()
        _run_rapidocr._engine = engine
    result, _ = engine(str(image_path))
    lines = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            lines.append(str(item[1]))
    return "\n".join(lines)


def run_vision_ocr(image_path: str) -> str:
    ensure_tools()
    if not config.OCR_BIN.exists():
        raise RuntimeError("Vision OCR binary unavailable")
    try:
        out = subprocess.run(
            [str(config.OCR_BIN), str(image_path)], check=True, capture_output=True, text=True, timeout=120
        ).stdout
    except Exception as exc:
        raise RuntimeError(f"OCR 引擎调用失败（macOS Vision 需要在普通用户终端运行）: {exc}")
    observations = json.loads(out or "[]")
    if not observations:
        raise ValueError("未从图片中识别到文字")
    return reconstruct_ocr(observations)


def reconstruct_ocr(observations) -> str:
    items = []
    for o in observations:
        text = str(o.get("text") or "").strip()
        if not text:
            continue
        items.append(
            {
                "text": text,
                "x": float(o.get("x", 0)),
                "y": float(o.get("y", 0)),
                "w": float(o.get("w", 0)),
                "h": float(o.get("h", 0)),
            }
        )
    if not items:
        return ""
    items.sort(key=lambda it: (-it["y"], it["x"]))
    rows = []
    for it in items:
        tol = max(0.012, it["h"] * 0.55)
        target = None
        for r in rows:
            if abs(r["y"] - it["y"]) < tol:
                target = r
                break
        if target:
            n = len(target["items"])
            target["y"] = (target["y"] * n + it["y"]) / (n + 1)
            target["items"].append(it)
        else:
            rows.append({"y": it["y"], "h": it["h"], "items": [it]})
    rows.sort(key=lambda r: -r["y"])
    for r in rows:
        r["items"].sort(key=lambda it: it["x"])

    tableish = []
    for r in rows:
        if len(r["items"]) < 2:
            tableish.append(False)
            continue
        gaps = 0
        for i in range(1, len(r["items"])):
            gap = r["items"][i]["x"] - (r["items"][i - 1]["x"] + r["items"][i - 1]["w"])
            if gap > 0.035:
                gaps += 1
        tableish.append(gaps >= 1 and len(r["items"]) >= 3)

    out = []
    i = 0
    last_y = None
    while i < len(rows):
        if tableish[i]:
            j = i
            while j + 1 < len(rows) and (tableish[j + 1] or len(rows[j + 1]["items"]) >= 2):
                j += 1
            if j - i >= 1:
                trs = []
                for r in rows[i:j + 1]:
                    tds = "".join(f"<td>{escape_html(c['text'].replace('|', ''))}</td>" for c in r["items"])
                    trs.append(f"<tr>{tds}</tr>")
                out.append("<table>" + "".join(trs) + "</table>")
                i = j + 1
                last_y = None
                continue
        row = rows[i]
        text = " ".join(x["text"] for x in row["items"])
        if last_y is not None and abs(last_y - row["y"]) > max(0.05, row["h"] * 2.1):
            out.append("")
        out.append(text)
        last_y = row["y"]
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def ocr_image_file(image_path: str) -> str:
    engine = config.OCR_ENGINE

    def try_vision():
        if os.name == "nt" and not config.OCR_BIN.exists():
            raise RuntimeError("Vision unavailable")
        return run_vision_ocr(image_path)

    def try_rapid():
        return _run_rapidocr(image_path)

    def try_tesseract():
        tess = shutil.which("tesseract")
        if not tess:
            raise RuntimeError("tesseract unavailable")
        for langs in ("chi_sim+eng", "eng"):
            try:
                out = subprocess.run(
                    [tess, str(image_path), "stdout", "-l", langs, "--psm", "6"],
                    check=True, capture_output=True, text=True, timeout=120, stderr=subprocess.DEVNULL,
                ).stdout
                if out.strip():
                    return out
            except Exception:
                continue
        raise RuntimeError("tesseract OCR failed")

    if engine == "vision":
        return try_vision()
    if engine == "rapidocr":
        return try_rapid()
    if engine == "tesseract":
        return try_tesseract()

    errors = []
    if sys_platform() == "darwin" or config.OCR_BIN.exists():
        try:
            return try_vision()
        except Exception as exc:
            errors.append(exc)
    try:
        return try_rapid()
    except Exception as exc:
        errors.append(exc)
    try:
        return try_tesseract()
    except Exception as exc:
        errors.append(exc)
    raise RuntimeError("OCR 引擎均不可用: " + "; ".join(str(e) for e in errors[-3:]))


def sys_platform() -> str:
    import sys
    return sys.platform


# ------------------------- parsers -------------------------

def _nonws_len(s: str) -> int:
    return len(re.sub(r"\s", "", s or ""))


def parse_pdf(path: Path):
    try:
        import pymupdf as fitz
    except Exception:
        import fitz  # type: ignore
    doc = fitz.open(str(path))
    pages = len(doc)
    page_texts = []
    page_modes = []
    native_chars = 0
    ocr_chars = 0

    for page in doc:
        native_text = normalize_text(page.get_text("text") or "")
        native_len = _nonws_len(native_text)
        native_chars += native_len
        used_ocr = False
        page_text = native_text
        # Per-page route: only rasterize low-density pages.
        if native_len < 60:
            try:
                pix = page.get_pixmap(dpi=170)
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False, dir=str(config.DATA_DIR)) as tmp:
                    tmp_path = tmp.name
                try:
                    pix.save(tmp_path)
                    ocr_text = normalize_text(ocr_image_file(tmp_path))
                    if _nonws_len(ocr_text) > native_len:
                        page_text = ocr_text
                        used_ocr = True
                        ocr_chars += _nonws_len(ocr_text)
                finally:
                    try:
                        os.unlink(tmp_path)
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("PDF page OCR failed: %s", exc)
        # Native table extraction when page text lacks pipe tables.
        if not used_ocr and "|" not in page_text:
            try:
                found = page.find_tables()
                for table in getattr(found, "tables", []) or []:
                    data = table.extract()
                    if data and len(data) >= 2:
                        width = max(len(r) for r in data)
                        rows = [[str(c if c is not None else "").replace("|", "/").replace("\n", " ").strip() for c in (r + [""] * (width - len(r)))] for r in data]
                        md = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
                        md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                        page_text += "\n\n" + "\n".join(md)
            except Exception:
                pass
        page_text = page_text.replace("｡", "。").replace("､", "、")
        page_texts.append(normalize_text(page_text))
        page_modes.append("ocr" if used_ocr else "native")

    text = "\n\n".join(page_texts)
    spans = []
    cursor = 0
    for i, pt in enumerate(page_texts):
        spans.append((cursor, cursor + len(pt), i + 1))
        cursor += len(pt) + 2
    mode = "ocr" if any(m == "ocr" for m in page_modes) else "native"
    return {
        "text": text, "pages": pages, "mode": mode, "kind": "pdf",
        "tables": 0, "images": 0, "page_spans": spans,
        "nativeChars": native_chars, "ocrChars": ocr_chars,
    }

def _docx_xml_to_text(xml: str) -> str:
    body_match = re.search(r"<w:body[\s>][\s\S]*?</w:body>", xml or "")
    body = body_match.group(0) if body_match else (xml or "")
    parts = []
    last = 0

    def decode(s):
        return (s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
                .replace("&apos;", "'").replace("&amp;", "&"))

    def push_paragraphs(segment):
        lines = []
        for pm in re.finditer(r"<w:p\b[^>]*>([\s\S]*?)</w:p>", segment):
            raw = pm.group(1)
            txt = "".join(decode(x.group(1)) for x in re.finditer(r"<w:t\b[^>]*>([\s\S]*?)</w:t>", raw))
            if not txt.strip():
                continue
            style_m = re.search(r'<w:pStyle[^>]*w:val="([^"]+)"', raw)
            style = style_m.group(1) if style_m else ""
            hm = re.match(r"Heading\s*(\d)", style, re.I)
            if hm:
                level = min(3, max(1, int(hm.group(1))))
                lines.append("#" * level + " " + txt.strip())
            else:
                lines.append(txt.strip())
        if lines:
            parts.append("\n".join(lines))

    for tm in re.finditer(r"<w:tbl\b[\s\S]*?</w:tbl>", body):
        push_paragraphs(body[last:tm.start()])
        table_xml = tm.group(0)
        rows = []
        for rm in re.finditer(r"<w:tr\b[^>]*>([\s\S]*?)</w:tr>", table_xml):
            cells = []
            for cm in re.finditer(r"<w:tc\b[^>]*>([\s\S]*?)</w:tc>", rm.group(1)):
                txt = " ".join(decode(x.group(1)) for x in re.finditer(r"<w:t\b[^>]*>([\s\S]*?)</w:t>", cm.group(1)))
                cells.append(re.sub(r"\s+", " ", txt).replace("|", "/").strip())
            if any(cells):
                rows.append(cells)
        if rows:
            width = max(len(r) for r in rows)
            rows[0] += [""] * (width - len(rows[0]))
            md = lambda r: "| " + " | ".join(r + [""] * (width - len(r))) + " |"
            sep = "| " + " | ".join(["---"] * width) + " |"
            parts.append("\n".join([md(rows[0]), sep] + [md(r) for r in rows[1:]]))
        last = tm.end()
    push_paragraphs(body[last:])
    return "\n\n".join(parts)


def parse_docx(path: Path):
    text = ""
    tables = 0
    images = 0
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        doc = Document(str(path))
        tables = len(doc.tables)
        images = len(doc.inline_shapes)
        parts = []
        for child in doc.element.body.iterchildren():
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "p":
                p = Paragraph(child, doc)
                t = (p.text or "").strip()
                if not t:
                    continue
                style = (p.style.name if p.style else "") or ""
                m = re.match(r"Heading\s*(\d)", style, re.I)
                if m:
                    parts.append("#" * min(3, max(1, int(m.group(1)))) + " " + t)
                else:
                    parts.append(t)
            elif tag == "tbl":
                table = Table(child, doc)
                rows = []
                for row in table.rows:
                    cells = [re.sub(r"\s+", " ", c.text or "").replace("|", "/").strip() for c in row.cells]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    width = max(len(r) for r in rows)
                    md = lambda r: "| " + " | ".join(r + [""] * (width - len(r))) + " |"
                    sep = "| " + " | ".join(["---"] * width) + " |"
                    parts.append("\n".join([md(rows[0]), sep] + [md(r) for r in rows[1:]]))
        text = "\n\n".join(parts)
    except Exception as exc:
        logger.warning("python-docx failed: %s", exc)
    if not text.strip():
        try:
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            tables = len(re.findall(r"<w:tbl>", xml))
            images = len(re.findall(r"<w:drawing>", xml))
            text = _docx_xml_to_text(xml)
        except Exception as exc:
            logger.warning("docx XML fallback failed: %s", exc)
    return {"text": normalize_text(text), "tables": tables, "images": images, "pages": 0, "mode": "native", "kind": "docx"}


def parse_delimited(text: str, delim: str):
    rows = []
    row = []
    cell = ""
    in_quotes = False
    src = (text or "").lstrip("\ufeff")
    i = 0
    while i < len(src):
        ch = src[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < len(src) and src[i + 1] == '"':
                    cell += '"'
                    i += 1
                else:
                    in_quotes = False
            else:
                cell += ch
        else:
            if ch == '"':
                in_quotes = True
            elif ch == delim:
                row.append(cell.strip())
                cell = ""
            elif ch in "\r\n":
                if ch == "\r" and i + 1 < len(src) and src[i + 1] == "\n":
                    i += 1
                row.append(cell.strip())
                cell = ""
                if any(c != "" for c in row):
                    rows.append(row)
                row = []
            else:
                cell += ch
        i += 1
    row.append(cell.strip())
    if any(c != "" for c in row):
        rows.append(row)
    return rows


def csv_to_markdown_tables(text: str, delim: str):
    rows = parse_delimited(text, delim)
    if len(rows) < 2:
        return None
    clean = [[re.sub(r"\s+", " ", str(c).replace("|", "/")).strip() for c in r] for r in rows]
    width = max(len(r) for r in clean)
    md = lambda r: "| " + " | ".join(r + [""] * (width - len(r))) + " |"
    sep = "| " + " | ".join(["---"] * width) + " |"
    blocks = []
    for i in range(1, len(clean), 40):
        blocks.append("\n".join([md(clean[0]), sep] + [md(r) for r in clean[i:i + 40]]))
    return {"text": "\n\n".join(blocks), "tables": len(blocks)}


def html_tables_to_markdown(html_text: str) -> str:
    def repl(m):
        table = m.group(0)
        rows = []
        for tr in re.findall(r"<tr\b[^>]*>([\s\S]*?)</tr>", table, re.I):
            cells = []
            for cell in re.findall(r"<t[dh]\b[^>]*>([\s\S]*?)</t[dh]>", tr, re.I):
                val = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell)).replace("|", "/").strip()
                cells.append(html_unescape(val))
            if any(cells):
                rows.append(cells)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        md = lambda r: "| " + " | ".join(r + [""] * (width - len(r))) + " |"
        sep = "| " + " | ".join(["---"] * width) + " |"
        return "\n\n" + "\n".join([md(rows[0]), sep] + [md(r) for r in rows[1:]]) + "\n\n"

    return re.sub(r"<table\b[\s\S]*?</table>", repl, html_text or "", flags=re.I)


def html_unescape(s: str) -> str:
    import html
    return html.unescape(str(s or ""))


def parse_html(path: Path):
    raw = path.read_text(encoding="utf-8", errors="ignore")
    with_tables = html_tables_to_markdown(raw)
    text = re.sub(r"<script[\s\S]*?</script>", " ", with_tables, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"</(p|div|h\d|li)>", "\n", text, flags=re.I)
    text = re.sub(r"</t[dh]>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_unescape(text)
    return {
        "text": normalize_text(text), "pages": 0, "mode": "native", "kind": "html",
        "tables": len(re.findall(r"<table", raw, re.I)),
        "images": len(re.findall(r"<img", raw, re.I)),
    }


def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "ignore")



def _rows_to_md(rows, header=True):
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    clean = [[str(c if c is not None else "").replace("|", "/").replace("\n", " ").strip() for c in (r + [""] * (width - len(r)))] for r in rows]
    md = ["| " + " | ".join(clean[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    md += ["| " + " | ".join(r) + " |" for r in clean[1:]]
    return "\n".join(md)


def _convert_with_soffice(path: Path, target_ext: str) -> str:
    """可选：服务器装有 LibreOffice 时转换 legacy 格式（R-46）。"""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return ""
    try:
        with tempfile.TemporaryDirectory(dir=str(config.DATA_DIR)) as td:
            subprocess.run([exe, "--headless", "--convert-to", target_ext, "--outdir", td, str(path)],
                           check=True, capture_output=True, timeout=120)
            out = Path(td) / (path.stem + "." + target_ext)
            if not out.exists():
                return ""
            if target_ext == "docx":
                return parse_docx(out).get("text") or ""
            return read_text_file(out)
    except Exception as exc:
        logger.warning("soffice conversion failed: %s", exc)
        return ""


def parse_xls(path: Path):
    """legacy .xls（BIFF）用 xlrd 解析（R-46）。"""
    try:
        import xlrd
    except Exception:
        raise ValueError("解析 .xls 需要 xlrd 依赖：pip install xlrd，或转为 .xlsx 后上传")
    book = xlrd.open_workbook(str(path))
    parts = []
    tables = 0
    for sheet in book.sheets():
        rows = [[sheet.cell_value(r, c) for c in range(sheet.ncols)] for r in range(sheet.nrows)]
        rows = [r for r in rows if any(str(c).strip() for c in r)]
        if not rows:
            continue
        parts.append(f"## {sheet.name}\n\n" + _rows_to_md(rows))
        tables += 1
    return {"text": normalize_text("\n\n".join(parts)), "tables": tables, "images": 0,
            "pages": 0, "mode": "native", "kind": "xlsx"}


def parse_xlsx(path: Path):
    from openpyxl import load_workbook
    wb = load_workbook(str(path), data_only=True, read_only=True)
    parts = []
    tables = 0
    for sheet in wb.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            if row is None:
                continue
            if any(c is not None and str(c).strip() != "" for c in row):
                rows.append(list(row))
        if not rows:
            continue
        header = rows[0]
        body = rows[1:]
        parts.append(f"## 工作表：{sheet.title}")
        blocks = []
        for i in range(0, len(body), 40):
            md = _rows_to_md([header] + body[i:i + 40])
            blocks.append(md)
            tables += 1
        parts.extend(blocks)
    wb.close()
    return {"text": normalize_text("\n\n".join(parts)), "tables": tables, "images": 0, "pages": 0, "mode": "native", "kind": "xlsx"}


def parse_pptx(path: Path):
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = []
    tables = 0
    for idx, slide in enumerate(prs.slides, start=1):
        block = [f"## Slide {idx}"]
        title_shape = slide.shapes.title
        if title_shape and title_shape.text.strip():
            block.append("# " + title_shape.text.strip())
        for shape in slide.shapes:
            if title_shape is not None and getattr(shape, "shape_id", None) == getattr(title_shape, "shape_id", None):
                continue
            try:
                if shape.has_text_frame and shape.text.strip():
                    block.append(shape.text.strip())
                if getattr(shape, "has_table", False):
                    rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                    block.append(_rows_to_md(rows))
                    tables += 1
            except Exception:
                continue
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
                block.append("> 备注：" + slide.notes_slide.notes_text_frame.text.strip())
        except Exception:
            pass
        parts.append("\n\n".join(block))
    return {"text": normalize_text("\n\n".join(parts)), "tables": tables, "images": 0, "pages": len(prs.slides), "mode": "native", "kind": "pptx"}


def parse_file(path: Path, ext: str):
    kind = file_kind(ext)
    if kind == "pdf":
        return parse_pdf(path)
    if kind == "docx":
        if ext == "doc":
            # legacy .doc 必须是 OLE 复合文档；否则直接给出可读错误（R-46）
            head = path.read_bytes()[:8]
            if head[:4] != b"\xd0\xcf\x11\xe0":
                raise ValueError("文件不是有效的 legacy .doc（OLE）格式：请转为 .docx 后上传")
            # legacy .doc: rely on external parsers/textutil-like tools when possible
            text = ""
            for cmd in (["textutil", "-convert", "txt", "-stdout", str(path)], ["antiword", str(path)]):
                try:
                    text = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60).stdout
                    if text.strip():
                        break
                except Exception:
                    continue
            if not text.strip():
                text = _convert_with_soffice(path, "docx")
            if not text.strip():
                raise ValueError("无法解析 legacy .doc 文件：请转为 .docx 后上传，或在服务器安装 LibreOffice 后重试")
            return {"text": normalize_text(text), "tables": 0, "images": 0, "pages": 0, "mode": "native", "kind": "docx"}
        return parse_docx(path)
    if kind == "image":
        text = ocr_image_file(str(path))
        return {
            "text": normalize_text(text), "pages": 1, "mode": "ocr", "kind": "image",
            "tables": len(re.findall(r"<table>", text)), "images": 1,
            "page_spans": [(0, len(text), 1)], "nativeChars": 0, "ocrChars": _nonws_len(text),
        }
    if kind == "csv":
        raw = read_text_file(path)
        parsed = csv_to_markdown_tables(raw, "\t" if ext == "tsv" else ",")
        if parsed:
            return {"text": normalize_text(parsed["text"]), "pages": 0, "mode": "native", "kind": "csv", "tables": parsed["tables"], "images": 0}
        return {"text": normalize_text(raw), "pages": 0, "mode": "native", "kind": "csv", "tables": 0, "images": 0}
    if kind == "html":
        return parse_html(path)
    if kind == "xlsx":
        if ext == "xls":
            return parse_xls(path)
        return parse_xlsx(path)
    if kind == "pptx":
        return parse_pptx(path)
    text = normalize_text(read_text_file(path))
    lines = text.split("\n")
    return {
        "text": text, "pages": 0, "mode": "native", "kind": kind,
        "tables": 0, "images": 0,
        "table_lines": len([l for l in lines if re.fullmatch(r"\s*\|.+\|\s*", l)]),
    }


# ------------------------- blocks / sections / chunking -------------------------

def looks_like_heading(line: str) -> bool:
    t = line.strip()
    if not t or len(t) > 42:
        return False
    if re.match(r"^#{1,6}\s+", t):
        return True
    if re.match(r"^第[一二三四五六七八九十百\d]+[章节条]", t):
        return True
    if re.match(r"^[一二三四五六七八九十]+、", t):
        return True
    if re.match(r"^\d+(\.\d+){1,3}[、.\s]", t) and len(t) < 40:
        return True
    return False


def heading_level_of(line: str) -> int:
    if re.match(r"^#\s", line):
        return 1
    if re.match(r"^##\s", line):
        return 2
    if re.match(r"^###\s", line):
        return 3
    if re.match(r"^第[一二三四五六七八九十百]+章", line):
        return 1
    if re.match(r"^[一二三四五六七八九十]+、", line):
        return 2
    if re.match(r"^\d+\.\d+", line):
        return 3
    if re.match(r"^第[一二三四五六七八九十百\d]+节", line):
        return 2
    return 2


def make_text_block(content: str):
    return {"type": "list" if re.search(r"^\s*[-*•]\s+", content, re.M) else "paragraph", "content": content.strip()}


def parse_markdown_blocks(text: str):
    lines = normalize_text(text).split("\n")
    blocks = []
    buf = []

    def flush():
        nonlocal buf
        if not buf:
            return
        content = "\n".join(buf).strip()
        if content:
            blocks.append(make_text_block(content))
        buf = []

    i = 0
    while i < len(lines):
        line = lines[i]
        trimmed = line.strip()
        if not trimmed:
            flush()
            i += 1
            continue
        hm = re.match(r"^(#{1,6})\s+(.+)$", line)
        if hm:
            flush()
            blocks.append({"type": "heading", "level": len(hm.group(1)), "content": hm.group(2).strip()})
            i += 1
            continue
        if trimmed.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            blocks.append({"type": "code", "content": "\n".join(code)})
            continue
        if re.fullmatch(r"\s*\|.+\|\s*", line):
            flush()
            rows = []
            while i < len(lines) and re.fullmatch(r"\s*\|.+\|\s*", lines[i]):
                rows.append(lines[i].strip())
                i += 1
            if len(rows) >= 2 and re.fullmatch(r"\|[\s:|-]+\|", rows[1]):
                blocks.append({"type": "table", "content": "\n".join(rows), "rows": len(rows) - 2})
            else:
                blocks.append(make_text_block("\n".join(rows)))
            continue
        if re.search(r"<table[\s>]", line, re.I):
            flush()
            html_lines = []
            depth = 0
            while i < len(lines):
                l = lines[i]
                html_lines.append(l)
                depth += len(re.findall(r"<table", l, re.I))
                depth -= len(re.findall(r"</table>", l, re.I))
                i += 1
                if depth <= 0:
                    break
            blocks.append({"type": "table", "content": "\n".join(html_lines), "html": True})
            continue
        if looks_like_heading(line) and not re.search(r"[。；;]$", trimmed):
            flush()
            blocks.append({"type": "heading", "level": heading_level_of(trimmed), "content": re.sub(r"^#{1,6}\s+", "", trimmed)})
            i += 1
            continue
        buf.append(line)
        i += 1
    flush()
    return blocks


def parse_plain_blocks(text: str):
    lines = normalize_text(text).split("\n")
    blocks = []
    buf = []

    def flush():
        nonlocal buf
        content = "\n".join(buf).strip()
        if content:
            blocks.append(make_text_block(content))
        buf = []

    i = 0
    while i < len(lines):
        line = lines[i]
        trimmed = line.strip()
        if not trimmed:
            flush()
            i += 1
            continue
        if re.search(r"<table[\s>]", line, re.I):
            flush()
            html_lines = []
            depth = 0
            while i < len(lines):
                l = lines[i]
                html_lines.append(l)
                depth += len(re.findall(r"<table", l, re.I))
                depth -= len(re.findall(r"</table>", l, re.I))
                i += 1
                if depth <= 0:
                    break
            blocks.append({"type": "table", "content": "\n".join(html_lines), "html": True})
            continue
        if re.fullmatch(r"\s*\|.+\|\s*", line):
            flush()
            rows = []
            while i < len(lines) and re.fullmatch(r"\s*\|.+\|\s*", lines[i]):
                rows.append(lines[i].strip())
                i += 1
            if len(rows) >= 2 and re.fullmatch(r"\|[\s:|-]+\|", rows[1]):
                blocks.append({"type": "table", "content": "\n".join(rows), "rows": len(rows) - 2})
            else:
                blocks.append(make_text_block("\n".join(rows)))
            continue
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if looks_like_heading(trimmed) and len(trimmed) <= 30 and len(nxt) > len(trimmed) + 4 and not re.search(r"[。；;]$", trimmed):
            flush()
            blocks.append({"type": "heading", "level": heading_level_of(trimmed), "content": trimmed})
            i += 1
            continue
        buf.append(line)
        i += 1
    flush()
    return blocks


def build_sections(blocks):
    sections = []
    stack = [{"title": "正文", "level": 1}]
    current = {"id": db.uid("sec"), "idx": 0, "title": "正文", "level": 1, "path": ["正文"], "blocks": []}
    for b in blocks:
        if b["type"] == "heading":
            if current["blocks"] or not sections:
                sections.append(current)
            while stack and stack[-1]["level"] >= b["level"]:
                stack.pop()
            stack.append({"title": b["content"], "level": b["level"]})
            current = {
                "id": db.uid("sec"), "idx": len(sections), "title": b["content"],
                "level": b["level"], "path": [x["title"] for x in stack], "blocks": [],
            }
        else:
            current["blocks"].append(b)
    if current["blocks"] or not sections:
        sections.append(current)
    return sections


def split_large_table(content: str, max_tokens: int = 800):
    if count_tokens(content) <= max_tokens:
        return [content]
    table = extract_table(content)
    if not table:
        return [content]
    header, rows = table
    if not rows:
        return [content]
    width = max([len(header)] + [len(r) for r in rows])
    norm = lambda r: list(r) + [""] * (width - len(r))
    header = norm(header)
    rows = [norm(r) for r in rows]
    h_md = "| " + " | ".join(header) + " |\n| " + " | ".join(["---"] * width) + " |"
    base_tokens = count_tokens(h_md)
    pieces, cur, cur_tokens = [], [], base_tokens
    for row in rows:
        line = "| " + " | ".join(row) + " |"
        rt = count_tokens(line)
        if cur and cur_tokens + rt > max_tokens:
            pieces.append(h_md + "\n" + "\n".join(cur))
            cur, cur_tokens = [], base_tokens
        cur.append(line)
        cur_tokens += rt
    if cur:
        pieces.append(h_md + "\n" + "\n".join(cur))
    return pieces or [content]


def chunk_section(section, strategy: str, embed_fn=None):
    max_chars = 320 if strategy == "child" else 400 if strategy == "semantic" else 460 if strategy == "sliding" else 520
    overlap = 40 if strategy == "child" else 90 if strategy == "sliding" else 0 if strategy == "semantic" else 60
    chunks = []
    buf = []
    size = 0
    kind = "text"

    def flush():
        nonlocal buf, size, kind
        if not buf:
            return
        content = "\n\n".join(buf).strip()
        if not content:
            buf = []
            size = 0
            return
        is_table = kind == "table" or bool(re.search(r"<table[\s>]", content, re.I) or re.search(r"^\|.+\|$", content, re.M))
        chunks.append(
            {
                "content": content,
                "type": "table" if is_table else kind,
                "protected": is_table,
                "tokens": count_tokens(content),
                "keywords": keywords_of(content),
            }
        )
        if overlap > 0 and not is_table:
            tail = content[-overlap:]
            buf = [tail]
            size = len(tail)
        else:
            buf = []
            size = 0

    for b in section["blocks"]:
        b_size = len(b["content"])
        if b["type"] == "table":
            flush()
            for piece in split_large_table(b["content"]):
                buf = [piece]
                size = len(piece)
                kind = "table"
                flush()
            kind = "text"
            continue
        if b["type"] == "code":
            flush()
            buf = ["```\n" + b["content"] + "\n```"]
            size = b_size + 8
            kind = "code"
            flush()
            kind = "text"
            continue
        if size + b_size > max_chars and size > min(220, max_chars * 0.5):
            flush()
        if strategy == "semantic" and buf and b["type"] not in ("table", "code") and size > 80:
            prev_text = "\n\n".join(buf)[-280:]
            try:
                if embed_fn is not None:
                    sim = cosine(embed_fn(prev_text), embed_fn(b["content"][:280]))
                else:
                    sim = cosine(embed_hash(prev_text), embed_hash(b["content"][:280]))
            except Exception:
                sim = cosine(embed_hash(prev_text), embed_hash(b["content"][:280]))
            if sim < 0.16:
                flush()
        piece = b["content"]
        if len(piece) > max_chars * 1.6:
            parts = [p for p in re.split(r"(?<=[。！？；\n])", piece) if p]
            acc = ""
            for p in parts:
                if len(acc) + len(p) > max_chars and len(acc) > 80:
                    buf.append(acc.strip())
                    size += len(acc)
                    flush()
                    acc = ""
                acc += p
            if acc.strip():
                buf.append(acc.strip())
                size += len(acc)
        else:
            buf.append(piece)
            size += b_size
    flush()
    return [c for c in chunks if len(re.sub(r"\s", "", c["content"])) >= 8]


def split_chunks(sections, strategy: str, embed_fn=None):
    out = []
    idx = 0
    for section in sections:
        for c in chunk_section(section, strategy, embed_fn=embed_fn):
            path = " / ".join(section["path"])
            out.append({
                **c,
                "section_id": section["id"],
                "section_title": section["title"],
                "section_path": path,
                "idx": idx,
            })
            idx += 1
    return out


QA_TABLE_Q_RE = re.compile(r"^(问题|问|question|q)$", re.I)
QA_TABLE_A_RE = re.compile(r"^(答案|答|回答|回复|answer|a)$", re.I)
QA_TEXT_RE = re.compile(
    r"(?:^|\n)\s*(?:\*\*)?(?:问|Q)(?:\*\*)?[：:]\s*(.+?)\s*(?:\*\*)?(?:答|A)(?:\*\*)?[：:]\s*(.+?)"
    r"(?=(?:\n\s*(?:\*\*)?(?:问|Q)(?:\*\*)?[：:])|\Z)",
    re.S | re.I,
)


def extract_qa_pairs(text: str) -> list[dict]:
    """从 Markdown 表格（问题/答案列）或 问：/答： 标记中提取 QA 对（G-05，对标 FastGPT QA 拆分）。"""
    pairs, seen = [], set()

    def push(q, a):
        q = re.sub(r"\s+", " ", str(q or "")).strip()
        a = str(a or "").strip()
        if len(q) < 4 or len(a) < 2:
            return
        key = q[:60].lower()
        if key in seen:
            return
        seen.add(key)
        pairs.append({"q": q[:500], "a": a[:4000]})

    lines = (text or "").split("\n")
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            cells = [[c.strip() for c in row.strip().strip("|").split("|")] for row in lines[i:j]]
            if len(cells) >= 2:
                header = cells[0]
                qi = next((k for k, h in enumerate(header) if QA_TABLE_Q_RE.match(h)), None)
                ai = next((k for k, h in enumerate(header) if QA_TABLE_A_RE.match(h)), None)
                if qi is not None and ai is not None:
                    for row in cells[1:]:
                        if row and all(re.match(r"^:?-{2,}:?$", c or "---") for c in row):
                            continue
                        if len(row) > max(qi, ai):
                            push(row[qi], row[ai])
            i = j
        else:
            i += 1
    for m in QA_TEXT_RE.finditer(text or ""):
        push(m.group(1), m.group(2))
    return pairs


def qa_chunks_from_text(text: str, sections) -> list[dict]:
    pairs = extract_qa_pairs(text)
    out = []
    for i, p in enumerate(pairs):
        content = f"问：{p['q']}\n答：{p['a']}"
        out.append({
            "content": content, "type": "qa", "protected": True,
            "tokens": count_tokens(content), "keywords": keywords_of(p["q"] + " " + p["a"]),
            "qa_question": p["q"],
            "section_id": None, "section_title": "QA 问答对", "section_path": "QA 问答对",
            "idx": i,
        })
    return out


def split_chunks_parent_child(sections, parent_chars: int = 1200) -> list[dict]:
    """父子分段（G-05，对标 Dify 父子块）：父块 ~1200 字存上下文，子块 ~320 字参与检索。"""
    out, idx, pcount = [], 0, 0
    for section in sections:
        groups, cur, size = [], [], 0
        for b in section["blocks"]:
            bl = len(b["content"])
            if b["type"] == "table":
                if cur:
                    groups.append(cur); cur, size = [], 0
                groups.append([b])
                continue
            if size + bl > parent_chars and cur:
                groups.append(cur); cur, size = [], 0
            cur.append(b); size += bl
        if cur:
            groups.append(cur)
        for group in groups:
            pcontent = "\n\n".join(b["content"] for b in group).strip()
            if not pcontent:
                continue
            pcount += 1
            pkey = f"p{pcount}"
            path = " / ".join(section["path"])
            out.append({
                "content": pcontent, "type": "parent", "protected": True,
                "tokens": count_tokens(pcontent), "keywords": keywords_of(pcontent),
                "section_id": section["id"], "section_title": section["title"], "section_path": path,
                "idx": idx, "_key": pkey,
            })
            idx += 1
            for c in chunk_section({"blocks": group}, "child"):
                out.append({
                    **c, "parent_key": pkey,
                    "section_id": section["id"], "section_title": section["title"], "section_path": path,
                    "idx": idx,
                })
                idx += 1
    return out


def page_for_offset(offset: int, page_spans, pages: int) -> int:
    if page_spans:
        for start, end, page_no in page_spans:
            if start <= offset < end:
                return page_no
        return page_spans[-1][2] if offset >= page_spans[-1][1] else page_spans[0][2]
    if not pages or pages <= 1:
        return 1
    return 1


def count_images(text: str) -> int:
    return len(re.findall(r"<img[\s>]|!\[[^\]]*\]\(", text or "", re.I))


def score_route(ext, text, pages, tables, images, char_count, parsed_mode=None, native_chars=None):
    kind = file_kind(ext)
    reasons = []
    if kind == "image":
        return {"route": "ocr", "reason": "图片类文件，直接进入 OCR 识别"}
    if kind == "pdf":
        base_chars = native_chars if native_chars is not None else char_count
        density = base_chars / max(1, pages or 1)
        if parsed_mode == "ocr" or density < 60:
            reasons.append(f"PDF 文本密度 {density:.0f} 字/页，疑似扫描件，进入 OCR 识别")
        else:
            reasons.append(f"PDF 原生文本层可用（{density:.0f} 字/页）")
    else:
        reasons.append("原生解析链路")
    if tables >= 1:
        reasons.append(f"检测到 {tables} 个表格，启用表格保护")
    if images >= 1:
        reasons.append(f"检测到 {images} 张图片")
    return {"route": "native", "reason": "；".join(reasons)}


def _route_meta(parsed, heuristic, char_count):
    return {
        "route": "ocr" if parsed.get("mode") == "ocr" else "native",
        "routeReason": heuristic["reason"],
        "nativeChars": parsed.get("nativeChars", char_count),
        "ocrChars": parsed.get("ocrChars", 0),
    }


# ------------------------- ingestion -------------------------

def ingest_buffer(
    name: str, buffer: bytes = b"", kb: str = "default", strategy: str = "auto", source: str = "upload",
    doc_id: str | None = None, kb_id: str | None = None, source_id: str | None = None,
    source_type: str | None = None, external_id: str = "", source_url: str = "",
    external_version: str = "", content_hash: str = "", last_synced_at: str | None = None,
    progress=None, src_path: Path | None = None,
):
    doc_id = doc_id or db.uid("doc")
    with _doc_lock(doc_id):
        def report(stage, pct, detail=""):
            if progress:
                try:
                    progress(stage, pct, detail)
                except Exception:
                    pass

        safe_name = Path(str(name or "document")).name
        if src_path is not None:
            size = src_path.stat().st_size
            h = hashlib.sha256()
            with open(src_path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            digest = h.hexdigest()
        else:
            size = len(buffer)
            digest = hashlib.sha256(buffer).hexdigest()
        ext = ext_of(safe_name)
        if not re.fullmatch(r"[a-z0-9]{1,10}", ext or ""):
            raise ValueError(f"非法或不支持的文件扩展名: {ext}")
        if ext not in ALLOWED_EXTS:
            raise ValueError(f"不支持的文件类型: .{ext}")
        existing = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
        store = storage.get_storage()
        stored = (existing or {}).get("path") or storage.build_key(f"{doc_id}.{ext}")
        # 防御性路径检查（拒绝 .. 或绝对路径）
        if ".." in Path(stored).parts or stored.startswith("/"):
            raise ValueError("非法存储路径")
        cleanup_parse_path = None
        if src_path is not None:
            if store.backend == "local":
                store.save_path(stored, src_path)
                parse_path = store.local_path(stored)
            else:
                # 远端对象存储：先本地保留供解析，结束时清理，避免上传后再回拉一次
                store.save_bytes(stored, src_path.read_bytes())
                parse_path = src_path
                cleanup_parse_path = src_path
        else:
            store.save_bytes(stored, buffer)
            local = store.local_path(stored) if hasattr(store, "local_path") else None
            if local is not None:
                parse_path = local
            else:
                tmp = tempfile.NamedTemporaryFile(delete=False, dir=str(config.DATA_DIR), suffix=f".{ext}")
                tmp.write(buffer)
                tmp.close()
                parse_path = Path(tmp.name)
                cleanup_parse_path = parse_path

        kb_row = None
        if kb_id:
            kb_row = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
        if not kb_row:
            kb_row = db.query_one("SELECT * FROM knowledge_bases WHERE slug = ?", (kb or "default",))
        if not kb_row:
            kb_row = db.query_one("SELECT * FROM knowledge_bases WHERE id = 'kb_default'")
        if not kb_row:
            raise ValueError("知识库不存在")
        kb_id = kb_row["id"]
        kb_slug = kb_row["slug"]

        source_type_final = source_type or (existing or {}).get("source_type") or source or "upload"
        source_id_final = source_id if source_id is not None else (existing or {}).get("source_id")
        external_id_final = external_id if external_id != "" else ((existing or {}).get("external_id") or "")
        source_url_final = source_url or ((existing or {}).get("source_url") or "")
        external_version_final = external_version or ((existing or {}).get("external_version") or "")
        content_hash_final = content_hash or digest
        last_synced_final = last_synced_at or (existing or {}).get("last_synced_at")

        t0 = time.perf_counter() * 1000
        had_chunks = 0
        if existing:
            had_chunks = db.query_one("SELECT COUNT(*) AS n FROM chunks WHERE doc_id = ?", (doc_id,))["n"]
        cleared = False
        now = db.now_iso()

        if existing:
            db.execute(
                """UPDATE documents SET name=?, ext=?, size=?, status='processing', strategy=?, kb=?, kb_id=?,
                   source_id=?, source_type=?, external_id=?, source_url=?, external_version=?, content_hash=?,
                   last_synced_at=?, updated_at=?, error=NULL WHERE id=?""",
                (safe_name, ext, size, strategy, kb_slug, kb_id, source_id_final, source_type_final,
                 external_id_final, source_url_final, external_version_final, content_hash_final, last_synced_final,
                 now, doc_id),
            )
        else:
            db.execute(
                """INSERT INTO documents
                   (id, kb, kb_id, name, ext, size, path, status, strategy, source_id, source_type, external_id,
                    source_url, external_version, content_hash, last_synced_at, created_at, updated_at, meta)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (doc_id, kb_slug, kb_id, safe_name, ext, size, stored, "processing", strategy,
                 source_id_final, source_type_final, external_id_final, source_url_final, external_version_final,
                 content_hash_final, last_synced_final, now, now, db.json_dump({"source": source})),
            )
        db.log_event(doc_id, "save", "done", f"已保存源文件 {size / 1024:.1f} KB", 40)
        report("save", 10, "源文件已保存")

        try:
            parsed = parse_file(parse_path, ext)
            text = normalize_text(parsed.get("text") or "")
            if not text.strip():
                raise ValueError("未能从文档中提取到文本内容")
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            char_count = _nonws_len(text)
            db.log_event(
                doc_id, "parse", "done",
                f"{'OCR 识别' if parsed.get('mode') == 'ocr' else '原生解析'} · {char_count} 字符",
                time.perf_counter() * 1000 - t0,
            )
            report("parse", 32, "解析完成")

            heuristic = score_route(
                ext, text, parsed.get("pages", 0), parsed.get("tables", 0), parsed.get("images", 0), char_count,
                parsed.get("mode"), parsed.get("nativeChars"),
            )
            kind = parsed.get("kind")
            blocks = parse_markdown_blocks(text) if kind in ("markdown", "html") else parse_plain_blocks(text)
            sections = build_sections(blocks)
            # 把章节标题里的领域词补充进 jieba 词典（如「年假」「住宿标准」），减少核心词被拆碎（P0-2）
            try:
                from .text import heading_phrases, register_domain_words
                register_domain_words(heading_phrases([s.get("title") for s in sections]))
            except Exception:
                pass
            block_tables = len([b for b in blocks if b["type"] == "table"])
            table_count = max(block_tables, parsed.get("tables", 0))
            image_count = max(count_images(text), parsed.get("images", 0))
            strategy = strategy if strategy in ALLOWED_STRATEGIES else "auto"
            strategy_used = ("table" if table_count >= 2 else "structure") if strategy == "auto" else strategy
            provider = get_embedding_provider()
            semantic_fn = provider.embed if (strategy_used == "semantic" and provider.provider != "hash") else None
            strategy_fallback = None
            if strategy_used == "qa":
                chunks = qa_chunks_from_text(text, sections)
                if not chunks:
                    strategy_fallback = "structure"
                    strategy_used = "structure"
                    chunks = split_chunks(sections, strategy_used, embed_fn=semantic_fn)
            elif strategy_used == "parent_child":
                chunks = split_chunks_parent_child(sections)
            else:
                chunks = split_chunks(sections, strategy_used, embed_fn=semantic_fn)
            table_count = max(table_count, len([c for c in chunks if c.get("type") == "table"]))

            if not chunks:
                fallback = text[:4000]
                chunks = [{
                    "content": fallback, "type": "text", "protected": False,
                    "tokens": count_tokens(fallback), "keywords": keywords_of(fallback),
                    "section_id": sections[0]["id"] if sections else None,
                    "section_title": sections[0]["title"] if sections else "正文",
                    "section_path": " / ".join(sections[0]["path"]) if sections else "正文",
                    "idx": 0,
                }]
            db.log_event(doc_id, "chunk", "done", f"{len(sections)} 个 Section · {len(chunks)} 个 Chunk", 30)
            report("chunk", 55, f"生成 {len(chunks)} 个 Chunk")

            indexed_chunks = [c for c in chunks if c.get("type") != "parent"]
            embeddings = provider.embed_batch([c.get("qa_question") or c["content"] for c in indexed_chunks])
            report("embed", 80, f"写入 {len(indexed_chunks)} 条向量")

            now = db.now_iso()
            page_spans = parsed.get("page_spans") or []
            pages = int(parsed.get("pages") or 0)  # 0 = 该格式无页概念（R-28）
            total_chars = max(1, len(text))
            cursor = 0
            token_total = 0
            fts_ok = db.fts_available()
            with db.transaction() as conn:
                if fts_ok:
                    try:
                        db.delete_doc_fts(conn, doc_id)
                    except Exception:
                        fts_ok = False
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
                conn.execute("DELETE FROM sections WHERE doc_id = ?", (doc_id,))
                for sec in sections:
                    conn.execute(
                        "INSERT INTO sections (id, doc_id, idx, title, level, path, page) VALUES (?,?,?,?,?,?,?)",
                        (sec["id"], doc_id, sec["idx"], sec["title"], sec["level"], " / ".join(sec["path"]), 1),
                    )
                emb_iter = iter(embeddings)
                key_to_cid = {}
                for c in chunks:
                    is_parent = c.get("type") == "parent"
                    vec = None if is_parent else next(emb_iter)
                    probe = c["content"][:24]
                    start = text.find(probe, max(0, cursor - 200))
                    if start < 0:
                        start = cursor
                    end = start + len(c["content"])
                    cursor = max(cursor, end)
                    if page_spans:
                        page_no = page_for_offset(start, page_spans, pages)
                    elif pages > 1:
                        page_no = max(1, min(pages, round(start / total_chars * (pages - 1)) + 1))
                    else:
                        page_no = pages
                    token_total += int(c.get("tokens") or 0)
                    cid = db.uid("chk")
                    if c.get("_key"):
                        key_to_cid[c["_key"]] = cid
                    parent_id = key_to_cid.get(c.get("parent_key")) if c.get("parent_key") else None
                    conn.execute(
                        """INSERT INTO chunks
                           (id, doc_id, section_id, idx, content, chunk_type, protected, tokens, start_offset, end_offset,
                            page, enabled, vector, keywords, parent_id, qa_question, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            cid, doc_id, c.get("section_id"), c["idx"], c["content"], c["type"],
                            1 if c.get("protected") else 0, c.get("tokens", 0), start, end, page_no, 1,
                            vector_to_blob(vec) if vec is not None else None,
                            db.json_dump(c.get("keywords") or []), parent_id, c.get("qa_question"), now, now,
                        ),
                    )
                    if fts_ok and not is_parent:
                        try:
                            db.upsert_chunk_fts(conn, cid, doc_id, kb_id, tokenize_fts(c["content"]), replace=False)
                        except Exception as fts_exc:
                            fts_ok = False
                            logger.warning("FTS insert failed for %s: %s", cid, fts_exc)
                            db.set_meta("fts_last_error", f"{doc_id}: {fts_exc}")
                conn.execute(
                    """UPDATE documents SET status='ready', stale=0, error=NULL, parse_mode=?, page_count=?, char_count=?, table_count=?,
                       image_count=?, chunk_count=?, token_count=?, meta=?, updated_at=? WHERE id=?""",
                    (
                        parsed.get("mode", "native"), pages, char_count, table_count, image_count,
                        len(chunks), token_total,
                        db.json_dump({
                            **(_route_meta(parsed, heuristic, char_count)),
                            "source": source,
                            "strategy": strategy_used,
                            "strategyLabel": STRATEGY_LABEL.get(strategy_used, strategy_used),
                            **({"strategyFallback": strategy_fallback} if strategy_fallback else {}),
                            **({"qaPairs": len([c for c in chunks if c.get("type") == "qa"])} if strategy_used == "qa" else {}),
                            **({"parentChunks": len([c for c in chunks if c.get("type") == "parent"])} if strategy_used == "parent_child" else {}),
                        }),
                        db.now_iso(), doc_id,
                    ),
                )
            cleared = True
            report("index", 92, "向量与全文索引已更新")
            db.log_event(doc_id, "embed", "done", f"写入 {len(indexed_chunks)} 条向量（{provider.dim} 维 · {provider.provider}）", 80)
            db.log_event(doc_id, "ready", "done", f"入库完成，用时 {int(time.perf_counter() * 1000 - t0)} ms", time.perf_counter() * 1000 - t0)

            if _vector_store is not None:
                try:
                    _vector_store.rebuild_doc(doc_id)
                except Exception as exc:
                    logger.warning("vector store sync failed for %s: %s", doc_id, exc)
            report("ready", 100, "入库完成")
            return get_document(doc_id)
        except Exception as exc:
            # 服务端保留原始异常（下方 raise），落库与事件里只写脱敏后的人话提示（P0-4）
            public_msg = public_error_message(exc)
            if existing and had_chunks > 0 and not cleared:
                db.execute(
                    "UPDATE documents SET status='ready', stale=1, error=?, updated_at=? WHERE id=?",
                    (public_msg, db.now_iso(), doc_id),
                )
            else:
                db.execute(
                    "UPDATE documents SET status='failed', error=?, updated_at=? WHERE id=?",
                    (public_msg, db.now_iso(), doc_id),
                )
            db.log_event(doc_id, "error", "failed", public_msg, time.perf_counter() * 1000 - t0)
            raise
        finally:
            if cleanup_parse_path is not None:
                cleanup_parse_path.unlink(missing_ok=True)

def serialize_document(row) -> dict:
    if not row:
        return None
    out = dict(row)
    out["meta"] = db.json_load(out.get("meta"), {}) or {}
    out["tags"] = db.json_load(out.get("tags"), []) or []
    out["metadata"] = db.json_load(out.get("metadata"), {}) or {}
    return out


def append_qa_chunk(kb_id: str, question: str, answer: str, source_label: str = "人工纠正") -> str:
    """向知识库追加一条 QA 知识（纠正回流 G-04）：挂在该库的「人工纠正问答」虚拟文档下。"""
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise ValueError("知识库不存在")
    question = (question or "").strip()[:500]
    answer = (answer or "").strip()[:4000]
    if len(question) < 4 or len(answer) < 2:
        raise ValueError("问题或答案过短")
    doc = db.query_one("SELECT * FROM documents WHERE kb_id = ? AND source_type = 'correction'", (kb_id,))
    now = db.now_iso()
    if not doc:
        doc_id = db.uid("doc")
        db.execute(
            """INSERT INTO documents (id, kb, kb_id, name, ext, size, status, parse_mode, strategy, source_type,
                                      char_count, chunk_count, token_count, meta, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, kb["slug"], kb_id, "人工纠正问答.md", "md", 0, "ready", "native", "qa", "correction",
             0, 0, 0, db.json_dump({"source": "correction", "strategy": "qa", "strategyLabel": "QA 问答对（人工纠正）"}), now, now),
        )
    else:
        doc_id = doc["id"]
    content = f"问：{question}\n答：{answer}"
    tokens = count_tokens(content)
    vec = get_embedding_provider().embed(question)
    cid = db.uid("chk")
    next_idx = db.query_one("SELECT COALESCE(MAX(idx), -1) + 1 AS n FROM chunks WHERE doc_id = ?", (doc_id,))["n"]
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO chunks
               (id, doc_id, section_id, idx, content, chunk_type, protected, tokens, start_offset, end_offset,
                page, enabled, vector, keywords, qa_question, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, doc_id, None, next_idx, content, "qa", 1, tokens, 0, len(content),
             1, 1, vector_to_blob(vec), db.json_dump(keywords_of(question + " " + answer)), question, now, now),
        )
        if db.fts_available():
            try:
                db.upsert_chunk_fts(conn, cid, doc_id, kb_id, tokenize_fts(content), replace=False)
            except Exception as exc:
                logger.warning("correction FTS insert failed: %s", exc)
        conn.execute(
            """UPDATE documents SET chunk_count = chunk_count + 1, token_count = token_count + ?,
                   char_count = char_count + ?, updated_at = ? WHERE id = ?""",
            (tokens, len(content), now, doc_id),
        )
    if _vector_store is not None:
        try:
            _vector_store.rebuild_doc(doc_id)
        except Exception as exc:
            logger.warning("correction vector sync failed: %s", exc)
    return cid


def get_document(doc_id: str):
    row = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    return serialize_document(row) if row else None


def row_to_chunk(row: dict) -> dict:
    out = dict(row)
    out["keywords"] = db.json_load(out.get("keywords"), []) or []
    out["protected"] = bool(out.get("protected"))
    out["enabled"] = bool(out.get("enabled"))
    out.pop("vector", None)
    out["content_preview"] = (out.get("content") or "")[:120]
    return out


def delete_document(doc_id: str) -> bool:
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        return False
    db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    db.execute("DELETE FROM ingest_events WHERE doc_id = ?", (doc_id,))
    if not db.db_dialect.is_pg():
        try:
            db.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))
        except Exception:
            pass

    if doc.get("path"):
        try:
            storage.get_storage().delete(doc["path"])
        except Exception:
            pass
    if _vector_store is not None:
        try:
            _vector_store.delete_doc(doc_id)
        except Exception as exc:
            logger.warning("vector store delete_doc failed: %s", exc)
    with _DOC_LOCKS_GUARD:
        _DOC_LOCKS.pop(doc_id, None)
    return True


def reindex_document(doc_id: str, strategy: str | None = None):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise ValueError("document not found")
    key = doc.get("path") or ""
    if not key:
        raise ValueError("源文件不存在，无法重建索引")
    try:
        raw_bytes = storage.get_storage().read_bytes(key)
    except FileNotFoundError:
        raise ValueError("源文件不存在，无法重建索引")
    chosen = strategy if strategy in ALLOWED_STRATEGIES else (doc.get("strategy") if doc.get("strategy") in ALLOWED_STRATEGIES else "auto")
    return ingest_buffer(
        doc["name"], raw_bytes, kb=doc.get("kb") or "default", strategy=chosen, source="reindex",
        doc_id=doc_id, kb_id=doc.get("kb_id"), source_id=doc.get("source_id"), source_type=doc.get("source_type"),
        external_id=doc.get("external_id") or "", source_url=doc.get("source_url") or "",
        external_version=doc.get("external_version") or "", content_hash=doc.get("content_hash") or "",
        last_synced_at=doc.get("last_synced_at"),
    )
