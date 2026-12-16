"""仅在回环地址运行的 BP 问答接口。"""

import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from kpl_core.lanes import current_lanes

from .draft.checks import LaneCheck
from .model import store as model_store
from .model.connection import PROVIDER_URLS, CoachError, ModelConnection, normalize_base_url, probe_connection
from .schemas import ChatAnswer, ChatRequest, DraftReviewRequest, PairReviewRequest, ReviewInputs
from .services.analysis import AnalysisRequest, BPAnalysis, analyze
from .services.coach import consult
from .services.stream import chat_frames

app = FastAPI(title="KPL-BPMind 本地问答")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")
async def check_local_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin is not None and not re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?", origin):
        return JSONResponse(status_code=403, content={"detail": "仅支持本机页面调用。"})
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "BP 局面或消息格式无效，请刷新后重试。"})


@app.exception_handler(CoachError)
async def coach_error(request: Request, error: CoachError) -> JSONResponse:
    return JSONResponse(status_code=error.status, content={"detail": str(error)})


def panel_connection(request: Request) -> ModelConnection:
    provider = request.headers.get("x-bpmind-provider")
    model = request.headers.get("x-bpmind-model")
    raw_base_url = request.headers.get("x-bpmind-base-url")
    authorization = request.headers.get("authorization")
    if provider not in PROVIDER_URLS or not model or not re.fullmatch(r"[!-~]{1,160}", model):
        raise HTTPException(422, "请选择支持的服务商并填写有效模型 ID。")
    try:
        base_url = normalize_base_url(raw_base_url) if raw_base_url is not None else PROVIDER_URLS[provider]
    except ValueError:
        raise HTTPException(422, "请填写有效的 API 地址（以 http:// 或 https:// 开头）。") from None
    key = re.fullmatch(r"Bearer ([!-~]{1,2048})", authorization or "")
    if not key:
        raise HTTPException(422, "请填写有效的 API Key。")
    return ModelConnection(provider, model, key[1], base_url)


@app.post("/api/ai/connection/test")
async def test_connection(request: Request):
    expected = request.headers.get("x-bpmind-connection")
    if expected:
        await probe_connection(saved_connection(request))
        return {"available": True, "connection": model_store.current(expected).public()}
    connection = panel_connection(request)
    await probe_connection(connection)
    return {"available": True, "connection": model_store.save(connection).public()}


@app.post("/api/ai/connection/restore-key")
async def restore_key(request: Request):
    if request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403, "请从当前本机页面读取已保存的 API Key。")
    if not request.headers.get("x-bpmind-connection"):
        raise HTTPException(422, "请先恢复已保存的连接。")
    connection = saved_connection(request)
    return JSONResponse({"apiKey": connection.api_key}, headers={"Cache-Control": "no-store"})


@app.get("/api/ai/lanes")
def draft_lanes():
    """与本手推荐、分路核对共用上海决策日和已校验的年度样本。"""
    before = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    try:
        annual = current_lanes(before)
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(503, "年度分路数据暂不可用。") from error
    return JSONResponse({"annual": annual, "decisionDate": before.isoformat()}, headers={"Cache-Control": "no-store"})


@app.get("/api/ai/status")
async def status():
    saved = model_store.load()
    return {"available": True, "connection": saved.public()} if saved else {"available": False}


@app.delete("/api/ai/connection", status_code=204)
async def delete_connection(request: Request):
    expected = request.headers.get("x-bpmind-connection")
    if not expected:
        raise HTTPException(422, "请选择要删除的已保存连接。")
    model_store.forget(expected)


def reject_connection_overrides(request: Request) -> None:
    if any(name in request.headers for name in ("authorization", "x-bpmind-model", "x-bpmind-provider", "x-bpmind-base-url")):
        raise HTTPException(422, "请通过模型连接面板测试并保存配置后再使用 AI。")


def saved_connection(request: Request) -> ModelConnection:
    reject_connection_overrides(request)
    return model_store.current(request.headers.get("x-bpmind-connection")).connection


@app.post("/api/ai/analysis", summary="BP Analysis", response_model_exclude_unset=True)
async def bp_analysis(request: Request, payload: AnalysisRequest) -> BPAnalysis:
    reject_connection_overrides(request)
    connection = None
    if payload.recommendations and payload.context.legal_heroes:
        connection = model_store.current(request.headers.get("x-bpmind-connection")).connection
    return await analyze(payload, connection)


@app.post("/api/ai/chat", response_model=ChatAnswer, response_model_exclude_unset=True,
          responses={200: {"content": {"application/x-ndjson": {"schema": {"type": "string"}}}}})
async def chat(
    request: Request, payload: ChatRequest | LaneCheck | PairReviewRequest | DraftReviewRequest,
) -> ChatAnswer | StreamingResponse:
    reject_connection_overrides(request)
    expected = request.headers.get("x-bpmind-connection")

    def connect():
        if request.headers.get("x-bpmind-local-only") == "1":
            raise CoachError(503, "这个问题需要先在「AI 辅助」连接模型。")
        if isinstance(payload, ReviewInputs) and not expected:
            raise CoachError(503, "评审需要明确指定当前连接。")
        return model_store.current(expected).connection

    if "application/x-ndjson" in request.headers.get("accept", "").lower():
        return StreamingResponse(chat_frames(payload, connect), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    return await consult(payload, connect)
