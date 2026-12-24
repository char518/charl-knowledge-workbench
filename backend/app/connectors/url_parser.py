import re
import urllib.parse


def parse_source_url(url: str):
    """Return a normalized dict describing a Yuque / Feishu / Tencent Docs URL."""
    try:
        u = urllib.parse.urlparse((url or "").strip())
    except Exception:
        return None
    host = (u.hostname or "").lower()
    path = [p for p in u.path.split("/") if p]
    if not host or not path:
        return None

    if host.endswith("yuque.com"):
        # https://www.yuque.com/{namespace}/{repo}/{slug}
        if len(path) >= 3:
            return {"provider": "yuque", "host": host, "namespace": path[0], "repo": path[1], "slug": path[2], "space_id": f"{path[0]}/{path[1]}", "url": url}
        if len(path) == 2:
            return {"provider": "yuque", "host": host, "namespace": path[0], "repo": path[1], "slug": "", "space_id": f"{path[0]}/{path[1]}", "url": url}
        return None

    if host.endswith("feishu.cn") or host.endswith("larksuite.com"):
        # https://xxx.feishu.cn/wiki/{node_token} | /docx/{doc_id} | /sheets/{token} | /base/{token}
        if len(path) >= 2 and path[0] in ("wiki", "docx", "docs", "sheets", "base", "file"):
            kind = {"docs": "docx", "sheets": "sheet", "base": "bitable"}.get(path[0], path[0])
            return {"provider": "feishu", "host": host, "kind": kind, "token": path[1], "url": url}
        return None

    if host.endswith("docs.qq.com") or host.endswith("doc.qq.com"):
        # https://docs.qq.com/doc/{id} | /sheet/{id} | /slide/{id}
        if len(path) >= 2 and path[0] in ("doc", "sheet", "slide", "pdf", "form"):
            return {"provider": "tencent_docs", "host": host, "doc_type": path[0], "doc_id": path[1], "url": url}
        return None
    return None
