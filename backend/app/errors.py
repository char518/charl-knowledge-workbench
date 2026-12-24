"""错误信息脱敏（P0-4）：返回给前端的错误必须是可读中文提示，不能泄漏服务器绝对路径或底层栈信息。

原始异常仍由调用方写入服务端日志；这里只负责把异常对象转换为面向用户的话术。
"""
import re

# 绝对路径：/private/tmp/... 或 C:\Users\...
_ABS_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/)[^\s'\"，。,；;）)】\]]+")
_CN_RE = re.compile(r"[\u4e00-\u9fff]")

GENERIC_FALLBACK = "文档处理失败，请检查文件格式后重试"


def _is_pdf_error(raw: str, exc_name: str) -> bool:
    low = raw.lower()
    if any(k in low for k in ("failed to open file", "cannot open broken document", "no objects found",
                              "cannot open", "syntax error", "not a pdf", "no pdf header")):
        return "pdf" in low or "mupdf" in exc_name or "fitz" in exc_name
    return False


def public_error_message(exc, fallback: str = GENERIC_FALLBACK) -> str:
    """把解析/入库异常转换为面向用户的中文提示。

    规则：
    1. 已知解析器异常 → 明确的人话提示（如 PDF 损坏）；
    2. 已经是中文业务提示且不含绝对路径 → 原样保留（如「不支持的文件类型: .exe」）；
    3. 其余（英文技术栈、含绝对路径）→ 脱敏后回退为通用提示，原始细节只进服务端日志。
    """
    raw = str(exc or "").strip()
    low = raw.lower()
    exc_name = type(exc).__name__.lower()

    if _is_pdf_error(raw, exc_name) or (exc_name in ("filedataerror", "emptyfiledataerror")):
        return "PDF 文件损坏或格式无效，请检查后重试"
    if exc_name == "badzipfile" or "not a zip file" in low or "package not found" in low or "file is not a zip" in low:
        return "文件已损坏或格式无效（请确认 .docx / .xlsx / .pptx 为有效文档），可另存后重新上传"
    if "openpyxl" in low or "xlsx" in low or "xlrd" in low:
        if _CN_RE.search(raw) and not _ABS_PATH_RE.search(raw):
            return raw[:200]
        return "Excel 文件损坏或格式无效，请检查后重试"
    if exc_name in ("filenotfounderror", "isadirectoryerror", "permissionerror"):
        return "文件读取失败，请重新上传后再试"
    if "unicodedecodeerror" in exc_name or "codec can't decode" in low:
        return "文档编码无法识别，请另存为 UTF-8 编码后重新上传"

    has_path = bool(_ABS_PATH_RE.search(raw))
    stripped = _ABS_PATH_RE.sub("", raw).strip()
    if _CN_RE.search(stripped) and len(stripped) >= 4 and not has_path:
        # 已是中文业务提示，直接保留
        return stripped[:200]
    if has_path and _CN_RE.search(stripped) and len(stripped) >= 4:
        # 去掉绝对路径后的中文提示仍然可读时保留
        return stripped[:200]
    return fallback
