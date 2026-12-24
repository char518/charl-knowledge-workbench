import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import auth, model_config, ratelimit

logger = logging.getLogger("ragagent.model_config")
router = APIRouter(prefix="/api/model-config", tags=["model-config"])


class ModelConfigPayload(BaseModel):
    llm: dict[str, Any] | None = None
    embedding: dict[str, Any] | None = None
    reranker: dict[str, Any] | None = None


class ModelTestPayload(BaseModel):
    target: str
    overrides: dict[str, Any] = Field(default_factory=dict)


def _state():
    return {
        "settings": model_config.public_settings(),
        "runtime": model_config.runtime_info(),
        "rebuild": model_config.get_rebuild_state(),
        "savedAt": model_config.saved_at(),
        "audit": model_config.config_audit(10),
    }


@router.get("")
def get_model_config(user: dict = Depends(auth.require_admin)):
    return _state()


@router.put("")
def update_model_config(body: ModelConfigPayload, user: dict = Depends(auth.require_admin)):
    payload = body.model_dump(exclude_none=True)
    current = model_config.get_effective_settings()
    merged = model_config.merge_payload(payload)
    changed = model_config.embedding_changed(current, merged)
    try:
        model_config.save_settings(merged, actor=user.get("username") or user.get("id") or "")
    except Exception as exc:
        raise HTTPException(400, f"保存模型配置失败: {exc}")
    started = model_config.start_embedding_rebuild() if changed else False
    logger.info(
        "model config saved: llm_mode=%s llm_model=%s embedding=%s/%s reranker=%s rebuild=%s",
        model_config.runtime_info().get("enabledMode"), model_config.runtime_info().get("llmModel") or "-",
        model_config.runtime_info().get("embeddingProvider"), model_config.runtime_info().get("embeddingModel"),
        model_config.runtime_info().get("rerankerProvider"), started,
    )
    return {**_state(), "embeddingRebuildStarted": started}


@router.post("/test")
def test_model_config(body: ModelTestPayload, user: dict = Depends(auth.require_admin)):
    ratelimit.check(f"modeltest:{user['id']}", ratelimit.TEST_RATE, ratelimit.TEST_WINDOW, "连接测试")
    target = (body.target or "").strip().lower()
    if target not in ("llm", "embedding", "reranker"):
        raise HTTPException(400, "不支持的测试目标")
    return model_config.test_target(target, body.overrides or {})
