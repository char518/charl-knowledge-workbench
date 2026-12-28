"""对象存储抽象层（本地磁盘 / S3 / MinIO / 阿里云 OSS）。

Key 规范：
- 新租户路径：`tenants/{tenant_id}/uploads/{filename}`
- LocalStorage 读取时自动兼容历史扁平路径 `{UPLOAD_DIR}/{filename}`。
"""
import logging
import shutil
from pathlib import Path
from typing import Optional

from . import config, tenant

logger = logging.getLogger("ragagent.storage")


def build_key(filename: str, tenant_id: Optional[str] = None) -> str:
    tid = tenant_id or tenant.current_tenant_id()
    safe_name = Path(str(filename or "file")).name
    return f"tenants/{tid}/uploads/{safe_name}"


class LocalStorage:
    backend = "local"

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root or config.UPLOAD_DIR).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if not str(target).startswith(str(self.root)):
            raise ValueError("invalid storage key")
        return target

    def save_bytes(self, key: str, data: bytes, content_type: str = "") -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def save_path(self, key: str, src_path: Path, content_type: str = "") -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_path), str(path))
        return key

    def local_path(self, key: str) -> Optional[Path]:
        path = self._resolve(key)
        if path.exists():
            return path
        legacy = self.root / Path(key).name
        if legacy.exists():
            return legacy
        return None

    def read_bytes(self, key: str) -> bytes:
        path = self._resolve(key)
        if not path.exists():
            # 兼容历史扁平路径 uploads/<doc_id>.<ext>
            legacy = self.root / Path(key).name
            if legacy.exists():
                return legacy.read_bytes()
            raise FileNotFoundError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        if self._resolve(key).exists():
            return True
        return (self.root / Path(key).name).exists()

    def delete(self, key: str) -> bool:
        removed = False
        for candidate in (self._resolve(key), self.root / Path(key).name):
            if candidate.exists() and candidate.is_file():
                candidate.unlink()
                removed = True
        return removed

    def presign_url(self, key: str, expires_s: int = 300) -> Optional[str]:
        return None


class S3Storage:
    backend = "s3"

    def __init__(self, client=None):
        self.bucket = getattr(config, "S3_BUCKET", "")
        self.region = getattr(config, "S3_REGION", "us-east-1")
        self.endpoint = getattr(config, "S3_ENDPOINT", "") or None
        self._client = client

    def _s3(self):
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError(
                "STORAGE_BACKEND=s3 需要 boto3，请执行：pip install -r backend/requirements-saas.txt"
            ) from exc
        kwargs = {"region_name": self.region}
        if self.endpoint:
            kwargs["endpoint_url"] = self.endpoint
        ak = getattr(config, "S3_ACCESS_KEY", "")
        sk = getattr(config, "S3_SECRET_KEY", "")
        if ak and sk:
            kwargs["aws_access_key_id"] = ak
            kwargs["aws_secret_access_key"] = sk
        self._client = boto3.client("s3", **kwargs)
        return self._client

    def save_bytes(self, key: str, data: bytes, content_type: str = "") -> str:
        extra = {"ContentType": content_type} if content_type else {}
        self._s3().put_object(Bucket=self.bucket, Key=key, Body=data, **extra)
        return key

    def save_path(self, key: str, src_path: Path, content_type: str = "") -> str:
        extra = {"ExtraArgs": {"ContentType": content_type}} if content_type else {}
        self._s3().upload_file(str(src_path), self.bucket, key, **extra)
        Path(src_path).unlink(missing_ok=True)
        return key

    def local_path(self, key: str) -> Optional[Path]:
        return None

    def read_bytes(self, key: str) -> bytes:
        resp = self._s3().get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self._s3().head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def delete(self, key: str) -> bool:
        self._s3().delete_object(Bucket=self.bucket, Key=key)
        return True

    def presign_url(self, key: str, expires_s: int = 300) -> Optional[str]:
        return self._s3().generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=int(expires_s),
        )


_storage_instance = None


def get_storage():
    global _storage_instance
    if _storage_instance is not None:
        return _storage_instance
    mode = (getattr(config, "STORAGE_BACKEND", "local") or "local").lower()
    if mode == "s3":
        _storage_instance = S3Storage()
    else:
        _storage_instance = LocalStorage()
    return _storage_instance


def reset_storage_cache():
    global _storage_instance
    _storage_instance = None
