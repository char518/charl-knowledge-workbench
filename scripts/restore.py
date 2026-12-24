"""从备份恢复（R-48）。请先停止服务！

用法: backend/.venv/bin/python scripts/restore.py <backup-dir> [--force]
恢复 rag.db 与 uploads/；向量副本会在启动时按 embedding_signature 自动校验/重建。
"""
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import config  # noqa: E402


def main(src: str, force: bool = False):
    backup = Path(src).resolve()
    db_src = backup / "rag.db"
    if not db_src.exists():
        raise SystemExit(f"备份目录缺少 rag.db: {backup}")
    if config.DB_PATH.exists() and not force:
        raise SystemExit("目标数据库已存在：确认停服务后加 --force 覆盖（会先自动留存 .pre-restore 副本）")
    if config.DB_PATH.exists():
        shutil.copy2(config.DB_PATH, str(config.DB_PATH) + ".pre-restore")
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_src, config.DB_PATH)
    tar = backup / "uploads.tar.gz"
    if tar.exists():
        if config.UPLOAD_DIR.exists():
            shutil.rmtree(config.UPLOAD_DIR)
        config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tar, "r:gz") as t:
            t.extractall(config.UPLOAD_DIR.parent, filter="data")
    print("restore done →", config.DB_PATH)
    print("下一步：启动服务；如更换过 Embedding 配置，启动会自动重算向量。")


if __name__ == "__main__":
    main(sys.argv[1], "--force" in sys.argv)
