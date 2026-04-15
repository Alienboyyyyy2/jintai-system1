"""
attendance.py - 勤怠管理エンドポイント
差分表示・修正・コメント・現場フィルタリング
"""
import json
from datetime import datetime, date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from pydantic import BaseModel
from backend.database import get_db
from backend.models import (
    AttendanceRecord, AttendanceDiff, User, Site, Schedule,
    ApprovalStatus, DiffStatus, AuditLog, MonthClose, UserRole
)
from backend.auth import get_current_user

router = APIRouter(prefix="/api/attendance", tags=["attendance"])


class DiffActionRequest(BaseModel):
    action: str  # correct / approve / comment
    correction_value: Optional[str] = None
    comment: Optional[str] = None


class ManualUpdateRequest(BaseModel):
    actual_in: Optional[str] = None   # "HH:MM"
    actual_out: Optional[str] = None  # "HH:MM"
    actual_break_minutes: Optional[int] = None
    reason: str  # 修正理由（必須）


@router.get("")
async def list_attendance(
    site_id: Optional[int] = None,
    year_month: Optional[str] = None,  # YYYY-MM
    has_diff_only: bool = False,
    approval_status: Optional[str] = None,
    user_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    勤怠一覧取得
    - 現場フィルタ対応
    - 差分のみフィルタ対応
    - 一般ユーザーは自分のみ閲覧可
    """
    query = select(AttendanceRecord, User.name.label("user_name"), User.employee_code).join(
        User, AttendanceRecord.user_id == User.id
    )

    # 権限フィルタ
    if current_user.role == UserRole.STAFF:
        query = query.where(AttendanceRecord.user_id == current_user.id)
    elif current_user.role == UserRole.SITE_MANAGER:
        if current_user.site_id:
            query = query.join(User, AttendanceRecord.user_id == User.id, isouter=True)
            query = query.where(User.site_id == current_user.site_id)

    # 現場フィルタ
    if site_id and current_user.role == UserRole.ADMIN:
        query = query.where(User.site_id == site_id)

    # ユーザーフィルタ
    if user_id and current_user.role != UserRole.STAFF:
        query = query.where(AttendanceRecord.user_id == user_id)

    # 年月フィルタ
    if year_month:
        try:
            ym = datetime.strptime(year_month, "%Y-%m")
            month_start = date(ym.year, ym.month, 1)
            if ym.month == 12:
                month_end = date(ym.year + 1, 1, 1)
            else:
                month_end = date(ym.year, ym.month + 1, 1)
            query = query.where(
                AttendanceRecord.work_date >= month_start,
                AttendanceRecord.work_date < month_end,
            )
        except ValueError:
            raise HTTPException(400, "年月形式が不正です（例：2024-04）")

    # 差分フィルタ
    if has_diff_only:
        query = query.where(AttendanceRecord.has_diff == True)

    # 承認ステータスフィルタ
    if approval_status:
        query = query.where(AttendanceRecord.approval_status == approval_status)

    query = query.order_by(AttendanceRecord.work_date.desc(), AttendanceRecord.user_id)

    result = await db.execute(query)
    rows = result.all()

    # 差分詳細を一括取得
    att_ids = [r[0].id for r in rows]
    diffs_by_att: dict[int, list] = {}
    if att_ids:
        diff_result = await db.execute(
            select(AttendanceDiff).where(AttendanceDiff.attendance_id.in_(att_ids))
        )
        for d in diff_result.scalars().all():
            diffs_by_att.setdefault(d.attendance_id, []).append(d)

    records = []
    for att, user_name, employee_code in rows:
        att_diffs = diffs_by_att.get(att.id, [])
        records.append({
            "id": att.id,
            "user_id": att.user_id,
            "user_name": user_name,
            "employee_code": employee_code,
            "work_date": att.work_date.isoformat(),
            "actual_in": att.actual_in.strftime("%H:%M") if att.actual_in else None,
            "actual_out": att.actual_out.strftime("%H:%M") if att.actual_out else None,
            "actual_break_minutes": att.actual_break_minutes,
            "actual_work_minutes": att.actual_work_minutes,
            "scheduled_in": att.scheduled_in.strftime("%H:%M") if att.scheduled_in else None,
            "scheduled_out": att.scheduled_out.strftime("%H:%M") if att.scheduled_out else None,
            "has_diff": att.has_diff,
            "diff_count": att.diff_count,
            "diffs": [
                {
                    "id": d.id,
                    "diff_type": d.diff_type.value,
                    "diff_minutes": d.diff_minutes,
                    "description": d.description,
                    "status": d.status.value,
                    "comment": d.comment,
                }
                for d in att_diffs
            ],
            "approval_status": att.approval_status.value,
            "is_locked": att.is_locked,
        })

    return records


@router.get("/{attendance_id}")
async def get_attendance(
    attendance_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """勤怠詳細取得"""
    result = await db.execute(
        select(AttendanceRecord).where(AttendanceRecord.id == attendance_id)
    )
    att = result.scalar_one_or_none()
    if not att:
        raise HTTPException(404, "勤怠レコードが見つかりません")

    # 閲覧権限チェック
    if current_user.role == UserRole.STAFF and att.user_id != current_user.id:
        raise HTTPException(403, "他のユーザーの勤怠は閲覧できません")

    diff_result = await db.execute(
        select(AttendanceDiff).where(AttendanceDiff.attendance_id == attendance_id)
    )
    diffs = diff_result.scalars().all()

    return {
        "id": att.id,
        "user_id": att.user_id,
        "work_date": att.work_date.isoformat(),
        "actual_in": att.actual_in.isoformat() if att.actual_in else None,
        "actual_out": att.actual_out.isoformat() if att.actual_out else None,
        "actual_break_minutes": att.actual_break_minutes,
        "actual_work_minutes": att.actual_work_minutes,
        "scheduled_in": att.scheduled_in.isoformat() if att.scheduled_in else None,
        "scheduled_out": att.scheduled_out.isoformat() if att.scheduled_out else None,
        "has_diff": att.has_diff,
        "diffs": [
            {
                "id": d.id,
                "diff_type": d.diff_type.value,
                "diff_minutes": d.diff_minutes,
                "description": d.description,
                "status": d.status.value,
                "comment": d.comment,
                "correction_value": d.correction_value,
                "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
            }
            for d in diffs
        ],
        "approval_status": att.approval_status.value,
        "is_locked": att.is_locked,
    }


@router.patch("/{attendance_id}/diff/{diff_id}")
async def handle_diff_action(
    attendance_id: int,
    diff_id: int,
    body: DiffActionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    差分対応アクション
    - correct: 修正（現場責任者以上）
    - approve: 承認（現場責任者以上）
    - comment: コメント記録（全ユーザー）
    """
    att_result = await db.execute(
        select(AttendanceRecord).where(AttendanceRecord.id == attendance_id)
    )
    att = att_result.scalar_one_or_none()
    if not att:
        raise HTTPException(404, "勤怠レコードが見つかりません")

    if att.is_locked and current_user.role != UserRole.ADMIN:
        raise HTTPException(403, "締め処理済みのため修正できません（管理者のみ可能）")

    diff_result = await db.execute(
        select(AttendanceDiff).where(
            AttendanceDiff.id == diff_id,
            AttendanceDiff.attendance_id == attendance_id,
        )
    )
    diff = diff_result.scalar_one_or_none()
    if not diff:
        raise HTTPException(404, "差分レコードが見つかりません")

    old_status = diff.status.value

    if body.action == "correct":
        if current_user.role == UserRole.STAFF:
            raise HTTPException(403, "修正は現場責任者以上の権限が必要です")
        if not body.correction_value:
            raise HTTPException(400, "修正値を入力してください")
        diff.status = DiffStatus.CORRECTED
        diff.correction_value = body.correction_value
        diff.comment = body.comment
        diff.resolved_by = current_user.id
        diff.resolved_at = datetime.utcnow()

    elif body.action == "approve":
        if current_user.role == UserRole.STAFF:
            raise HTTPException(403, "承認は現場責任者以上の権限が必要です")
        diff.status = DiffStatus.APPROVED
        diff.comment = body.comment
        diff.resolved_by = current_user.id
        diff.resolved_at = datetime.utcnow()

    elif body.action == "comment":
        if not body.comment:
            raise HTTPException(400, "コメントを入力してください")
        diff.status = DiffStatus.COMMENTED
        diff.comment = body.comment

    else:
        raise HTTPException(400, f"不明なアクションです: {body.action}（correct / approve / comment）")

    # 全差分が解決済みか確認
    all_diffs_result = await db.execute(
        select(AttendanceDiff).where(AttendanceDiff.attendance_id == attendance_id)
    )
    all_diffs = all_diffs_result.scalars().all()
    unresolved = [d for d in all_diffs if d.status == DiffStatus.PENDING]
    att.has_diff = len(unresolved) > 0
    att.diff_count = len(unresolved)

    # 監査ログ
    log = AuditLog(
        user_id=current_user.id,
        action=f"diff_{body.action}",
        target_type="attendance_diff",
        target_id=diff_id,
        old_value=json.dumps({"status": old_status}),
        new_value=json.dumps({
            "status": diff.status.value,
            "comment": body.comment,
            "correction": body.correction_value,
        }, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "message": "差分対応を記録しました"}


@router.patch("/{attendance_id}/manual")
async def manual_update(
    attendance_id: int,
    body: ManualUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """手動時刻修正（現場責任者以上）"""
    if current_user.role == UserRole.STAFF:
        raise HTTPException(403, "手動修正は現場責任者以上の権限が必要です")

    att_result = await db.execute(
        select(AttendanceRecord).where(AttendanceRecord.id == attendance_id)
    )
    att = att_result.scalar_one_or_none()
    if not att:
        raise HTTPException(404, "勤怠レコードが見つかりません")

    if att.is_locked and current_user.role != UserRole.ADMIN:
        raise HTTPException(403, "締め処理済みのため修正できません（管理者のみ可能）")

    old_value = {
        "actual_in": att.actual_in.isoformat() if att.actual_in else None,
        "actual_out": att.actual_out.isoformat() if att.actual_out else None,
        "break_minutes": att.actual_break_minutes,
    }

    if body.actual_in:
        try:
            t = datetime.strptime(body.actual_in, "%H:%M").time()
            att.actual_in = datetime.combine(att.work_date, t)
        except ValueError:
            raise HTTPException(400, "出勤時刻の形式が不正です（例：09:00）")

    if body.actual_out:
        try:
            t = datetime.strptime(body.actual_out, "%H:%M").time()
            att.actual_out = datetime.combine(att.work_date, t)
        except ValueError:
            raise HTTPException(400, "退勤時刻の形式が不正です（例：18:00）")

    if body.actual_break_minutes is not None:
        if body.actual_break_minutes < 0:
            raise HTTPException(400, "休憩時間は0以上の値を入力してください")
        att.actual_break_minutes = body.actual_break_minutes

    # 実労働時間再計算
    if att.actual_in and att.actual_out:
        total = int((att.actual_out - att.actual_in).total_seconds() / 60)
        att.actual_work_minutes = max(0, total - att.actual_break_minutes)

    log = AuditLog(
        user_id=current_user.id,
        action="manual_update",
        target_type="attendance_record",
        target_id=attendance_id,
        old_value=json.dumps(old_value, ensure_ascii=False),
        new_value=json.dumps({
            "actual_in": body.actual_in,
            "actual_out": body.actual_out,
            "break_minutes": body.actual_break_minutes,
            "reason": body.reason,
        }, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "message": "勤怠時刻を修正しました"}
