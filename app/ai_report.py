"""周报 AI 分析：调用 DeepSeek API，基于一周打卡数据生成温情周报与建议。

API 不可用或调用失败时返回 None，由调用方回退到规则版文案。
"""
import datetime
import json
import os
import sys
import urllib.request
from pathlib import Path

# 打包后（frozen）资源在 PyInstaller 解压目录；开发时在 app/ 目录
if getattr(sys, "frozen", False):
    _BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
else:
    _BASE = Path(__file__).parent

_CONFIG_PATH = _BASE / "ai_config.json"

_SYSTEM = (
    "你是「元气打卡」App 的 AI 健康教练，语气温暖、亲切、口语化，像朋友一样。"
    "请根据用户的打卡数据，用中文写一份周报，包含三段："
    "①本周回顾（一两句，点出亮点或不足）；②一句鼓励；③下周一条具体可执行的小目标。"
    "控制在 120-200 字，不要列表、不要 markdown 标题，直接写成连贯的一段话。"
)

# 进程内缓存：同一用户同一天不重复调用 API
_CACHE = {}


def _load_config():
    cfg = {}
    try:
        if _CONFIG_PATH.exists():
            cfg = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    return {
        "api_key": os.environ.get("DEEPSEEK_API_KEY") or cfg.get("api_key", ""),
        "base_url": os.environ.get("DEEPSEEK_BASE_URL") or cfg.get("base_url", "https://api.deepseek.com"),
        "model": os.environ.get("DEEPSEEK_MODEL") or cfg.get("model", "deepseek-chat"),
    }


def call_deepseek(messages, timeout=30):
    cfg = _load_config()
    if not cfg["api_key"]:
        return None
    payload = json.dumps({
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 800,
    }).encode("utf-8")
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["api_key"],
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def _build_prompt(stats, profile):
    health = (profile["health"] or "") if profile else ""
    schedule = (profile["schedule"] or "normal") if profile else "normal"
    return (
        f"用户健康关注点：{health or '无'}；作息类型：{schedule}。\n"
        f"本周打卡数据：早餐 {stats['breakfast_days']}/7 天，喝水达标 {stats['water_days']}/7 天，"
        f"夜宵 {stats['snack_count']} 次，平均健康分 {stats['avg_score']}/100，连续达标 {stats['streak']} 天。"
    )


def analyze_weekly(stats, profile, uid):
    """生成 AI 周报分析；失败返回 None（由调用方回退规则版）。"""
    key = (uid, datetime.date.today().isoformat())
    if key in _CACHE:
        return _CACHE[key]
    try:
        text = call_deepseek([
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _build_prompt(stats, profile)},
        ])
    except Exception:
        text = None
    _CACHE[key] = text
    return text
