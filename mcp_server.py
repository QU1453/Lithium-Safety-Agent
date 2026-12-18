# -*- coding: utf-8 -*-
"""MCP 服务端：把 PDF 处理能力暴露给外部 MCP 客户端（stdio 传输）。

协议：MCP / JSON-RPC 2.0，一行一个消息，stdout 只输出协议消息，日志走 stderr。
启动：D:\\...\\python.exe mcp_server.py

客户端配置示例（stdio）：
{
  "mcpServers": {
    "lithium-pdf": {
      "command": "D:\\\\Application\\\\ToolsInComputer\\\\anaconda\\\\python.exe",
      "args": ["D:\\\\Users\\\\13310\\\\Desktop\\\\跨境电商作业\\\\锂电池和安全的智能体\\\\mcp_server.py"]
    }
  }
}

暴露的工具：
- pdf_info     查看页数 / 标题 / 是否加密 / 是否扫描件
- pdf_to_text  提取正文文本，可按页范围取、可限长，供大模型直接阅读
"""

import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lead_agent.tools.pdfdoc import pdf_info, pdf_to_text  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "lithium-pdf", "version": "1.0.0"}

INSTRUCTIONS = (
    "PDF 处理服务。先用 pdf_info 看页数与是否为扫描件，再用 pdf_to_text 取正文；"
    "pages 支持 \"1-3,5\" 形式，正文超过 max_chars 会被截断，需要后续页时按页分段再取。"
)

_PATH_HINT = "PDF 的绝对路径（如 D:\\\\docs\\\\a.pdf）；也可只写文件名，此时在项目 data/uploads 下查找"

TOOLS = [
    {
        "name": "pdf_info",
        "description": "查看 PDF 概况：页数、标题、作者、是否加密、抽样页可提取字符数；字符数接近 0 说明是扫描件，需要 OCR。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": _PATH_HINT}},
            "required": ["path"],
        },
    },
    {
        "name": "pdf_to_text",
        "description": "把 PDF 转成纯文本，按页标注【第 N 页】，可直接作为大模型输入；支持页范围、保留版面顺序、限长截断。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": _PATH_HINT},
                "pages": {
                    "type": "string",
                    "description": "页范围，如 \"1-3,5\"；留空表示从第 1 页开始取（最多 300 页）",
                },
                "max_chars": {
                    "type": "integer",
                    "description": "返回正文的字符上限，默认 20000；超出会截断并置 truncated=true",
                    "default": 20000,
                },
                "keep_layout": {
                    "type": "boolean",
                    "description": "true 时按版面坐标重排文本块（多栏/表格更接近原位），默认 false",
                    "default": False,
                },
                "ocr": {
                    "type": "string",
                    "enum": ["auto", "always", "never"],
                    "description": "扫描件识别策略：auto=无文字层的页自动 OCR（默认），always=全部页面 OCR，never=只取文字层",
                    "default": "auto",
                },
            },
            "required": ["path"],
        },
    },
]


def _dispatch_tool(name: str, args: dict) -> str:
    if name == "pdf_info":
        data = pdf_info(str(args.get("path") or ""))
    elif name == "pdf_to_text":
        data = pdf_to_text(
            path=str(args.get("path") or ""),
            pages=str(args.get("pages") or ""),
            max_chars=int(args.get("max_chars") or 20000),
            keep_layout=bool(args.get("keep_layout", False)),
            ocr=str(args.get("ocr") or "auto"),
        )
    else:
        raise ValueError(f"未知工具：{name}")
    return json.dumps(data, ensure_ascii=False)


def _handle(msg: dict) -> dict | None:
    method = msg.get("method") or ""
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        try:
            text = _dispatch_tool(name, args)
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as exc:  # 工具异常按 MCP 约定回 isError
            traceback.print_exc(file=sys.stderr)
            return {"content": [{"type": "text", "text": f"调用失败：{exc}"}], "isError": True}
    raise KeyError(method)


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg_id = None
        try:
            msg = json.loads(line)
            msg_id = msg.get("id")
            result = _handle(msg)
            if result is None:
                continue
            out = {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except KeyError as exc:
            out = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"未实现的方法：{exc.args[0] if exc.args else ''}"},
            }
        except json.JSONDecodeError as exc:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"JSON 解析失败：{exc}"}}
        except Exception as exc:  # 兜底，避免服务端崩掉
            traceback.print_exc(file=sys.stderr)
            out = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": str(exc)}}

        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
