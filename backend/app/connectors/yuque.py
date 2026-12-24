import logging
import os
import re
import tempfile
import urllib.parse

import httpx

from .base import BaseConnector, RemoteDocMeta, RemoteDocument, RemoteSpace
from .url_parser import parse_source_url

logger = logging.getLogger("ragagent.connector.yuque")


class YuqueConnector(BaseConnector):
    provider = "yuque"

    def __init__(self, credentials: dict, config: dict | None = None):
        super().__init__(credentials, config)
        self.base_url = (self.credentials.get("base_url") or "https://www.yuque.com/api/v2").rstrip("/")
        self.token = self.credentials.get("token") or ""
        self.headers = {"X-Auth-Token": self.token, "Accept": "application/json"}
        self.client = httpx.Client(headers=self.headers, timeout=25)

    def _get(self, path: str, params=None):
        resp = self.client.get(self.base_url + path, params=params or {})
        if resp.status_code >= 400:
            raise RuntimeError(f"语雀 API 错误 {resp.status_code}: {resp.text[:200]}")
        ct = resp.headers.get("content-type", "")
        if "json" in ct:
            return resp.json()
        return resp.text

    def test_connection(self):
        try:
            data = self._get("/user")
            user = data.get("data") or data
            return {"ok": True, "user": user.get("login") or user.get("name"), "message": "连接成功"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def list_spaces(self):
        data = self._get("/user")
        user = data.get("data") or {}
        login = user.get("login")
        if not login:
            return []
        repos = []
        try:
            r = self._get(f"/users/{login}/repos", {"limit": 100})
            repos.extend(r.get("data") or [])
        except Exception:
            pass
        try:
            g = self._get(f"/users/{login}/groups", {"limit": 100})
            for group in (g.get("data") or [])[:20]:
                glogin = group.get("login")
                if not glogin:
                    continue
                try:
                    gr = self._get(f"/groups/{glogin}/repos", {"limit": 100})
                    repos.extend(gr.get("data") or [])
                except Exception:
                    pass
        except Exception:
            pass
        out = []
        seen = set()
        for r in repos:
            ns = r.get("namespace") or f"{login}/{r.get('slug') or r.get('id')}"
            if ns in seen:
                continue
            seen.add(ns)
            out.append(RemoteSpace(
                space_id=ns,
                name=r.get("name") or ns,
                description=r.get("description") or "",
                url=f"https://www.yuque.com/{ns}",
            ))
        return out

    def list_documents(self, space_id: str, config: dict | None = None):
        cfg = config or self.config or {}
        space_id = space_id or cfg.get("space_id") or cfg.get("repo_slug")
        docs = []
        try:
            toc = self._get(f"/repos/{space_id}/toc")
            nodes = toc.get("data") or []
            parents = {}
            for n in nodes:
                node_id = n.get("uuid") or n.get("id") or n.get("url")
                parent_uuid = n.get("parent_uuid") or n.get("parent_id")
                slug = n.get("slug") or (str(n.get("url") or "").rstrip("/").split("/")[-1])
                title = n.get("title") or slug
                path_parts = []
                cur = n
                guard = 0
                while cur and guard < 30:
                    path_parts.append(cur.get("title") or "")
                    pu = cur.get("parent_uuid") or cur.get("parent_id")
                    cur = next((x for x in nodes if (x.get("uuid") or x.get("id")) == pu), None) if pu else None
                    guard += 1
                parent_path = " / ".join(reversed([p for p in path_parts[:-1] if p]))
                docs.append(RemoteDocMeta(
                    external_id=slug,
                    title=title,
                    url=f"https://www.yuque.com/{space_id}/{slug}",
                    updated_at=str(n.get("updated_at") or ""),
                    version=str(n.get("content_updated_at") or n.get("updated_at") or ""),
                    parent_path=parent_path,
                    doc_type="doc",
                    space_id=space_id,
                ))
        except Exception as exc:
            logger.warning("yuque toc failed: %s", exc)
        if not docs:
            data = self._get(f"/repos/{space_id}/docs", {"limit": 100})
            for d in data.get("data") or []:
                slug = d.get("slug") or str(d.get("id"))
                docs.append(RemoteDocMeta(
                    external_id=slug,
                    title=d.get("title") or slug,
                    url=f"https://www.yuque.com/{space_id}/{slug}",
                    updated_at=str(d.get("updated_at") or ""),
                    version=str(d.get("content_updated_at") or d.get("updated_at") or ""),
                    space_id=space_id,
                ))
        return docs

    def _process_images(self, markdown: str, cfg: dict) -> str:
        if not cfg.get("ocr_images", True):
            return markdown
        from .. import ingest

        def repl(m):
            title, url = m.group(1), m.group(2)
            try:
                resp = self.client.get(url, timeout=25)
                if resp.status_code >= 400 or not resp.content:
                    return m.group(0)
                ext = os.path.splitext(urllib.parse.urlparse(url).path)[1] or ".png"
                with tempfile.NamedTemporaryFile(suffix=ext, delete=False, dir=str(ingest.config.DATA_DIR)) as tmp:
                    tmp.write(resp.content)
                    tmp_path = tmp.name
                try:
                    text = ingest.ocr_image_file(tmp_path)
                finally:
                    try:
                        os.unlink(tmp_path)
                    except Exception:
                        pass
                if text and text.strip():
                    return m.group(0) + "\n\n[图片识别文字：" + re.sub(r"\s+", " ", text).strip()[:1200] + "]"
            except Exception as exc:
                logger.warning("yuque image OCR failed: %s", exc)
            return m.group(0)

        return re.sub(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)", repl, markdown)

    def _clean_markdown(self, raw: str) -> str:
        from .. import ingest

        text = str(raw or "")
        text = re.sub(r"<!--\s*lake[\s\S]*?-->", "", text, flags=re.I)
        text = re.sub(r"<a\s+name=[\"'][^\"']*[\"'][^>]*>\s*</a>", "", text, flags=re.I)
        text = re.sub(r"^:::(info|warning|tip|danger)\s*", "> ", text, flags=re.M)
        text = re.sub(r"^:::\s*$", "", text, flags=re.M)
        if "<table" in text.lower():
            text = ingest.html_tables_to_markdown(text)
        return text.replace("\r\n", "\n").strip()

    def fetch_document(self, external_id: str, meta: RemoteDocMeta | None = None):
        space_id = (meta.space_id if meta else "") or self.config.get("space_id") or self.config.get("repo_slug")
        if not space_id:
            raise RuntimeError("语雀连接器缺少 space_id / repo_slug")
        if str(external_id).startswith("http"):
            parsed = parse_source_url(external_id)
            if parsed:
                space_id = parsed.get("space_id") or space_id
                external_id = parsed.get("slug") or external_id
        data = self._get(f"/repos/{space_id}/docs/{external_id}", {"raw": 1})
        doc = data.get("data") if isinstance(data, dict) else {}
        if not doc:
            raise RuntimeError("语雀文档不存在或无权访问")
        raw = doc.get("body") or doc.get("body_markdown") or doc.get("body_html") or ""
        markdown = self._clean_markdown(raw)
        markdown = self._process_images(markdown, self.config or {})
        doc_meta = meta or RemoteDocMeta(
            external_id=external_id,
            title=doc.get("title") or external_id,
            url=f"https://www.yuque.com/{space_id}/{external_id}",
            updated_at=str(doc.get("updated_at") or ""),
            version=str(doc.get("content_updated_at") or doc.get("updated_at") or ""),
            space_id=space_id,
        )
        return RemoteDocument(meta=doc_meta, markdown=markdown, raw_bytes=None, raw_ext="md")

    def parse_url(self, url: str):
        parsed = parse_source_url(url)
        if not parsed or parsed.get("provider") != "yuque":
            return None
        return parsed.get("space_id") or "", {"slug": parsed.get("slug"), "url": url}
