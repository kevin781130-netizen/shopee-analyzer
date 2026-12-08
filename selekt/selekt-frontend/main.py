"""Shopee Intelligence local analysis service. Legacy tables are untouched."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
from threading import Lock, Event, Thread
from contextlib import asynccontextmanager
import asyncio
import re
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
from intelligence import chatgpt_account
from intelligence.gpt_analysis import (
    init_gpt_analysis_tables, list_gpt_analyses, get_gpt_analysis,
)
from intelligence.provider_registry import (
    DEFAULT_REGISTRY,
    ProviderRegistryError,
    create_data_source,
    delete_data_source,
    get_data_source,
    init_data_source_table,
    list_data_sources,
    set_source_enabled,
)
from intelligence import source_scheduler, nexscope_review
from intelligence.provider_adapter import refresh_data_source
from intelligence.source_runs import (
    SourceRunConflict,
    finish_source_run,
    init_source_runs_table,
    list_source_runs,
    start_source_run,
)
import license as _lic

@asynccontextmanager
async def lifespan(app):
    stop = Event()
    worker = Thread(target=source_scheduler.poll,
                    args=(get_conn, _refresh_source, _lic.is_allowed, stop),
                    name="source-refresh", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        await asyncio.to_thread(worker.join, 25)


app = FastAPI(lifespan=lifespan, title="Shopee Intelligence", version="0.1.0", docs_url="/docs")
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
        init_data_source_table(conn)
        init_source_runs_table(conn)
        source_scheduler.init_schedule(conn)
        nexscope_review.init(conn)
        init_gpt_analysis_tables(conn)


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


def _source_registry_http_error(exc):
    raise HTTPException(exc.status_code, exc.code) from exc


def _source_refresh_error_code(exc):
    if isinstance(exc, ProviderRegistryError):
        code = exc.code
        if (isinstance(code, str) and 1 <= len(code) <= 80
                and code[0].islower()
                and all(char.islower() or char.isdigit() or char == "_" for char in code)):
            return code
    if isinstance(exc, OSError):
        return "feed_transport_failed"
    if isinstance(exc, ValueError):
        return "feed_contract_rejected"
    if isinstance(exc, sqlite3.Error):
        return "source_storage_error"
    return "source_refresh_failed"


@app.get("/api/v1/intelligence/providers")
def intelligence_providers(request: Request):
    require_local_operator(request, require_json=False, require_origin=False)
    providers = DEFAULT_REGISTRY.list()
    return {"data": providers, "total": len(providers)}


@app.get("/api/v1/intelligence/sources")
def intelligence_sources(request: Request):
    require_local_operator(request, require_json=False, require_origin=False)
    with get_conn() as conn:
        sources = list_data_sources(conn)
        due = dict(conn.execute("SELECT source_id,due FROM intelligence_source_schedule"))
        budgets = dict(conn.execute("SELECT source_id,remaining FROM nexscope_budget"))
        for source in sources:
            if source["provider_key"] == "nexscope":
                source["paid_calls_remaining"] = budgets.get(source["source_id"], 0)
            source["next_run_epoch"] = due.get(source["source_id"])
    return {"data": sources, "total": len(sources)}


@app.post("/api/v1/intelligence/sources")
def intelligence_source_create(request: Request, body: dict):
    require_local_operator(request)
    try:
        with get_conn() as conn:
            return create_data_source(conn, body)
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.get("/api/v1/intelligence/sources/{source_id}")
def intelligence_source_get(source_id: str, request: Request):
    require_local_operator(request, require_json=False, require_origin=False)
    try:
        with get_conn() as conn:
            return get_data_source(conn, source_id)
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.patch("/api/v1/intelligence/sources/{source_id}/enabled")
def intelligence_source_enabled(source_id: str, request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"enabled"}:
        raise HTTPException(422, "enabled_boolean_required")
    try:
        with get_conn() as conn:
            return set_source_enabled(
                conn, source_id, body["enabled"], now=datetime.now(timezone.utc)
            )
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.delete("/api/v1/intelligence/sources/{source_id}")
def intelligence_source_delete(source_id: str, request: Request):
    require_local_operator(request, require_json=False)
    try:
        with get_conn() as conn:
            return delete_data_source(conn, source_id)
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.get("/api/v1/intelligence/sources/{source_id}/candidates")
def nexscope_candidates(source_id: str, request: Request):
    require_local_operator(request, require_json=False, require_origin=False)
    try:
        with get_conn() as conn:
            return {"data": nexscope_review.pending(conn, source_id)}
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.post("/api/v1/intelligence/sources/{source_id}/candidates")
def nexscope_decision(source_id: str, request: Request, body: dict):
    require_local_operator(request)
    try:
        with get_conn() as conn:
            return nexscope_review.decide(conn, source_id, body)
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.patch("/api/v1/intelligence/sources/{source_id}/schedule")
def intelligence_schedule(source_id: str, request: Request, body: dict):
    require_local_operator(request)
    if set(body) - {"enabled", "paid_calls"} or type(body.get("enabled")) is not bool:
        raise HTTPException(422, "schedule_boolean_required")
    try:
        with get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = get_data_source(conn, source_id)
            if body["enabled"] and (not source["enabled"] or not source["adapter_ready"]):
                raise HTTPException(409, "source_not_ready")
            if source["provider_key"] == "nexscope" and body["enabled"]:
                nexscope_review.authorize(conn, source_id, body.get("paid_calls"))
            elif "paid_calls" in body:
                raise HTTPException(422, "unexpected_paid_calls")
            source_scheduler.configure(conn, source, body["enabled"], datetime.now(timezone.utc))
        return body
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)


@app.post("/api/v1/intelligence/sources/{source_id}/refresh")
def intelligence_source_refresh(source_id: str, request: Request, body: dict | None = None):
    require_local_operator(request, require_json=body is not None)
    if body is not None and (set(body) != {"approve_one_paid_call"} or body["approve_one_paid_call"] is not True):
        raise HTTPException(422, "invalid_paid_approval")
    return _refresh_source(source_id, paid_approved=body is not None)


def _refresh_source(source_id, *, scheduled=False, paid_approved=False):
    try:
        with get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = get_data_source(conn, source_id)
            if not source["enabled"]:
                raise HTTPException(409, "data_source_disabled")
            attempt = source_scheduler.reserve(conn, source, scheduled, datetime.now(timezone.utc))
            if attempt is None:
                return
            paid = source["provider_key"] == "nexscope"
            if paid and scheduled:
                nexscope_review.consume(conn, source_id)
            elif paid and not paid_approved:
                raise HTTPException(403, "nexscope_paid_call_not_approved")
            elif not paid and paid_approved:
                raise HTTPException(422, "unexpected_paid_approval")
            run_id = start_source_run(
                conn, source_id, source["provider_key"], now=datetime.now(timezone.utc)
            )
    except SourceRunConflict as exc:
        raise HTTPException(409, {"code": str(exc)}) from exc
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)

    try:
        with get_conn() as conn:
            result = refresh_data_source(
                conn, source_id, now=datetime.now(timezone.utc), run_id=run_id,
                paid_approved=paid and (scheduled or paid_approved),
            )
            run = finish_source_run(
                conn, run_id, status="success", now=datetime.now(timezone.utc),
                inserted=result["inserted"], unchanged=result["unchanged"],
            )
        reply = {"status": "success", "run": run}
        if "review" in result:
            reply["review"] = result["review"]
        if "completed_orders_created_7d" in result:
            reply["completed_orders_created_7d"] = result["completed_orders_created_7d"]
        return reply
    except Exception as exc:
        conflict = isinstance(exc, SourceRunConflict)
        error_code = "source_run_expired" if conflict else _source_refresh_error_code(exc)
        with get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                """SELECT 1 FROM intelligence_data_source_runs
                   WHERE run_id=? AND status='running'""", (run_id,)
            ).fetchone():
                raise HTTPException(409, {"code": "source_run_expired", "run_id": run_id}) from exc
            if scheduled and not paid:
                source_scheduler.retry(conn, source_id, exc, attempt, datetime.now(timezone.utc))
            finish_source_run(
                conn, run_id, status="failed", now=datetime.now(timezone.utc),
                error_code=error_code,
            )
        status_code = (
            409 if conflict else exc.status_code if isinstance(exc, ProviderRegistryError)
            else 500 if isinstance(exc, sqlite3.Error) else 502
        )
        raise HTTPException(
            status_code, {"code": error_code, "run_id": run_id}
        ) from exc


@app.get("/api/v1/intelligence/sources/{source_id}/runs")
def intelligence_source_runs(
    source_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=100),
):
    require_local_operator(request, require_json=False, require_origin=False)
    try:
        with get_conn() as conn:
            get_data_source(conn, source_id)
            runs = list_source_runs(conn, source_id, limit=limit)
        return {"data": runs, "total": len(runs)}
    except ProviderRegistryError as exc:
        _source_registry_http_error(exc)



@app.get("/api/v1/intelligence/gpt/analyses")
def intelligence_gpt_analyses(request: Request, limit: int = Query(20, ge=1, le=50),
                              offset: int = Query(0, ge=0, le=10000)):
    require_local_operator(request, require_json=False, require_origin=False)
    with get_conn() as conn:
        data = list_gpt_analyses(conn, limit=limit, offset=offset)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@app.get("/api/v1/intelligence/gpt/analyses/{analysis_id}")
def intelligence_gpt_analysis(analysis_id: str, request: Request):
    require_local_operator(request, require_json=False, require_origin=False)
    try:
        with get_conn() as conn:
            data = get_gpt_analysis(conn, analysis_id)
    except ValueError as exc:
        if str(exc) == "analysis_not_found":
            raise HTTPException(404, "analysis_not_found") from None
        if str(exc) == "invalid_identifier":
            raise HTTPException(422, "invalid_identifier") from None
        raise HTTPException(500, "analysis_integrity_error") from None
    return JSONResponse(data, headers={"Cache-Control": "no-store"})



# Account-funded analysis: explicit local operator actions only. No automatic inference.
_chatgpt_operation_lock = Lock()


def _account_action(operation):
    if not _chatgpt_operation_lock.acquire(blocking=False):
        raise HTTPException(409, "chatgpt_account_busy")
    try:
        vault = chatgpt_account.Vault(Path(DB).resolve().parent)
        return JSONResponse(operation(vault), headers={"Cache-Control": "no-store"})
    except chatgpt_account.AccountError as exc:
        code = str(exc)
        if not re.fullmatch(r"[a-z0-9_]{1,80}", code):
            code = "account_operation_failed"
        raise HTTPException(409, code) from None
    except (ValueError, TypeError, OSError, sqlite3.Error, KeyError):
        raise HTTPException(422, "account_operation_failed") from None
    finally:
        _chatgpt_operation_lock.release()


def _account_profile(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise HTTPException(422, "invalid_profile")
    return value


@app.get("/api/v1/intelligence/chatgpt/status")
def intelligence_chatgpt_status(request: Request):
    require_local_operator(request, require_json=False, require_origin=False)

    def read_status(vault):
        with vault.locked():
            return chatgpt_account.public_status(vault.read())
    return _account_action(read_status)


@app.post("/api/v1/intelligence/chatgpt/sign-in")
def intelligence_chatgpt_sign_in(request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"profile"}:
        raise HTTPException(422, "invalid_fields")
    profile = None if body["profile"] is None else _account_profile(body["profile"])
    return _account_action(lambda vault: chatgpt_account.sign_in(vault, profile))


@app.post("/api/v1/intelligence/chatgpt/select")
def intelligence_chatgpt_select(request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"profile"}:
        raise HTTPException(422, "invalid_fields")
    profile = _account_profile(body["profile"])
    return _account_action(lambda vault: chatgpt_account.select_profile(vault, profile))


@app.post("/api/v1/intelligence/chatgpt/sign-out")
def intelligence_chatgpt_sign_out(request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"profile"}:
        raise HTTPException(422, "invalid_fields")
    profile = _account_profile(body["profile"])
    return _account_action(lambda vault: chatgpt_account.sign_out(vault, expected_profile=profile))


@app.post("/api/v1/intelligence/chatgpt/models")
def intelligence_chatgpt_models(request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"profile"}:
        raise HTTPException(422, "invalid_fields")
    profile = _account_profile(body["profile"])
    return _account_action(lambda vault: {"models": chatgpt_account.list_models(vault, profile)})


@app.post("/api/v1/intelligence/chatgpt/analyze")
def intelligence_chatgpt_analyze(request: Request, body: dict):
    require_local_operator(request)
    if set(body) != {"profile", "model", "analysis_type", "limit", "consent"}:
        raise HTTPException(422, "invalid_fields")
    profile = _account_profile(body["profile"])
    model, kind, limit = body["model"], body["analysis_type"], body["limit"]
    if body["consent"] is not True:
        raise HTTPException(422, "explicit_analysis_consent_required")
    if (not isinstance(model, str) or not 1 <= len(model) <= 200
            or any(ord(c) < 32 or ord(c) == 127 for c in model)
            or not isinstance(kind, str) or kind not in chatgpt_account.gpt_analysis.KINDS
            or type(limit) is not int or not 1 <= limit <= 50):
        raise HTTPException(422, "invalid_analysis_request")

    def run(vault):
        saved = chatgpt_account.analyze(
            vault, DB, model=model, analysis_type=kind, limit=limit,
            expected_profile=profile, license_check=_lic.is_allowed)
        return {"analysis_id": saved["analysis_id"]}
    return _account_action(run)


@app.api_route("/api/v1/{legacy_path:path}",
               methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
               include_in_schema=False)
def legacy_unavailable(legacy_path: str):
    raise HTTPException(503, "Legacy analysis disabled: verified data required")
