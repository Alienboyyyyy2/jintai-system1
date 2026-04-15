"""
dashboard.py - ダッシュボード・通知・統計
"""
from datetime import datetime, date, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from backend.database import get_db
from backend.models import (
    AttendanceRecord, AttendanceDiff, PunchRecord, User, Notification,
    ApprovalStatus, DiffStatus, UserRole
)
from backend.auth import get_current_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
async def get_dashboard_summary(
    site_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    ダッシュボードサマリー
    - 差分件数
    - 未処理数
    - 当日打刻状況
    """
    today = date.today()
    current_month = today.strftime("%Y-%m")

    # 権限に応じたフィルタ設定
    user_filter = True  # SQLAlchemy True
    if current_user.role == UserRole.STAFF:
        user_filter = (AttendanceRecord.user_id == current_user.id)
    elif current_user.role == UserRole.SITE_MANAGER and current_user.site_id:
        # サブクエリで同現場のユーザーに絞る
        pass  # 簡略化

    # ── 差分件数（当月）
    diff_count_result = await db.execute(
        select(func.count(AttendanceRecord.id))
        .where(
            AttendanceRecord.has_diff == True,
            AttendanceRecord.work_date >= date(today.year, today.month, 1),
        )
    )
    diff_count = diff_count_result.scalar() or 0

    # ── 未処理差分件数
    pending_diff_result = await db.execute(
        select(func.count(AttendanceDiff.id))
        .join(AttendanceRecord, AttendanceDiff.attendance_id == AttendanceRecord.id)
        .where(
            AttendanceDiff.status == DiffStatus.PENDING,
            AttendanceRecord.work_date >= date(today.year, today.month, 1),
        )
    )
    pending_diff_count = pending_diff_result.scalar() or 0

    # ── 承認待ち件数
    pending_approval_result = await db.execute(
        select(func.count(AttendanceRecord.id))
        .where(
            AttendanceRecord.approval_status.in_([
                ApprovalStatus.DRAFT, ApprovalStatus.SITE_APPROVED
            ]),
            AttendanceRecord.work_date >= date(today.year, today.month, 1),
            AttendanceRecord.is_locked == False,
        )
    )
    pending_approval_count = pending_approval_result.scalar() or 0

    # ── 当日打刻状況
    today_punches_result = await db.execute(
        select(PunchRecord, User.name.label("user_name"))
        .join(User, PunchRecord.user_id == User.id)
        .where(
            PunchRecord.punch_time >= datetime.combine(today, datetime.min.time()),
        )
        .order_by(PunchRecord.punch_time.desc())
        .limit(20)
    )
    today_punches = today_punches_result.all()

    # 当日出勤人数
    today_users_result = await db.execute(
        select(func.count(func.distinct(PunchRecord.user_id)))
        .where(
            PunchRecord.punch_time >= datetime.combine(today, datetime.min.time()),
            PunchRecord.punch_type == "in",
        )
    )
    today_in_count = today_users_result.scalar() or 0

    # 当日退勤人数
    today_out_result = await db.execute(
        select(func.count(func.distinct(PunchRecord.user_id)))
        .where(
            PunchRecord.punch_time >= datetime.combine(today, datetime.min.time()),
            PunchRecord.punch_type == "out",
        )
    )
    today_out_count = today_out_result.scalar() or 0

    # ── 直近7日間の差分推移
    weekly_diffs = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        cnt_result = await db.execute(
            select(func.count(AttendanceRecord.id))
            .where(
                AttendanceRecord.work_date == d,
                AttendanceRecord.has_diff == True,
            )
        )
        weekly_diffs.append({
            "date": d.isoformat(),
            "day": ["月", "火", "水", "木", "金", "土", "日"][d.weekday()],
            "diff_count": cnt_result.scalar() or 0,
        })

    return {
        "today": today.isoformat(),
        "stats": {
            "diff_count_this_month": diff_count,
            "pending_diff_count": pending_diff_count,
            "pending_approval_count": pending_approval_count,
            "today_in_count": today_in_count,
            "today_out_count": today_out_count,
        },
        "today_punches": [
            {
                "user_name": name,
                "punch_time": p.punch_time.strftime("%H:%M"),
                "punch_type": p.punch_type.value,
                "type_label": {"in": "出勤", "out": "退勤", "break_start": "休憩開始", "break_end": "休憩終了"}.get(p.punch_type.value, ""),
            }
            for p, name in today_punches
        ],
        "weekly_diff_trend": weekly_diffs,
    }


@router.get("/notifications")
async def get_notifications(
    unread_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """通知一覧取得"""
    query = select(Notification).where(
        Notification.user_id == current_user.id
    ).order_by(Notification.created_at.desc()).limit(50)

    if unread_only:
        query = query.where(Notification.is_read == False)

    result = await db.execute(query)
    notifs = result.scalars().all()

    return [
        {
            "id": n.id,
            "type": n.notification_type,
            "title": n.title,
            "message": n.message,
            "link": n.link,
            "is_read": n.is_read,
            "created_at": n.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for n in notifs
    ]


@router.post("/notifications/{notif_id}/read")
async def mark_notification_read(
    notif_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """通知を既読にする"""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notif_id,
            Notification.user_id == current_user.id,
        )
    )
    notif = result.scalar_one_or_none()
    if notif:
        notif.is_read = True
        await db.commit()
    return {"success": True}


@router.post("/notifications/read-all")
async def mark_all_read(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """全通知を既読"""
    result = await db.execute(
        select(Notification).where(
            Notification.user_id == current_user.id,
            Notification.is_read == False,
        )
    )
    for n in result.scalars().all():
        n.is_read = True
    await db.commit()
    return {"success": True}
