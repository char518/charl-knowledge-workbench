"""运维命令：全量重建 FTS5 索引（python -m app.rebuild_fts）。"""
from . import db

if __name__ == "__main__":
    db.rebuild_fts()
    print("fts_available =", db.fts_available())
