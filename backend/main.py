"""
main.py - 人材派遣向け勤怠差分チェックシステム
FastAPI エントリポイント

■ アーキテクチャ方針:
- 打刻: 超軽量 (0.1秒以内)
- 差分計算: 非同期バックグラウンド
- DB: SQLite + WAL (本番は PostgreSQL に切り替え可)
- 同時アクセス: asyncio + skip_locked でキュー詰まり防止
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import init_db
from backend.workers.queue_worker import worker

# ルーター
from backend.routers.auth_router import router as auth_router
from backend.routers.punch import router as punch_router
from backend.routers.attendance import router as attendance_router
from backend.routers.approval import router as approval_router
from backend.routers.csv_import import router as csv_router
from backend.routers.export import router as export_router
from backend.routers.dashboard import router as dashboard_router
from backend.routers.users import (
    router as users_router,
    public_users_router,
    sites_router,
    companies_router,
)
from backend.routers.audit import router as audit_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """起動・終了時処理"""
    logger.info("Initializing database...")
    await init_db()
    logger.info("Starting background queue worker...")
    await worker.start()

    # 毎日深夜2時にバックアップタスクをスケジュール
    asyncio.create_task(_schedule_daily_backup())

    logger.info("🚀 Attendance System started successfully")
    yield

    logger.info("Stopping queue worker...")
    await worker.stop()
    logger.info("System shutdown complete")


async def _schedule_daily_backup():
    """毎日自動バックアップ"""
    from datetime import datetime, time
    import json
    from backend.database import AsyncSessionLocal
    from backend.models import TaskQueue, TaskStatus

    while True:
        now = datetime.now()
        # 翌日02:00まで待機
        next_backup = datetime.combine(
            now.date() if now.hour < 2 else (now + __import__("datetime").timedelta(days=1)).date(),
            time(2, 0)
        )
        wait_seconds = (next_backup - now).total_seconds()
        await asyncio.sleep(max(wait_seconds, 3600))

        async with AsyncSessionLocal() as db:
            task = TaskQueue(
                task_type="backup",
                payload=json.dumps({"triggered_by": "scheduler"}),
                status=TaskStatus.PENDING,
            )
            db.add(task)
            await db.commit()
        logger.info("Daily backup task scheduled")


app = FastAPI(
    title="人材派遣 勤怠差分チェックシステム",
    description="打刻・差分検知・承認フロー・CSV取り込み対応",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS ──────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 本番では適切なオリジンに制限
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── グローバルエラーハンドラー ──────────────────────────
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled error: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "サーバー内部エラーが発生しました。管理者にお問い合わせください。"},
    )


# ── ルーター登録 ──────────────────────────────────
app.include_router(auth_router)
app.include_router(punch_router)
app.include_router(attendance_router)
app.include_router(approval_router)
app.include_router(csv_router)
app.include_router(export_router)
app.include_router(dashboard_router)
app.include_router(users_router)
app.include_router(public_users_router)
app.include_router(sites_router)
app.include_router(companies_router)
app.include_router(audit_router)


# ── ヘルスチェック ──────────────────────────────────
@app.get("/api/health")
async def health():
    return {"status": "ok", "message": "勤怠差分チェックシステム 稼働中"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket connected")
    try:
        while True:
            await websocket.send_text("update")
            await asyncio.sleep(10)
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception:
        logger.exception("WebSocket error/disconnected")


# ── フロントエンド配信 ──────────────────────────────────
frontend_path = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.exists(frontend_path):
    @app.get("/")
    async def root():
        return FileResponse(os.path.join(frontend_path, "index.html"))

    @app.get("/{path:path}")
    async def catch_all(path: str):
        full_path = os.path.join(frontend_path, path)
        if os.path.isfile(full_path):
            return FileResponse(full_path)
        return FileResponse(os.path.join(frontend_path, "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info",
    )
