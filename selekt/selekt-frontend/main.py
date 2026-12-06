"""Shopee Intelligence local analysis service. Legacy tables are untouched."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
from typing import Literal

from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.responses import HTMLResponse as _HTML, JSONResponse, Response
from pydantic import BaseModel

# Existing launchers import this file from the frontend directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from intelligence.snapshot_store import init_snapshot_table, latest_prices
from intelligence.selection import init_profiles, rank_products, import_profiles
from intelligence.pricing import calculate_quote
from intelligence.price_history import product_history, market_summary
from intelligence.ai_provider import (AISettingsError, explain_rank, get_ai_settings,
                                      init_ai_settings, save_ai_settings,
                                      test_provider_connection)
from intelligence.operator_import import (is_local_host_header, is_loopback_client,
                                              require_local_operator,
                                              read_import_payload, operator_page_token)
from intelligence.import_manual import import_manual
import license as _lic

app = FastAPI(title="Shopee Intelligence", version="0.1.0", docs_url="/docs")
DB = os.environ.get("SELEKT_DB_PATH", str(Path(__file__).with_name("selekt.db")))


@app.middleware("http")
async def _license_guard(request: Request, call_next):
    path = request.url.path
    if path in ("/", "/ui", "/i18n.js", "/docs", "/openapi.json", "/api/license/status", "/api/license/activate"):
        return await call_next(request)
    status = _lic.get_status()
    if status["status"] in ("trial_expired", "key_expired"):
        return JSONResponse({"error": "license_expired", "message": "授權已到期",
                             "install_id": status["install_id"]}, status_code=402)
    return await call_next(request)


@app.middleware("http")
async def _loopback_host_guard(request: Request, call_next):
    """Require a loopback TCP peer and reject DNS-rebinding Host headers."""
    if (not is_loopback_client(request)
            or not is_local_host_header(request.headers.get("host", ""))):
        return JSONResponse(
            {"error": "local_only", "message": "Only loopback clients with localhost/127.0.0.1 Host are accepted"},
            status_code=400,
        )
    return await call_next(request)


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        init_snapshot_table(conn)
        init_profiles(conn)
        init_ai_settings(conn)


init_db()


@app.get("/")
def root():
    return {"service": "Shopee Intelligence", "version": "0.1.0", "status": "online"}


@app.get("/i18n.js", include_in_schema=False)
def serve_i18n():
    source = Path(__file__).with_name("i18n.js").read_text(encoding="utf-8")
    return Response(source, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/ui", response_class=_HTML, include_in_schema=False)
def serve_ui(request: Request):
    page = Path(__file__).with_name("intelligence.html").read_text(encoding="utf-8")
    token = operator_page_token(request)
    return _HTML(page.replace("__OPERATOR_TOKEN__", token), headers={"Cache-Control": "no-store",
                 "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})


# ══════════════════════════════════════════════════════════════════════
#  授權 API 端點
# ══════════════════════════════════════════════════════════════════════

class _LicActivate(BaseModel):
    key: str

@app.get("/api/license/status")
def _lic_status():
    return _lic.get_status()

@app.post("/api/license/activate")
def _lic_activate(body: _LicActivate):
    if _lic.activate(body.key):
        return {"ok": True, "message": "授權成功！系統已解鎖。"}
    return JSONResponse({"ok": False, "message": "密鑰無效，請確認後重試"}, status_code=400)

@app.get("/api/v1/intelligence/snapshots")
def intelligence_snapshots(limit: int = Query(100, ge=1, le=200)):
    with get_conn() as conn:
        return latest_prices(conn, now=datetime.now(timezone.utc), limit=limit)



@app.post("/api/v1/intelligence/quote")
def intelligence_quote(body: dict):
    try:
        return calculate_quote(body, now=datetime.now(timezone.utc))
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc



@app.get("/api/v1/intelligence/history")
def intelligence_history(product_id: str = Query(..., min_length=1, max_length=200),
                         days: int = Query(30, ge=1, le=90),
                         limit: int = Query(200, ge=1, le=500)):
    with get_conn() as conn:
        return product_history(conn, product_id=product_id, now=datetime.now(timezone.utc),
                               days=days, limit=limit)


@app.get("/api/v1/intelligence/market")
def intelligence_market(days: int = Query(30, ge=1, le=90),
                        limit: int = Query(100, ge=1, le=200)):
    with get_conn() as conn:
        return market_summary(conn, now=datetime.now(timezone.utc), days=days, limit=limit)



@app.get("/api/v1/intelligence/rank")
def intelligence_rank(cohort: str = Query(..., min_length=1, max_length=100),
                      limit: int = Query(20, ge=1, le=100)):
    if not cohort.strip():
        raise HTTPException(422, "cohort required")
    with get_conn() as conn:
        return rank_products(conn, cohort=cohort.strip(), now=datetime.now(timezone.utc), limit=limit)


@app.get("/api/v1/intelligence/ai/settings")
def intelligence_ai_settings():
    with get_conn() as conn:
        return get_ai_settings(conn)


@app.put("/api/v1/intelligence/ai/settings")
def intelligence_ai_settings_update(request: Request, body: dict):
    require_local_operator(request)
    try:
        with get_conn() as conn:
            return save_ai_settings(conn, body)
    except AISettingsError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


@app.post("/api/v1/intelligence/ai/test")
def intelligence_ai_test(request: Request, body: dict):
    require_local_operator(request)
    with get_conn() as conn:
        settings = get_ai_settings(conn)
    return test_provider_connection(settings)


@app.post("/api/v1/intelligence/explain")
def intelligence_explain(request: Request, body: dict,
                          cohort: str = Query(..., min_length=1, max_length=100)):
    require_local_operator(request)
    if not cohort.strip():
        raise HTTPException(422, "cohort required")
    with get_conn() as conn:
        ranked = rank_products(conn, cohort=cohort.strip(), now=datetime.now(timezone.utc), limit=10)
        settings = get_ai_settings(conn)
    return explain_rank(ranked, settings)

@app.post("/api/v1/intelligence/operator/import/{kind}")
async def intelligence_operator_import(kind: Literal["snapshots", "profiles"], request: Request):
    require_local_operator(request)
    rows = await read_import_payload(request)
    try:
        with get_conn() as conn:
            importer = import_manual if kind == "snapshots" else import_profiles
            count = importer(conn, rows, now=datetime.now(timezone.utc), attested=True)
        return {"imported": count, "kind": kind}
    except (ValueError, TypeError, KeyError, ArithmeticError, sqlite3.Error) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.api_route("/api/v1/{legacy_path:path}",
               methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
               include_in_schema=False)
def legacy_unavailable(legacy_path: str):
    raise HTTPException(503, "Legacy analysis disabled: verified data required")
