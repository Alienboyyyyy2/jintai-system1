"""
punch.py - 打刻エンドポイント（最重要・最軽量設計）

■ 設計方針：
- 最小限のデータ保存のみ（差分計算は一切しない）
- 差分計算はキューに委譲（非同期）
- 目標レスポンス時間：0.1秒以内
- 同時アクセス時も詰まらない設計
"""
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, field_validator
from backend.database import get_db
from backend.models import PunchRecord, PunchType, User, AuditLog
from backend.auth import get_current_user

router = APIRouter(prefix="/api/punch", tags=["punch"])


class PunchRequest(BaseModel):
    punch_type: str  # "in" / "out" / "break_start" / "break_end"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    device_id: Optional[str] = None

    @field_validator("punch_type")
    @classmethod
    def validate_punch_type(cls, v):
        valid = {t.value for t in PunchType}
        if v not in valid:
            raise ValueError(f"打刻種別が不正です。有効な値: {valid}")
        return v


class PunchResponse(BaseModel):
    success: bool
    punch_id: int
    punch_time: str
    punch_type: str
    message: str


@router.post("", response_model=PunchResponse)
async def create_punch(
    body: PunchRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    打刻エンドポイント（0.1秒以内レスポンス目標）

    処理内容（最小限）:
    1. PunchRecord 保存
    2. AuditLog 保存
    3. レスポンス返却（差分計算はワーカーが後処理）
    """
    now = datetime.now(timezone.utc)

    # ─── 打刻レコード保存（最小限データのみ）───────────
    punch = PunchRecord(
        user_id=current_user.id,
        punch_time=now,
        punch_type=PunchType(body.punch_type),
        source="app",
        latitude=body.latitude,
        longitude=body.longitude,
        device_id=body.device_id,
        is_processed=False,  # ワーカーが後処理
    )
    db.add(punch)
    await db.flush()  # IDを取得

    # ─── 監査ログ（非同期セッション内で完結）──────────
    log = AuditLog(
        user_id=current_user.id,
        action="punch",
        target_type="punch_record",
        target_id=punch.id,
        new_value=f'{{"type": "{body.punch_type}", "time": "{now.isoformat()}"}}',
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent", "")[:200],
    )
    db.add(log)

    # コミット（ここまでで打刻完了）
    await db.commit()

    type_labels = {
        "in": "出勤",
        "out": "退勤",
        "break_start": "休憩開始",
        "break_end": "休憩終了",
    }

    return PunchResponse(
        success=True,
        punch_id=punch.id,
        punch_time=now.strftime("%Y-%m-%d %H:%M:%S"),
        punch_type=body.punch_type,
        message=f"{type_labels.get(body.punch_type, '打刻')}しました（{now.strftime('%H:%M')}）",
    )


@router.get("/today")
async def get_today_punches(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """本日の打刻一覧取得"""
    from datetime import date, timedelta
    today = date.today()
    result = await db.execute(
        select(PunchRecord)
        .where(
            PunchRecord.user_id == current_user.id,
            PunchRecord.punch_time >= datetime.combine(today, datetime.min.time()),
        )
        .order_by(PunchRecord.punch_time)
    )
    punches = result.scalars().all()
    return [
        {
            "id": p.id,
            "punch_time": p.punch_time.strftime("%H:%M"),
            "punch_type": p.punch_type.value,
        }
        for p in punches
    ]


@router.get("/status")
async def get_punch_status(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """現在の打刻状態（最後の打刻種別）"""
    from datetime import date
    today = date.today()
    result = await db.execute(
        select(PunchRecord)
        .where(
            PunchRecord.user_id == current_user.id,
            PunchRecord.punch_time >= datetime.combine(today, datetime.min.time()),
        )
        .order_by(PunchRecord.punch_time.desc())
        .limit(1)
    )
    last_punch = result.scalar_one_or_none()

    if not last_punch:
        return {"status": "not_started", "label": "未打刻", "next_action": "in"}

    status_map = {
        "in": {"status": "working", "label": "出勤中", "next_action": "out"},
        "break_start": {"status": "on_break", "label": "休憩中", "next_action": "break_end"},
        "break_end": {"status": "working", "label": "出勤中", "next_action": "out"},
        "out": {"status": "done", "label": "退勤済", "next_action": None},
    }
    return status_map.get(last_punch.punch_type.value, {"status": "unknown", "label": "不明", "next_action": None})
