# -*- coding: utf-8 -*-
"""网页抓取工具：抓单页官网正文并去标签，带来源与抓取时间。

约束：
- 只允许 http/https，拒绝内网 / 回环 / 链路本地地址；
- 单页正文上限 1.5MB，超限截断；
- 抓到的原文落 raw/，返回文本截断给模型，避免上下文过载。
"""

import hashlib
import ipaddress
import re
import time
from html import unescape
from urllib.parse import urlparse

import requests

from config import PATHS, ROOT
from lead_agent.core.toolkit.decorator import register

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 LeadAgent/0.1 (student research)"
)
TIMEOUT = 20
MAX_BYTES = 1_500_000

_DROP_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_BLOCK_RE = re.compile(r"</?(p|div|br|li|tr|h[1-6]|section|article|table)[^>]*>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"[ \t\u3000]+")
_BLANK_RE = re.compile(r"\n{3,}")


def _host_allowed(host: str) -> bool:
    """拒绝内网/回环/保留地址，只放行公网域名。"""
    host = (host or "").lower()
    if not host or host == "localhost":
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # 域名交给 DNS，仅做字面检查
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved)


def _to_text(html: str) -> str:
    html = _DROP_RE.sub(" ", html)
    html = _BLOCK_RE.sub("\n", html)
    html = _TAG_RE.sub(" ", html)
    html = unescape(html)
    html = _SPACE_RE.sub(" ", html)
    html = "\n".join(line.strip() for line in html.splitlines() if line.strip())
    return _BLANK_RE.sub("\n\n", html).strip()


def _decode(resp: requests.Response) -> str:
    """按 meta charset → 响应头 → utf-8 顺序解码，避免日文页乱码。"""
    raw = resp.content[:MAX_BYTES]
    found = re.search(rb'charset=["\']?([\w-]+)', raw[:4096], re.I)
    enc = found.group(1).decode("ascii", "ignore") if found else ""
    enc = enc or (resp.encoding or "")
    if not enc or enc.lower() in ("iso-8859-1", "ascii"):
        enc = "utf-8"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


@register(roles=["kb", "flow"], name="webdoc.fetch")
def webdoc_fetch(url: str, max_chars: int = 3000) -> dict:
    """抓取指定官网页面正文（单页、去标签），返回标题、正文与抓取时间。"""
    url = str(url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"error": f"仅支持 http/https：{url}"}
    if not _host_allowed(parsed.hostname or ""):
        return {"error": f"拒绝内网或非法主机：{parsed.hostname}"}

    started = time.time()
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "ja,en;q=0.8,zh;q=0.6"},
            timeout=TIMEOUT,
            allow_redirects=True,
        )
    except Exception as exc:  # noqa: BLE001  网络异常直接回填给模型
        return {"url": url, "error": f"{type(exc).__name__}: {exc}", "ts": time.strftime("%Y-%m-%d %H:%M:%S")}

    body = _decode(resp)
    name = hashlib.md5(url.encode("utf-8")).hexdigest()[:16]
    saved = PATHS["raw"] / f"web_{name}.html"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(body, encoding="utf-8", errors="replace")

    title_m = _TITLE_RE.search(body)
    limit = max(300, min(int(max_chars), 6000))
    text = _to_text(body)
    return {
        "url": url,
        "final_url": resp.url,
        "status": resp.status_code,
        "title": unescape(title_m.group(1)).strip()[:200] if title_m else "",
        "chars": len(text),
        "truncated": len(text) > limit,
        "text": text[:limit],
        "saved_to": str(saved.relative_to(ROOT)),
        "elapsed_ms": int((time.time() - started) * 1000),
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


__all__ = ["webdoc_fetch"]
