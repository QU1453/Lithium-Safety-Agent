# -*- coding: utf-8 -*-
"""资料库智能体：先查本地资料库，缺证再抓官网，结论必须带来源。

不做线索采集、不发邮件；只回答「某参数 + 某地区 + 某运输方式」下的
证书要求与现有材料是否够用。
"""

import re

from lead_agent.Agents.base import ReActAgentBase

URL_RE = re.compile(r"https?://[^\s，,；;）)]+")


class KnowledgeAgent(ReActAgentBase):
    role = "kb"
    system_prompt = (
        "你是日本锂电池合规资料库智能体。用户会给出电池参数（体系、Wh/Ah、单芯或电池组、"
        "是否随设备）与地区、运输方式（空运/海运/陆运）或销售渠道。你的任务是：\n"
        "1) 先用 kb.search 在本地资料库检索相关法规与证书条目；\n"
        "2) 命中条目不够或需要核实现行条文时，用 webdoc.fetch 抓取条目里的 URL 原文；\n"
        "3) 按「销售需哪些证书 / 空运需什么 / 海运需什么 / 陆运需什么 / 现有材料能否放行」"
        "逐项给结论，每项后面标注依据（资料库文件名或 URL + 抓取时间）。\n"
        "工具纪律：单次问答最多调用 4 次工具；不要重复同一查询；kb.list 只查一次；"
        "拿到 2–3 条依据就必须给最终答案，不得为了凑齐而无限检索。\n"
        "资料库里没有、抓也抓不到的内容，直接写「未查到，需人工核实」，禁止编造。\n"
        "不要输出开发信、线索、邮箱相关内容。"
    )

    def classic_kb_reply(self, text: str, sid: str):
        """模型不可用时的规则兜底：检索资料库 + 抓输入里的第一个 URL。"""
        trace: list[dict] = []
        lines: list[str] = ["资料库检索结果（规则兜底，未调用模型）："]

        ok, listed = self.use("kb.list", {"region": "日本"}, sid, trace)
        if ok:
            lines.append(f"- 当前资料库：{listed.get('count', 0)} 份文件（{listed.get('root', '')}）")

        ok, hits = self.use("kb.search", {"query": text, "limit": 4}, sid, trace)
        if ok and hits.get("hits"):
            lines.append("- 命中条目：")
            for item in hits["hits"]:
                lines.append(f"  · {item['title']}")
                if item.get("url"):
                    lines.append(f"    来源：{item['url']}")
                lines.append(f"    摘要：{item['snippet'][:160]}")
        else:
            lines.append("- 资料库未命中，请补充电池体系 / Wh / 运输方式等关键词。")

        urls = URL_RE.findall(text)
        if urls:
            ok, page = self.use("webdoc.fetch", {"url": urls[0], "max_chars": 1200}, sid, trace)
            if ok:
                lines.append(f"- 已抓取 {page.get('url')}（HTTP {page.get('status')}，{page.get('chars')} 字）")
                lines.append(f"  正文摘要：{page.get('text', '')[:300]}")
        return "\n".join(lines), trace


__all__ = ["KnowledgeAgent"]
