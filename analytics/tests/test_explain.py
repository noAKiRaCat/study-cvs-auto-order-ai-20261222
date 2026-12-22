import asyncio
from dataclasses import replace

import httpx
import pytest

from analytics.config import Settings
from analytics.explain import MAX_GENERATIONS, explain


def item():
    return dict(anomaly=True, ai_predicted_sales=20.0, avg_7=10.0, is_promo=False,
                is_weekend=True, is_holiday=False, reason=None, reason_source="none", llm_reason_jp=None)


def test_disabled_and_normal_never_call_ollama(tmp_path, monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network call")
    monkeypatch.setattr(httpx.AsyncClient, "post", unexpected)
    cfg = Settings(tmp_path, tmp_path, tmp_path, "test")
    row = item()
    asyncio.run(explain([row], cfg, "zh"))
    assert row["reason_source"] == "template" and "周末" in row["reason"]
    assert row["llm_reason_jp"] is None
    normal = {**item(), "anomaly": False}
    asyncio.run(explain([normal], replace(cfg, ollama=True), "ja"))
    assert normal["reason"] is None


@pytest.mark.parametrize("case", ["offline", "timeout", "malformed", "hallucination", "ok"])
def test_ollama_budget_and_fallback(tmp_path, monkeypatch, case):
    calls = []

    async def fake_post(self, url, json):
        calls.append(url)
        assert json["stream"] is False
        if case == "offline":
            raise httpx.ConnectError("offline")
        if case == "timeout":
            await asyncio.sleep(1)
        content = {"malformed": [], "hallucination": {"response": "明日は999個です。"},
                   "ok": {"response": "明日は20.0個の予測、直近7日平均は10.0個です。"}}
        return httpx.Response(200, json=content[case], request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    settings = Settings(tmp_path, tmp_path, tmp_path, "test", ollama=True, ollama_timeout=0.05)
    rows = [item() for _ in range(MAX_GENERATIONS + 1)]
    asyncio.run(explain(rows, settings, "ja"))
    assert len(calls) == MAX_GENERATIONS
    assert rows[-1]["reason_source"] == "template"
    assert rows[0]["reason_source"] == ("ollama" if case == "ok" else "template")
    for row in rows:
        assert row["ai_predicted_sales"] == 20.0
        assert row["reason"] == row["llm_reason_jp"] and "20.0" in row["reason"]
