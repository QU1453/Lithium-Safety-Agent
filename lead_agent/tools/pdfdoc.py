# -*- coding: utf-8 -*-
"""PDF 工具：把 PDF 解析成可直接喂给大模型的纯文本（本地解析，不联网）。

依赖 PyMuPDF（import fitz），缺失时工具抛错但不影响其它模块导入。
"""

import re
from pathlib import Path

from config import PATHS
from lead_agent.core.toolkit.decorator import register

try:
    import pymupdf as fitz  # PyMuPDF 新包名
except Exception:  # pragma: no cover - 旧版包名兜底
    try:
        import fitz
    except Exception:
        fitz = None

DEFAULT_MAX_CHARS = 20000
_MAX_PAGES = 300
_OCR_DPI = 200
_OCR_ENGINE = None
_OCR_ERROR = ""


def _require() -> None:
    if fitz is None:
        raise RuntimeError("缺少 PyMuPDF，请先安装：pip install pymupdf")


def _ocr_engine():
    """懒加载 RapidOCR（onnxruntime），首次调用较慢，之后复用。"""
    global _OCR_ENGINE, _OCR_ERROR
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_ENGINE = RapidOCR()
    except Exception as exc:  # 缺依赖/模型加载失败都归一到这里
        _OCR_ERROR = f"{type(exc).__name__}: {exc}"
        raise RuntimeError(f"OCR 引擎不可用（{_OCR_ERROR}）") from exc
    return _OCR_ENGINE


def _ocr_page(page) -> str:
    """把一页渲染成位图后做 OCR，按行拼回文本。"""
    pix = page.get_pixmap(dpi=_OCR_DPI)
    png = pix.tobytes("png")
    engine = _ocr_engine()
    out = engine(png)
    result = out[0] if isinstance(out, tuple) else getattr(out, "result", out)
    if not result:
        return ""
    lines: list[str] = []
    for item in result:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            lines.append(str(item[1]))
        elif isinstance(item, dict):
            lines.append(str(item.get("txt") or item.get("text") or ""))
    return _clean("\n".join(lines))


def _resolve(name: str) -> Path:
    """把输入解析成真实 PDF 路径：相对名按 data/uploads 解析，绝对路径直用。"""
    raw = str(name or "").strip().strip('"')
    if not raw:
        raise ValueError("请提供 PDF 文件名或绝对路径")
    path = Path(raw) if Path(raw).is_absolute() else (PATHS["uploads"] / Path(raw).name)
    if path.suffix.lower() != ".pdf":
        raise ValueError(f"仅支持 .pdf，收到：{path.suffix or '无后缀'}")
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"找不到 PDF：{path}")
    return path


def _parse_pages(spec: str, total: int) -> list[int]:
    """解析页码表达式：'1-3,5' → [0,1,2,4]；空表示全部。"""
    if not (spec or "").strip():
        return list(range(min(total, _MAX_PAGES)))
    picked: set[int] = set()
    for part in str(spec).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, _, end = part.partition("-")
            start, end = int(start), int(end)
            if start > end:
                start, end = end, start
            picked.update(range(start - 1, end))
        else:
            picked.add(int(part) - 1)
    return sorted(i for i in picked if 0 <= i < total)[:_MAX_PAGES]


def _clean(text: str) -> str:
    """压缩空白：行尾空格、三连以上换行、页眉页脚式碎行。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\u3000]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _page_text(page, keep_layout: bool) -> str:
    if not keep_layout:
        return page.get_text("text")
    blocks = page.get_text("blocks") or []
    blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
    return "\n".join(str(b[4]).rstrip("\n") for b in blocks)


def pdf_info(path: str) -> dict:
    """读取 PDF 概况：页数、标题、是否加密、是否有可提取文字（不返回正文）。"""
    _require()
    target = _resolve(path)
    with fitz.open(str(target)) as doc:
        total = doc.page_count
        meta = doc.metadata or {}
        encrypted = bool(doc.is_encrypted)
        sample = list(range(min(total, 5)))
        text_chars = 0
        for idx in sample:
            text_chars += len(_clean(_page_text(doc[idx], False)))
    hint = ""
    if total and text_chars < 20:
        hint = "抽样页几乎没有可提取文字，疑似扫描件；extract_text 会按 ocr=auto 自动走 OCR（需已装 RapidOCR）。"
    return {
        "filename": target.name,
        "path": str(target),
        "pages": total,
        "title": (meta.get("title") or "").strip(),
        "author": (meta.get("author") or "").strip(),
        "encrypted": encrypted,
        "sample_chars": text_chars,
        "hint": hint,
    }


@register(roles=["*"], name="pdfdoc.info")
def pdf_info_tool(path: str) -> dict:
    """查看 PDF 页数/标题/是否加密，并判断是不是扫描件（本地读，不联网）。"""
    return pdf_info(path)


@register(roles=["*"], name="pdfdoc.extract_text")
def pdf_to_text_tool(
    path: str,
    pages: str = "",
    max_chars: int = DEFAULT_MAX_CHARS,
    keep_layout: bool = False,
    ocr: str = "auto",
) -> dict:
    """把 PDF 转成纯文本：pages 如 "1-3,5"；ocr=auto/always/never 控制扫描件识别。"""
    return pdf_to_text(
        path=path, pages=pages, max_chars=max_chars, keep_layout=keep_layout, ocr=ocr
    )


def pdf_to_text(
    path: str,
    pages: str = "",
    max_chars: int = DEFAULT_MAX_CHARS,
    keep_layout: bool = False,
    ocr: str = "auto",
) -> dict:
    """提取 PDF 正文文本，按页拼接并标注页码；扫描页按 ocr 策略识别，超长截断。"""
    _require()
    target = _resolve(path)
    limit = max(200, int(max_chars or DEFAULT_MAX_CHARS))
    mode = (ocr or "auto").lower()
    with fitz.open(str(target)) as doc:
        if doc.is_encrypted and doc.needs_pass:
            raise ValueError("PDF 已加密，需要先解密再解析")
        total = doc.page_count
        indexes = _parse_pages(pages, total)
        chunks: list[str] = []
        used: list[int] = []
        empty: list[int] = []
        ocr_pages: list[int] = []
        ocr_err = ""
        chars = 0
        truncated = False
        for idx in indexes:
            text = _clean(_page_text(doc[idx], keep_layout))
            need_ocr = mode == "always" or (mode == "auto" and len(text) < 10)
            if need_ocr and mode != "never":
                try:
                    recognized = _ocr_page(doc[idx])
                except Exception as exc:
                    recognized, ocr_err = "", str(exc)
                if recognized:
                    text = recognized
                    ocr_pages.append(idx + 1)
            if not text:
                empty.append(idx + 1)
                continue
            block = f"【第 {idx + 1} 页】\n{text}"
            if chars + len(block) > limit:
                chunks.append(block[: max(0, limit - chars)])
                used.append(idx + 1)
                truncated = True
                break
            chunks.append(block)
            used.append(idx + 1)
            chars += len(block)
        text = "\n\n".join(chunks)
        hint = ""
        if not text.strip():
            hint = "选中页都没有可识别文字。"
            hint += f"OCR 失败：{ocr_err}" if ocr_err else "（ocr=never 时不会尝试 OCR）"
        elif empty:
            hint = f"以下页无文字层且 OCR 未得到内容：{', '.join(map(str, empty[:20]))}"
            if ocr_err:
                hint += f"；OCR 报错：{ocr_err}"
        elif ocr_err:
            hint = f"部分页 OCR 报错：{ocr_err}"
        return {
            "filename": target.name,
            "path": str(target),
            "pages_total": total,
            "pages_read": len(used),
            "pages_empty": len(empty),
            "ocr_pages": ocr_pages,
            "chars": len(text),
            "truncated": truncated,
            "text": text,
            "hint": hint,
        }


__all__ = ["pdf_info", "pdf_info_tool", "pdf_to_text", "pdf_to_text_tool"]
