"""An optional local language layer. Only the numeric pipeline decides anomaly flags."""
import asyncio
import logging
import re

import httpx

from .config import Settings

log = logging.getLogger(__name__)
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
MAX_GENERATIONS = 3


def template(item: dict, lang: str) -> str:
    avg = item["avg_7"]
    qty = item["ai_predicted_sales"]
    rising = qty > avg
    if lang == "ja":
        event = "販促日" if item["is_promo"] else "祝日" if item["is_holiday"] else "週末" if item["is_weekend"] else "平日"
        action = "欠品に注意し、補充量を確認してください。" if rising else "廃棄を抑えるため、在庫を確認してください。"
        return f"明日は{event}。販売予測は{qty:.1f}個、直近7日平均は{avg:.1f}個です。{action}"
    event = "促销日" if item["is_promo"] else "节假日" if item["is_holiday"] else "周末" if item["is_weekend"] else "工作日"
    action = "请核对补货量，防范缺货。" if rising else "请核对结余库存，减少废弃。"
    return f"明天是{event}，预计销售{qty:.1f}件，近7天日均{avg:.1f}件。{action}"


async def generate(client: httpx.AsyncClient, settings: Settings, lang: str, item: dict):
    language = "日本語" if lang == "ja" else "简体中文"
    prompt = (f"用{language}将以下内容改写成一句简短的便利店发注审核提示。"
              "只使用给定事实，保留预测与均值两个数字，不添加原因、数量或折扣。只输出提示。\n"
              + item["reason"])
    try:
        async with asyncio.timeout(settings.ollama_timeout):
            response = await client.post(OLLAMA_URL, json={
                "model": settings.ollama_model, "prompt": prompt, "stream": False,
                "options": {"temperature": 0, "num_predict": 100},
            })
            response.raise_for_status()
            body = response.json()
            text = body.get("response") if isinstance(body, dict) else None
            if not isinstance(text, str) or not 5 <= len(text.strip()) <= 160:
                return
            numbers = re.findall(r"\d+(?:\.\d+)?", text)
            expected = [f"{item[key]:.1f}" for key in ("ai_predicted_sales", "avg_7")]
            if not all(n in numbers for n in expected) or set(numbers) - {*expected, "7"}:
                return
            if lang == "ja" and not re.search("[ぁ-ん]", text):
                return
            if lang == "zh" and (not re.search("[一-鿿]", text) or re.search("[ぁ-ん]", text)):
                return
            item["reason"] = " ".join(text.split())
            item["reason_source"] = "ollama"
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        log.info("Ollama unavailable (%s), using template", type(exc).__name__)


async def explain(items: list[dict], settings: Settings, lang: str):
    unusual = [item for item in items if item["anomaly"]]
    for item in unusual:
        item["reason"] = template(item, lang)
        item["reason_source"] = "template"
    if settings.ollama and unusual:
        top = sorted(unusual, key=lambda r: abs(r["ai_predicted_sales"] - r["avg_7"]), reverse=True)
        async with httpx.AsyncClient(timeout=settings.ollama_timeout, trust_env=False) as client:
            await asyncio.gather(*(generate(client, settings, lang, row) for row in top[:MAX_GENERATIONS]))
    if lang == "ja":
        for item in unusual:
            item["llm_reason_jp"] = item["reason"]
