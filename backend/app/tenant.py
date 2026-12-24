"""多租户请求级上下文（ContextVar，线程与 asyncio 任务隔离）。"""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

DEFAULT_TENANT_ID = "tnt_default"

_current_tenant: ContextVar[str] = ContextVar("current_tenant_id", default=DEFAULT_TENANT_ID)
_system_mode: ContextVar[bool] = ContextVar("tenant_system_mode", default=False)


def current_tenant_id() -> str:
    return _current_tenant.get() or DEFAULT_TENANT_ID


def is_system_scope() -> bool:
    return bool(_system_mode.get())


@contextmanager
def tenant_scope(tenant_id: Optional[str]):
    """在当前请求/任务内绑定租户上下文，退出时自动恢复原上下文。"""
    tid = (tenant_id or DEFAULT_TENANT_ID).strip() or DEFAULT_TENANT_ID
    tok_t = _current_tenant.set(tid)
    tok_s = _system_mode.set(False)
    try:
        yield tid
    finally:
        _current_tenant.reset(tok_t)
        _system_mode.reset(tok_s)


@contextmanager
def system_scope():
    """显式进入平台级系统上下文（仅用于迁移、调度枚举、跨租户运维脚本）。"""
    tok = _system_mode.set(True)
    try:
        yield
    finally:
        _system_mode.reset(tok)
