import json
import logging
import re
import urllib.parse

import httpx

from .base import BaseConnector, RemoteDocMeta, RemoteDocument, RemoteSpace
from .url_parser import parse_source_url

logger = logging.getLogger("ragagent.connector.tencent_docs")


class TencentDocsConnector(BaseConnector):
    provider = "tencent_docs"

    def __init__(self, credentials: dict, config: dict | None = None):
        super().__init__(credentials, config)
        self.client_id = self.credentials.get("client_id") or ""
        self.client_secret = self.credentials.get("client_secret") or ""
        self.access_token = self.credentials.get("access_token") or ""
        self.refresh_token = self.credentials.get("refresh_token") or ""
        self.cookie = self.credentials.get("cookie") or ""
        self.api_base = (self.credentials.get("api_base") or "https://docs.qq.com/openapi").rstrip("/")
        self.web_base = (self.credentials.get("web_base") or "https://docs.qq.com").rstrip("/")
        self.client = httpx.Client(timeout=30, follow_redirects=True)

    def _headers(self):
        h = {"Accept": "application/json"}
        if self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        if self.cookie:
            h["Cookie"] = self.cookie
        return h

    def oauth_authorize_url(self, redirect_uri: str, state: str = ""):
        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "doc.read sheet.read",
            "state": state,
        }
        return "https://docs.qq.com/oauth/v2/authorize?" + urllib.parse.urlencode(params)

    def exchange_code(self, code: str, redirect_uri: str):
        resp = self.client.post(
            "https://docs.qq.com/oauth/v2/token",
            data={
                "client_id": self.client_id, "client_secret": self.client_secret,
                "code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return {
            "access_token": data.get("access_token") or data.get("accessToken"),
            "refresh_token": data.get("refresh_token") or data.get("refreshToken"),
            "expires_in": data.get("expires_in") or data.get("expiresIn"),
        }

    def refresh_access_token(self):
        if not self.refresh_token:
            return None
        resp = self.client.post(
            "https://docs.qq.com/oauth/v2/token",
            data={
                "client_id": self.client_id, "client_secret": self.client_secret,
                "refresh_token": self.refresh_token, "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        self.access_token = data.get("access_token") or data.get("accessToken") or self.access_token
        self.refresh_token = data.get("refresh_token") or data.get("refreshToken") or self.refresh_token
        return {"access_token": self.access_token, "refresh_token": self.refresh_token}

    def test_connection(self):
        if not self.access_token and not self.cookie:
            return {"ok": False, "error": "未配置 access_token 或企业登录态 Cookie"}
        if self.access_token:
            try:
                resp = self.client.get(self.api_base + "/v1/user/info", headers=self._headers())
                if resp.status_code < 400:
                    return {"ok": True, "message": "连接成功"}
                return {"ok": False, "error": f"API 返回 {resp.status_code}: {resp.text[:160]}"}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": True, "message": "Cookie 模式（导出时校验）"}

    def list_spaces(self):
        return [RemoteSpace(space_id="root", name="腾讯文档", description="腾讯文档根目录")]

    def list_documents(self, space_id: str, config: dict | None = None):
        cfg = config or self.config or {}
        folder_id = cfg.get("folder_id") or cfg.get("space_id") or space_id or "root"
        if not self.access_token:
            return []
        resp = self.client.get(self.api_base + "/v1/files", params={"folder_id": folder_id, "page_size": 100}, headers=self._headers())
        if resp.status_code >= 400:
            raise RuntimeError(f"腾讯文档列表失败 {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        items = data.get("data", {}).get("items") or data.get("items") or []
        out = []
        for item in items:
            doc_id = item.get("id") or item.get("doc_id") or item.get("file_id")
            doc_type = item.get("type") or item.get("doc_type") or "doc"
            title = item.get("title") or item.get("name") or doc_id
            out.append(RemoteDocMeta(
                external_id=str(doc_id), title=title,
                url=f"{self.web_base}/{doc_type}/{doc_id}",
                updated_at=str(item.get("updated_at") or item.get("mtime") or ""),
                version=str(item.get("version") or item.get("updated_at") or ""),
                parent_path="", doc_type=doc_type, space_id=space_id,
            ))
        return out

    def _export_document(self, doc_id: str, doc_type: str, cfg: dict):
        template = cfg.get("export_url_template")
        if template:
            url = template.format(doc_id=doc_id, doc_type=doc_type)
        elif self.access_token:
            url = f"{self.api_base}/v1/export?doc_id={urllib.parse.quote(doc_id)}&type={'xlsx' if doc_type == 'sheet' else 'docx'}"
        else:
            return None
        try:
            resp = self.client.get(url, headers={**self._headers(), "Accept": "*/*"})
            if resp.status_code >= 400 or not resp.content:
                return None
            ct = resp.headers.get("content-type", "")
            if "wordprocessingml" in ct or (resp.content[:2] == b"PK" and doc_type != "sheet"):
                return {"raw_bytes": resp.content, "raw_ext": "docx"}
            if "spreadsheet" in ct or (resp.content[:2] == b"PK" and doc_type == "sheet"):
                return {"raw_bytes": resp.content, "raw_ext": "xlsx"}
            if "json" in ct:
                data = resp.json()
                export_url = (data.get("data") or {}).get("export_url") or data.get("export_url")
                if export_url:
                    rr = self.client.get(export_url, headers=self._headers())
                    rr.raise_for_status()
                    return {"raw_bytes": rr.content, "raw_ext": "xlsx" if doc_type == "sheet" else "docx"}
        except Exception as exc:
            logger.warning("tencent export failed: %s", exc)
        return None

    def _fetch_html_text(self, url: str):
        resp = self.client.get(url, headers=self._headers())
        if resp.status_code in (401, 403):
            raise RuntimeError("腾讯文档未授权或登录态已失效 (401/403)，请重新授权")
        if resp.status_code >= 400:
            raise RuntimeError(f"腾讯文档读取失败 {resp.status_code}")
        html = resp.text
        if re.search(r"(登录|扫码登录|账号登录|login)", html[:4000], re.I) and "docs.qq.com" in url:
            if not self.access_token and not self.cookie:
                raise RuntimeError("腾讯文档需要授权登录态 (401)")
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            text = soup.get_text("\n")
        except Exception:
            text = re.sub(r"<[^>]+>", "\n", html)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    def fetch_document(self, external_id: str, meta: RemoteDocMeta | None = None):
        cfg = self.config or {}
        doc_id = meta.external_id if meta else str(external_id)
        doc_type = (meta.doc_type if meta else "") or cfg.get("doc_type") or "doc"
        exported = self._export_document(doc_id, doc_type, cfg)
        if exported:
            m = meta or RemoteDocMeta(external_id=doc_id, title=doc_id, url=f"{self.web_base}/{doc_type}/{doc_id}", doc_type=doc_type)
            return RemoteDocument(meta=m, markdown="", raw_bytes=exported["raw_bytes"], raw_ext=exported["raw_ext"])
        url = (meta.url if meta and meta.url else f"{self.web_base}/{doc_type}/{doc_id}")
        text = self._fetch_html_text(url)
        m = meta or RemoteDocMeta(external_id=doc_id, title=doc_id, url=url, doc_type=doc_type)
        return RemoteDocument(meta=m, markdown=text, raw_bytes=None, raw_ext="md")

    def parse_url(self, url: str):
        parsed = parse_source_url(url)
        if not parsed or parsed.get("provider") != "tencent_docs":
            return None
        return "root", {"doc_id": parsed.get("doc_id"), "doc_type": parsed.get("doc_type"), "url": url}
