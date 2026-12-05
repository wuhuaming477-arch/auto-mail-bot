# -*- coding: utf-8 -*-
"""模型调用：OpenAI 兼容协议 + 主/备自动降级（沿用 ashare 的 .env 配置）。"""

from __future__ import annotations

import json
import os
import re

import requests

from . import config

LAST_USED = ""


def _providers() -> list[dict]:
    out = []
    if os.getenv("AI_API_KEY"):
        out.append({
            "name": "primary",
            "base": (os.getenv("AI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
            "key": os.getenv("AI_API_KEY"),
            "model": os.getenv("AI_MODEL") or "gpt-4o-mini",
        })
    if os.getenv("AI_FALLBACK_KEY"):
        out.append({
            "name": "fallback",
            "base": (os.getenv("AI_FALLBACK_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/"),
            "key": os.getenv("AI_FALLBACK_KEY"),
            "model": os.getenv("AI_FALLBACK_MODEL") or "qwen-plus",
        })
    return out


def enabled() -> bool:
    return bool(_providers())


def model() -> str:
    return LAST_USED or (_providers()[0]["model"] if _providers() else "")


def _extract_json(text: str) -> dict:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    t = re.sub(r"```$", "", t).strip()
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        t = t[start : end + 1]
    return json.loads(t)


def _ask_one(p: dict, prompt: str) -> dict:
    resp = requests.post(
        f"{p['base']}/chat/completions",
        headers={"Authorization": f"Bearer {p['key']}", "Content-Type": "application/json"},
        json={
            "model": p["model"],
            "temperature": 0.15,
            "max_tokens": 1400,
            "messages": [
                {"role": "system", "content": "你是严格的黄金日内交易助理，只依据给定数据分析，输出纯 JSON。"},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=90,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    return _extract_json(resp.json()["choices"][0]["message"]["content"])


def ask(prompt: str) -> dict:
    global LAST_USED
    errors = []
    for p in _providers():
        try:
            data = _ask_one(p, prompt)
            LAST_USED = p["model"]
            return data
        except Exception as e:
            errors.append(f"{p['name']}({p['model']}): {e}")
    raise RuntimeError("; ".join(errors) or "未配置 AI_API_KEY / AI_FALLBACK_KEY")