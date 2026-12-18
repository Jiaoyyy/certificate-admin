"""Assembly and shared API error contract."""
import logging
import sqlite3
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import db, read, seed, write


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    seed.seed()
    yield


app = FastAPI(title="证书管理", lifespan=lifespan)
common = {"q", "sort", "order", "course_id"}
allowed = {
    "/api/certificates": common | {"page", "page_size"},
    "/api/certificates/export": common,
}


async def check_query(request: Request):
    keys = request.query_params
    if set(keys) - allowed.get(request.scope["route"].path, set()):
        raise HTTPException(422, "存在不支持的查询参数")


for router in (read.router, write.router):
    app.include_router(router, prefix="/api", dependencies=[Depends(check_query)])


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": "请求参数格式错误"}, status_code=422)


@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, exc: sqlite3.Error):
    if getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return JSONResponse({"detail": "数据库繁忙，请重试"}, status_code=503)
    logging.exception("Database error")
    return JSONResponse({"detail": "数据库操作失败"}, status_code=500)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    logging.exception("Unexpected API error")
    return JSONResponse({"detail": "服务异常，请稍后重试"}, status_code=500)
