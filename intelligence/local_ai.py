"""Opt-in LM Studio commentary, no tools, writes, ranking mutation or cloud fallback."""
import http.client
import json
import os

MAX_RESPONSE = 256 * 1024
METRICS = ("rank", "score", "monthly_sales", "comparable_count", "margin_pct", "net_profit", "target_price")


def explain_rank(ranked):
    model = os.environ.get("SHOPEE_LMSTUDIO_MODEL", "").strip()
    if not model:
        return {"status": "unavailable", "reason": "model_not_configured"}
    if not ranked.get("data"):
        return {"status": "unavailable", "reason": "no_eligible_candidates"}
    # Do not forward product names, references, URLs, cohort text or any untrusted free-form input.
    rows = [{k: item[k] for k in METRICS} for item in ranked["data"][:10]]
    body = json.dumps({"model": model, "stream": False, "max_tokens": 600,
                       "messages": [
                           {"role": "system", "content": "以繁體中文解讀規則式選品研究排名。只引用提供的數值與排名編號。不得創造市場數據、承諾銷量、修改分數或下達採購指令。說明樣本與成本估算限制。"},
                           {"role": "user", "content": json.dumps(rows)}
                       ]}, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("SHOPEE_LMSTUDIO_TOKEN", "")
    if token:
        headers["Authorization"] = "Bearer " + token
    # http.client uses a direct loopback socket; no redirects, proxies or external URLs.
    conn = http.client.HTTPConnection("127.0.0.1", 1234, timeout=30)
    try:
        conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            return {"status": "unavailable", "reason": "local_model_http_error"}
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("oversize response")
        msg = json.loads(raw)["choices"][0]["message"]["content"]
        if not isinstance(msg, str) or not msg.strip():
            raise ValueError("missing content")
        return {"status": "available", "source": "lm_studio", "model": model,
                "text": msg[:8000], "verified": False}
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, IndexError):
        return {"status": "unavailable", "reason": "local_model_unreachable_or_invalid"}
    finally:
        conn.close()
