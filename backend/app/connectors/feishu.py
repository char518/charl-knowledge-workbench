import logging
import os
import tempfile
import time

import httpx

from .base import BaseConnector, RemoteDocMeta, RemoteDocument, RemoteSpace
from .url_parser import parse_source_url

logger = logging.getLogger("ragagent.connector.feishu")


def _text_of_block(block: dict) -> str:
    keys = ["text", "heading1", "heading2", "heading3", "heading4", "heading5", "heading6",
            "heading7", "heading8", "heading9", "bullet", "ordered", "code", "quote", "todo", "callout", "equation"]
    for k in keys:
        node = block.get(k)
        if isinstance(node, dict) and node.get("elements"):
            parts = []
            for el in node.get("elements") or []:
                if el.get("text_run"):
                    parts.append(str((el["text_run"].get("content") or "")))
                elif el.get("equation"):
                    parts.append(str(el["equation"].get("content") or ""))
                elif el.get("mention_doc"):
                    parts.append(str(el["mention_doc"].get("title") or ""))
            if parts:
                return "".join(parts)
    for k in ("text", "heading1", "heading2", "heading3", "bullet", "ordered", "code", "quote"):
        node = block.get(k)
        if isinstance(node, dict) and node.get("content"):
            return str(node.get("content"))
    return ""


def _rows_to_md(rows):
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    clean = [[str(c if c is not None else "").replace("|", "/").replace("\n", " ").strip() for c in r] + [""] * (width - len(r)) for r in rows]
    md = ["| " + " | ".join(clean[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    md += ["| " + " | ".join(r) + " |" for r in clean[1:]]
    return "\n".join(md)


class FeishuConnector(BaseConnector):
    provider = "feishu"

    def __init__(self, credentials: dict, config: dict | None = None):
        super().__init__(credentials, config)
        self.app_id = self.credentials.get("app_id") or ""
        self.app_secret = self.credentials.get("app_secret") or ""
        self.base_url = (self.credentials.get("base_url") or "https://open.feishu.cn/open-apis").rstrip("/")
        self.domain = self.credentials.get("domain") or "https://feishu.cn"
        self._token = None
        self._token_expire = 0
        self.client = httpx.Client(timeout=25)

    def _tenant_token(self):
        if self._token and time.time() < self._token_expire - 300:
            return self._token
        resp = self.client.post(
            self.base_url + "/auth/v3/tenant_access_token/internal",
            json={"app_id": self.app_id, "app_secret": self.app_secret},
        )
        data = resp.json()
        if resp.status_code >= 400 or data.get("code") not in (0, None):
            raise RuntimeError(f"飞书鉴权失败: {data.get('msg') or resp.text[:200]}")
        self._token = data.get("tenant_access_token")
        self._token_expire = time.time() + int(data.get("expire") or 7200)
        return self._token

    def _headers(self):
        return {"Authorization": f"Bearer {self._tenant_token()}"}

    def _get(self, path: str, params=None):
        resp = self.client.get(self.base_url + path, params=params or {}, headers=self._headers())
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text}
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("code") not in (0, None)):
            raise RuntimeError(f"飞书 API 错误 {resp.status_code}: {data.get('msg') if isinstance(data, dict) else data}")
        return data.get("data") if isinstance(data, dict) and "data" in data else data

    def _download(self, file_token: str) -> bytes:
        resp = self.client.get(self.base_url + f"/drive/v1/medias/{file_token}/download", headers=self._headers())
        if resp.status_code >= 400:
            raise RuntimeError(f"下载飞书素材失败 {resp.status_code}")
        return resp.content

    def test_connection(self):
        try:
            self._tenant_token()
            spaces = self.list_spaces()
            return {"ok": True, "spaces": len(spaces), "message": "连接成功"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def list_spaces(self):
        data = self._get("/wiki/v2/spaces", {"page_size": 50})
        out = []
        for item in data.get("items") or []:
            sid = item.get("space_id") or item.get("spaceId")
            out.append(RemoteSpace(space_id=str(sid), name=item.get("name") or str(sid), description=item.get("description") or ""))
        return out

    def _walk_wiki(self, space_id: str, parent_token: str = "", parent_path: str = "", cfg: dict | None = None):
        cfg = cfg or {}
        out = []
        try:
            data = self._get(f"/wiki/v2/spaces/{space_id}/nodes", {
                "parent_node_token": parent_token or None, "page_size": 50,
            })
        except Exception as exc:
            logger.warning("feishu wiki nodes failed: %s", exc)
            return out
        for item in data.get("items") or []:
            node_token = item.get("node_token") or item.get("nodeToken")
            obj_token = item.get("obj_token") or item.get("objToken") or node_token
            obj_type = item.get("obj_type") or item.get("objType") or "docx"
            title = item.get("title") or node_token
            path = (parent_path + " / " + title).strip(" /")
            out.append(RemoteDocMeta(
                external_id=str(node_token),
                title=title,
                url=f"{self.domain}/wiki/{node_token}",
                updated_at=str(item.get("obj_edit_time") or ""),
                version=str(item.get("obj_edit_time") or ""),
                parent_path=parent_path,
                doc_type=str(obj_type),
                space_id=space_id,
            ))
            if cfg.get("sync_children", True) and item.get("has_child"):
                out.extend(self._walk_wiki(space_id, node_token, path, cfg))
        return out

    def _walk_drive(self, folder_token: str, parent_path: str = ""):
        out = []
        try:
            data = self._get("/drive/v1/files", {"folder_token": folder_token, "page_size": 50})
        except Exception as exc:
            logger.warning("feishu drive files failed: %s", exc)
            return out
        for item in data.get("files") or []:
            token = item.get("token") or item.get("file_token")
            name = item.get("name") or token
            ftype = item.get("type") or "file"
            url = item.get("url") or f"{self.domain}/{ftype}/{token}"
            out.append(RemoteDocMeta(
                external_id=str(token), title=name, url=url, updated_at=str(item.get("modified_time") or ""),
                version=str(item.get("modified_time") or ""), parent_path=parent_path, doc_type=ftype,
            ))
        return out

    def list_documents(self, space_id: str, config: dict | None = None):
        cfg = config or self.config or {}
        if cfg.get("folder_token"):
            return self._walk_drive(cfg["folder_token"], cfg.get("parent_path") or "")
        if not space_id and cfg.get("space_id"):
            space_id = cfg.get("space_id")
        return self._walk_wiki(space_id, "", "", cfg) if space_id else []

    def _resolve_node(self, token: str):
        try:
            data = self._get("/wiki/v2/spaces/get_node", {"token": token})
            node = data.get("node") or data
            if node.get("obj_token"):
                return node.get("obj_token"), node.get("obj_type") or "docx", node
        except Exception:
            pass
        return token, None, None

    def _block_map(self, document_id: str):
        blocks = []
        page_token = ""
        while True:
            params = {"page_size": 500, "document_revision_id": -1}
            if page_token:
                params["page_token"] = page_token
            data = self._get(f"/docx/v1/documents/{document_id}/blocks", params)
            blocks.extend(data.get("items") or [])
            if not data.get("has_more"):
                break
            page_token = data.get("page_token") or ""
            if not page_token:
                break
        return {b.get("block_id"): b for b in blocks}, blocks

    def _render_blocks(self, blocks_map: dict, root_id: str, cfg: dict, depth: int = 0, seen=None):
        if seen is None:
            seen = set()
        if depth > 12 or not root_id or root_id in seen or root_id not in blocks_map:
            return ""
        seen.add(root_id)
        b = blocks_map[root_id]
        btype = int(b.get("block_type") or 2)
        text = _text_of_block(b).strip()
        lines = []
        if btype in range(3, 12) and text:
            lines.append("#" * min(6, max(1, btype - 2)) + " " + text)
        elif btype == 12 and text:
            lines.append("- " + text)
        elif btype == 13 and text:
            lines.append("1. " + text)
        elif btype == 14 and text:
            lines.append("```\n" + text + "\n```")
        elif btype in (15, 34) and text:
            lines.append("> " + text)
        elif btype == 17 and text:
            lines.append("- [ ] " + text)
        elif btype == 19 and text:
            lines.append("> " + text)
        elif btype == 2 and text:
            lines.append(text)
        elif btype == 27:
            token = (b.get("image") or {}).get("token")
            if token and cfg.get("ocr_images", True):
                try:
                    from .. import ingest
                    content = self._download(token)
                    with tempfile.NamedTemporaryFile(suffix=".png", delete=False, dir=str(ingest.config.DATA_DIR)) as tmp:
                        tmp.write(content)
                        tp = tmp.name
                    try:
                        ocr_text = ingest.ocr_image_file(tp)
                    finally:
                        try:
                            os.unlink(tp)
                        except Exception:
                            pass
                    if ocr_text.strip():
                        lines.append("[图片识别文字：" + " ".join(ocr_text.split())[:1200] + "]")
                except Exception as exc:
                    logger.warning("feishu image OCR failed: %s", exc)
        elif btype == 31:
            table = b.get("table") or {}
            cells = table.get("cells") or table.get("cell_ids") or []
            prop = table.get("property") or {}
            cols = int(prop.get("column_size") or prop.get("columnSize") or 0)
            if cells and cols > 0:
                rows = []
                for i in range(0, len(cells), cols):
                    row = []
                    for cid in cells[i:i + cols]:
                        cell = blocks_map.get(cid) or {}
                        texts = []
                        for child in cell.get("children") or []:
                            t = _text_of_block(blocks_map.get(child) or {}).strip()
                            if t:
                                texts.append(t)
                        row.append(" ".join(texts))
                    rows.append(row)
                if rows:
                    lines.append(_rows_to_md(rows))
        elif btype == 30:
            token = (b.get("sheet") or {}).get("token")
            if token:
                try:
                    lines.append(self._fetch_sheet(token))
                except Exception as exc:
                    logger.warning("feishu sheet block failed: %s", exc)
                    lines.append(f"[在线表格：{token}]")

        child_texts = []
        for cid in b.get("children") or []:
            t = self._render_blocks(blocks_map, cid, cfg, depth + 1, seen)
            if t:
                child_texts.append(t)
        if lines and child_texts:
            return "\n\n".join(lines) + "\n\n" + "\n\n".join(child_texts)
        if lines:
            return "\n\n".join(lines)
        return "\n\n".join(child_texts)

    def _fetch_docx(self, document_id: str, cfg: dict):
        try:
            blocks_map, blocks = self._block_map(document_id)
            if blocks:
                root = blocks[0].get("block_id")
                md = self._render_blocks(blocks_map, root, cfg)
                if md.strip():
                    return md
        except Exception as exc:
            logger.warning("feishu blocks failed, falling back raw_content: %s", exc)
        data = self._get(f"/docx/v1/documents/{document_id}/raw_content")
        return str(data.get("content") or "")

    def _fetch_sheet(self, token: str):
        try:
            info = self._get(f"/sheets/v3/spreadsheets/{token}/sheets/query")
            sheets = info.get("sheets") or []
        except Exception:
            sheets = []
        parts = []
        for sh in sheets:
            sid = sh.get("sheet_id") or sh.get("sheetId")
            title = sh.get("title") or sid
            try:
                vals = self._get(f"/sheets/v2/spreadsheets/{token}/values/{sid}")
                vr = vals.get("valueRange") or {}
                rows = vr.get("values") or []
                if rows:
                    parts.append(f"## {title}\n\n" + _rows_to_md(rows))
            except Exception:
                continue
        return "\n\n".join(parts) if parts else f"[在线表格：{token}]"

    def _fetch_bitable(self, token: str):
        parts = []
        try:
            tables = self._get(f"/bitable/v1/apps/{token}/tables", {"page_size": 50})
            for t in tables.get("items") or []:
                tid = t.get("table_id")
                tname = t.get("name") or tid
                recs = self._get(f"/bitable/v1/apps/{token}/tables/{tid}/records", {"page_size": 200})
                rows = []
                for rec in recs.get("items") or []:
                    fields = rec.get("fields") or {}
                    if not rows:
                        rows.append(list(fields.keys()))
                    rows.append([fields.get(k) for k in rows[0]])
                if rows:
                    parts.append(f"## {tname}\n\n" + _rows_to_md(rows))
        except Exception as exc:
            raise RuntimeError(f"读取飞书多维表格失败: {exc}")
        return "\n\n".join(parts) if parts else f"[多维表格：{token}]"

    def fetch_document(self, external_id: str, meta: RemoteDocMeta | None = None):
        cfg = self.config or {}
        obj_token, obj_type, node = self._resolve_node(external_id)
        doc_type = obj_type or (meta.doc_type if meta else "") or cfg.get("doc_type") or "docx"
        if doc_type in ("doc", "docx"):
            markdown = self._fetch_docx(obj_token, cfg)
        elif doc_type == "sheet":
            markdown = self._fetch_sheet(obj_token)
        elif doc_type == "bitable":
            markdown = self._fetch_bitable(obj_token)
        elif doc_type in ("file", "pdf"):
            content = self._download(obj_token)
            ext = os.path.splitext((meta.title if meta else "") or "")[1].lstrip(".").lower() or "pdf"
            doc_meta = meta or RemoteDocMeta(external_id=external_id, title=external_id, url=f"{self.domain}/{doc_type}/{obj_token}")
            return RemoteDocument(meta=doc_meta, markdown="", raw_bytes=content, raw_ext=ext)
        else:
            raise RuntimeError(f"暂不支持的飞书文档类型: {doc_type}")
        if node and meta:
            meta.url = meta.url or f"{self.domain}/wiki/{external_id}"
        doc_meta = meta or RemoteDocMeta(external_id=external_id, title=external_id, url=f"{self.domain}/{doc_type}/{obj_token}", doc_type=doc_type)
        return RemoteDocument(meta=doc_meta, markdown=markdown, raw_bytes=None, raw_ext="md")

    def parse_url(self, url: str):
        parsed = parse_source_url(url)
        if not parsed or parsed.get("provider") != "feishu":
            return None
        return "", {"kind": parsed.get("kind"), "token": parsed.get("token"), "url": url}
