"""一致性备份：SQLite 在线 backup + uploads 打包（R-31）。

用法: backend/.venv/bin/python scripts/backup.py /path/to/backup-dir
注意: Milvus Lite 文件不建议热拷贝；请先停服务，或改用远程 Milvus 自带快照。
"""
import shutil
import sqlite3
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import config  # noqa: E402


def main(dest: str):
    out = Path(dest).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = out / f"rag-backup-{stamp}"
    target.mkdir()
    src = sqlite3.connect(str(config.DB_PATH))
    dst = sqlite3.connect(str(target / "rag.db"))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    if config.UPLOAD_DIR.exists():
        with tarfile.open(target / "uploads.tar.gz", "w:gz") as tar:
            tar.add(config.UPLOAD_DIR, arcname="uploads")
    milvus = Path(config.MILVUS_URI)
    note = "milvus: 远程服务请使用其快照能力"
    if milvus.exists() and not config.MILVUS_URI.startswith("http"):
        note = "milvus: 检测到 Lite 文件；本备份未拷贝（热拷贝不安全），请停服务后手工复制 " + str(milvus)
    (target / "README.txt").write_text(
        f"backup at {stamp}\nrestore: 停服务 → 还原 rag.db 与 uploads/ → 启动（会自动校验向量签名）\n{note}\n",
        encoding="utf-8",
    )
    print("backup done:", target)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "./backups")
