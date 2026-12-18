# -*- coding: utf-8 -*-
"""资料库工具：列目录 / 关键词检索 / 读段落。

数据源：lead_agent/memory/knowledge/<地区>/网址/*.md（纯本地，不联网）。
每条记录以 `- **标题**` 开头，内部固定字段含 `- URL｜...`，检索会顺带把 URL 带出来。
"""

import re
from pathlib import Path

from config import ROOT
from lead_agent.core.toolkit.decorator import register

KB_ROOT = ROOT / "lead_agent" / "memory" / "knowledge"

_ENTRY_HEAD = re.compile(r"^-\s+\*\*(.+?)\*\*\s*$")
_URL_RE = re.compile(r"https?://[^\s，,；;）)｜]+")
_SPLIT_RE = re.compile(r"[\s,，、;；:：/|（）()？?！!]+")
_STOP = {"的", "和", "与", "及", "是", "要", "需要", "什么", "哪些", "怎么", "如何", "能否", "可以"}

# 中日同义映射：资料库标题是日文，提问是中文，靠这张表跨语言召回
_SYNONYM = {
    "锂电池": ("リチウム", "蓄電池"),
    "锂电": ("リチウム",),
    "电池": ("電池",),
    "电芯": ("セル", "電池"),
    "空运": ("航空",),
    "海运": ("海上", "船舶"),
    "陆运": ("陸上", "消防"),
    "运输": ("輸送",),
    "证书": ("証明", "認証"),
    "认证": ("認証", "証明", "マーク"),
    "标示": ("表示", "マーク"),
    "清关": ("通関", "税関"),
    "通关": ("通関", "税関"),
    "出口": ("輸出",),
    "进口": ("輸入",),
    "法规": ("法律", "規則"),
    "回收": ("リサイクル",),
}


def _split_keys(query: str) -> tuple[list[str], list[str]]:
    """返回 (整词, 中文二元组)；整词含中日同义词，权重更高。"""
    query = re.sub(r"需要什么|需不需要|需要|哪些|什么|怎么|如何|是否", " ", query or "")
    words = [w.lower() for w in _SPLIT_RE.split(query) if w.strip()]
    words = [w for w in words if w not in _STOP and len(w) > 1]

    expanded: list[str] = []
    for word in words:
        expanded.append(word)
        expanded.extend(alias.lower() for alias in _SYNONYM.get(word, ()))

    grams: list[str] = []
    for word in expanded:
        if len(word) >= 2 and re.search(r"[\u4e00-\u9fff\u30a0-\u30ff]", word):
            grams.extend(word[i : i + 2] for i in range(len(word) - 1))
    return list(dict.fromkeys(expanded)), list(dict.fromkeys(grams))


def _keywords(query: str) -> list[str]:
    words, grams = _split_keys(query)
    return list(dict.fromkeys(words + grams))


def _md_files(region: str = "") -> list[Path]:
    base = KB_ROOT / str(region).strip() if str(region).strip() else KB_ROOT
    if not base.exists():
        base = KB_ROOT
    return sorted(base.rglob("*.md"))


def _entries(path: Path) -> list[dict]:
    """把一份 md 切成条目：标题 / 正文 / URL；遇到 # 标题即结束当前条目。"""
    rows: list[dict] = []
    title, buf = "", []

    def flush():
        nonlocal title, buf
        if title:
            rows.append({"title": title, "text": "\n".join(buf).strip()})
        title, buf = "", []

    for line in path.read_text(encoding="utf-8").splitlines():
        head = _ENTRY_HEAD.match(line)
        if head:
            flush()
            title, buf = head.group(1).strip(), [line]
        elif line.startswith("#"):
            flush()  # 章节标题不属于任何条目
        elif title:
            buf.append(line)
    flush()

    for row in rows:
        found = _URL_RE.search(row["text"])
        row["url"] = found.group(0) if found else ""
        row["file"] = path.name
    return rows


# 问题里的场景词 → 该优先读哪份文件（分类命中直接加权重）
_FILE_HINT = (
    ("02_", ("空运", "航空", "航班", "飞机")),
    ("03_", ("海运", "海上", "船舶", "集装箱", "拼箱")),
    ("04_", ("陆运", "公路", "卡车", "货车", "仓库", "贮存")),
    ("01_", ("认证", "证书", "pse", "技適", "技适", "销售", "标示", "回收", "上架")),
    ("05_", ("通关", "清关", "关税", "归类", "hs", "出口管制", "该非")),
    ("06_", ("原文", "条文", "法令", "检测", "实验室")),
)


def _hint_bonus(filename: str, query: str) -> int:
    q = (query or "").lower()
    for prefix, keys in _FILE_HINT:
        if filename.startswith(prefix) and any(key in q for key in keys):
            return 30
    return 0


def _score(row: dict, words: list[str], grams: list[str], filename: str) -> int:
    """标题/文件名权重高于正文，避免长条目靠篇幅刷分。"""
    title = row["title"].lower()
    body = row["text"].lower()
    name = filename.lower()
    score = 0
    for key in words:
        score += 6 * (key in title) + 4 * (key in name) + 2 * (key in body)
    for key in grams:
        score += 2 * (key in title) + (key in name) + (key in body)
    return score


@register(roles=["kb", "flow"], name="kb.list")
def kb_list(region: str = "日本") -> dict:
    """列出资料库文件清单与条目数（先看有哪些分类）。"""
    files = _md_files(region)
    items = [{"file": p.name, "entries": len(_entries(p))} for p in files]
    return {"region": region, "root": str(KB_ROOT.relative_to(ROOT)), "count": len(items), "files": items}


@register(roles=["kb", "flow"], name="kb.search")
def kb_search(query: str = "", region: str = "日本", limit: int = 4, keyword: str = "") -> dict:
    """按关键词检索资料库条目，返回标题、URL、摘要与来源文件（keyword 为 query 别名）。"""
    query = query or keyword
    words, grams = _split_keys(query)
    n = max(1, min(int(limit), 10))
    if not words:
        return {"query": query, "hits": [], "note": "查询词为空或过短"}

    scored: list[tuple[int, dict]] = []
    for path in _md_files(region):
        for row in _entries(path):
            score = _score(row, words, grams, path.name) + _hint_bonus(path.name, query)
            if score > 0:
                scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)

    hits = []
    for score, row in scored[:n]:
        snippet = re.sub(r"\s+", " ", row["text"])[:420]
        hits.append(
            {
                "title": row["title"],
                "url": row["url"],
                "file": row["file"],
                "score": score,
                "snippet": snippet,
            }
        )
    return {"query": query, "keywords": words[:6], "hits": hits, "total": len(scored)}


@register(roles=["kb", "flow"], name="kb.read")
def kb_read(file: str, keyword: str = "", max_chars: int = 3000) -> dict:
    """读取资料库某份文件；给 keyword 时只返回命中段落。"""
    name = str(file or "").strip()
    target = next((p for p in _md_files("") if p.name == name or name in p.name), None)
    if target is None:
        return {"error": f"资料库中没有文件：{name}", "available": [p.name for p in _md_files("")]}

    text = target.read_text(encoding="utf-8")
    if keyword:
        keys = _keywords(keyword)
        blocks = [row for row in _entries(target) if any(k in (row["title"] + row["text"]).lower() for k in keys)]
        text = "\n\n".join(f"**{b['title']}**\n{b['text']}" for b in blocks) or text

    limit = max(200, min(int(max_chars), 8000))
    return {
        "file": target.name,
        "chars": len(text),
        "truncated": len(text) > limit,
        "content": text[:limit],
    }


__all__ = ["kb_list", "kb_search", "kb_read", "KB_ROOT"]
