import json
import logging
import time

from . import config, db
from .text import blob_to_vector, cosine

logger = logging.getLogger(__name__)


def _eligible_rows(doc_ids=None, kb_ids=None):
    where = ["c.enabled = 1", "d.status = 'ready'"]
    params = []
    if doc_ids:
        where.append("c.doc_id IN (" + ",".join("?" for _ in doc_ids) + ")")
        params.extend(doc_ids)
    if kb_ids:
        where.append("d.kb_id IN (" + ",".join("?" for _ in kb_ids) + ")")
        params.extend(kb_ids)
    return db.query(
        "SELECT c.id, c.doc_id, COALESCE(d.kb_id,'kb_default') AS kb_id, c.vector FROM chunks c "
        "JOIN documents d ON d.id = c.doc_id WHERE " + " AND ".join(where),
        params,
    )


class SqliteVectorStore:
    backend = "sqlite"
    name = "本地向量索引"
    service_id = "vector"

    def __init__(self, provider):
        self.provider = provider

    @property
    def dim(self):
        return self.provider.dim

    def search(self, query_vector, top_k=None, doc_ids=None, kb_ids=None):
        rows = _eligible_rows(doc_ids, kb_ids)
        scored = []
        for row in rows:
            vec = blob_to_vector(row.get("vector"))
            scored.append((row["id"], cosine(query_vector, vec)))
        scored.sort(key=lambda x: -x[1])
        return scored[:top_k] if top_k else scored

    def upsert(self, items):
        return None

    def delete(self, ids):
        return None

    def delete_doc(self, doc_id):
        return None

    def rebuild_doc(self, doc_id):
        return None

    def ensure_synced(self):
        return None

    def rebuild_all(self):
        return None

    def stats(self):
        return {"id": self.service_id, "name": self.name, "ok": True, "meta": f"{self.dim} 维 · 余弦"}


class MilvusVectorStore:
    backend = "milvus"
    name = "Milvus"
    service_id = "milvus"

    def __init__(self, provider):
        from pymilvus import DataType, MilvusClient

        self.provider = provider
        self.dim = provider.dim
        self.collection = config.MILVUS_COLLECTION
        kwargs = {"uri": config.MILVUS_URI}
        if config.MILVUS_TOKEN:
            kwargs["token"] = config.MILVUS_TOKEN
        self.client = MilvusClient(**kwargs)
        self._DataType = DataType
        self._ensure_collection()

    def _describe(self):
        try:
            return self.client.describe_collection(self.collection)
        except Exception:
            return None

    def _existing_dim(self):
        if not self.client.has_collection(self.collection):
            return None
        info = self._describe() or {}
        for f in info.get("fields", []):
            if f.get("name") == "vector":
                params = f.get("params") or {}
                return int(params.get("dim") or 0)
        return None

    def _has_kb_field(self):
        info = self._describe() or {}
        return any(f.get("name") == "kb_id" for f in info.get("fields", []))

    def _load_collection(self):
        try:
            self.client.load_collection(collection_name=self.collection)
        except Exception as exc:
            logger.debug("milvus load_collection: %s", exc)

    def _ensure_collection(self):
        existing_dim = self._existing_dim()
        if self.client.has_collection(self.collection) and (existing_dim != self.dim or not self._has_kb_field()):
            logger.info("Milvus collection schema/dim changed, recreating (dim=%s kb_field=%s)", existing_dim, self._has_kb_field())
            self.client.drop_collection(self.collection)
            existing_dim = None
        if existing_dim is not None:
            self._load_collection()
            return
        from pymilvus import MilvusClient as _MC
        schema = _MC.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field(field_name="id", datatype=self._DataType.VARCHAR, is_primary=True, max_length=64)
        schema.add_field(field_name="doc_id", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="kb_id", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="enabled", datatype=self._DataType.BOOL)
        schema.add_field(field_name="vector", datatype=self._DataType.FLOAT_VECTOR, dim=self.dim)
        index_params = self.client.prepare_index_params()
        index_params.add_index(field_name="vector", index_type="AUTOINDEX", metric_type="COSINE")
        self.client.create_collection(collection_name=self.collection, schema=schema, index_params=index_params)
        self._load_collection()

    def count(self):
        try:
            stats = self.client.get_collection_stats(self.collection)
            if isinstance(stats, dict) and "row_count" in stats:
                return int(stats["row_count"])
        except Exception:
            pass
        return 0

    def upsert(self, items):
        if not items:
            return
        data = []
        for item in items:
            # (id, doc_id, kb_id, vector, enabled)
            if len(item) == 5:
                cid, doc_id, kb_id, vec, enabled = item
            else:  # backwards compatible 4-tuple
                cid, doc_id, vec, enabled = item
                kb_id = "kb_default"
            data.append({
                "id": cid, "doc_id": doc_id, "kb_id": kb_id or "kb_default",
                "enabled": bool(enabled), "vector": vec,
            })
        for i in range(0, len(data), 200):
            self.client.upsert(collection_name=self.collection, data=data[i:i + 200])

    def delete(self, ids):
        if not ids:
            return
        try:
            self.client.delete(collection_name=self.collection, ids=list(ids))
        except Exception as exc:
            logger.warning("milvus delete failed: %s", exc)

    def delete_doc(self, doc_id):
        try:
            safe = str(doc_id).replace('"', '')
            self.client.delete(collection_name=self.collection, filter=f'doc_id == "{safe}"')
        except Exception as exc:
            logger.warning("milvus delete_doc failed: %s", exc)

    def _doc_rows(self, doc_id=None):
        where = ["1 = 1"]
        params = []
        if doc_id:
            where.append("c.doc_id = ?")
            params.append(doc_id)
        rows = db.query(
            """SELECT c.id, c.doc_id, COALESCE(d.kb_id,'kb_default') AS kb_id, c.vector, c.enabled
               FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE """ + " AND ".join(where),
            params,
        )
        out = []
        for row in rows:
            vec = blob_to_vector(row.get("vector"))
            if len(vec) == self.dim:
                out.append((row["id"], row["doc_id"], row["kb_id"], vec, bool(row["enabled"])))
        return out

    def rebuild_all(self):
        if self.client.has_collection(self.collection):
            self.client.drop_collection(self.collection)
        self._ensure_collection()
        self.upsert(self._doc_rows())
        self._load_collection()
        logger.info("Milvus rebuilt: %s chunks", len(self._doc_rows()))

    def rebuild_doc(self, doc_id):
        self.delete_doc(doc_id)
        self.upsert(self._doc_rows(doc_id))

    def _existing_meta(self):
        try:
            rows = self.client.query(self.collection, filter="id != ''", output_fields=["id", "doc_id", "kb_id", "enabled"])
            return {str(r.get("id")): r for r in rows}
        except Exception:
            return None

    def ensure_synced(self):
        rows = self._doc_rows()
        expected = {r[0]: r for r in rows}
        existing = self._existing_meta()
        if existing is None:
            self.rebuild_all()
            return
        extra = [cid for cid in existing if cid not in expected]
        if extra:
            self.delete(extra)
        missing = []
        for cid, row in expected.items():
            old = existing.get(cid)
            if not old or bool(old.get("enabled")) != row[4] or (old.get("kb_id") or "") != (row[2] or ""):
                missing.append(row)
        if missing:
            self.upsert(missing)
        self._load_collection()

    def search(self, query_vector, top_k=None, doc_ids=None, kb_ids=None):
        limit = int(top_k or max(50, self.count()))
        filters = ["enabled == true"]
        if doc_ids:
            filters.append("doc_id in [" + ", ".join(json.dumps(str(x)) for x in doc_ids) + "]")
        if kb_ids:
            filters.append("kb_id in [" + ", ".join(json.dumps(str(x)) for x in kb_ids) + "]")
        expr = " and ".join(filters)

        def do_search():
            return self.client.search(
                collection_name=self.collection,
                data=[query_vector],
                anns_field="vector",
                limit=limit,
                filter=expr,
                output_fields=["id"],
                search_params={"metric_type": "COSINE"},
            )

        try:
            res = do_search()
        except Exception as exc:
            msg = str(exc).lower()
            if "released" in msg or "load()" in msg:
                self._load_collection()
                try:
                    res = do_search()
                except Exception as retry_exc:
                    logger.warning("milvus search retry failed: %s", retry_exc)
                    return []
            else:
                logger.warning("milvus search failed: %s", exc)
                return []
        hits = res[0] if res else []
        out = []
        for h in hits:
            if isinstance(h, dict):
                cid = h.get("id") or (h.get("entity") or {}).get("id")
                dist = h.get("distance", 0.0)
            else:
                cid = getattr(h, "id", None)
                dist = getattr(h, "distance", 0.0)
            if cid:
                out.append((str(cid), float(dist)))
        return out

    def stats(self):
        return {
            "id": self.service_id,
            "name": self.name,
            "ok": True,
            "meta": f"{self.collection} · {self.dim}d · {self.count()} 向量",
        }


def create_vector_store(provider, dim_override=None):
    if config.VECTOR_BACKEND == "sqlite":
        return SqliteVectorStore(provider)
    try:
        if dim_override is not None:
            provider._dim = dim_override
        store = MilvusVectorStore(provider)
        logger.info("vector store: Milvus (%s)", config.MILVUS_URI)
        return store
    except Exception as exc:
        msg = str(exc)
        locked = ("lock" in msg.lower()) or ("another process" in msg.lower())
        if locked:
            logger.error(
                "Milvus Lite 数据目录被其它进程占用（单进程文件锁）。"
                "请停止占用进程，或改用远程 Milvus（MILVUS_URI=http://host:19530）/ VECTOR_BACKEND=sqlite。原始错误: %s", msg)
            if config.VECTOR_BACKEND == "milvus":
                raise RuntimeError(f"Milvus Lite 被其它进程占用，无法启动: {msg}") from exc
        else:
            logger.warning("Milvus unavailable (%s), falling back to SQLite vectors", exc)
        return SqliteVectorStore(provider)
