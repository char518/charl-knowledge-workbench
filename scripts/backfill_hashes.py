"""为历史文档补算 content_hash（上传去重依赖，R-45）。"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import config, db  # noqa: E402


def main():
    rows = db.query("SELECT id, path FROM documents WHERE COALESCE(content_hash,'') = ''")
    n = 0
    for r in rows:
        p = config.UPLOAD_DIR / (r["path"] or "")
        if not p.exists():
            continue
        db.execute("UPDATE documents SET content_hash=? WHERE id=?", (hashlib.sha256(p.read_bytes()).hexdigest(), r["id"]))
        n += 1
    print(f"backfilled {n}/{len(rows)} documents")


if __name__ == "__main__":
    main()
