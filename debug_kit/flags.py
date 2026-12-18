# -*- coding: utf-8 -*-
"""调试开关：只有显式打开时才加载调试能力。

用法：
    在 .env 里写 DEBUG_TOOLKIT=1，再 uvicorn server:app

正式包构建时把 DEBUG_TOOLKIT 置 0 并直接删除 debug_kit/ 目录。
"""

from config import DEBUG_BUFFER_SIZE, DEBUG_TOOLKIT

DEBUG: bool = DEBUG_TOOLKIT

# 环形缓冲长度：够看最近几十次请求
BUFFER_SIZE: int = DEBUG_BUFFER_SIZE

__all__ = ["DEBUG", "BUFFER_SIZE"]
