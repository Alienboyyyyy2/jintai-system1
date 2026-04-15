"""
approval.py - 承認フロー + 月末締め処理
フロー: 現場責任者 → 本社 → 確定（ロック）
"""
import json
from datetime import datetime, date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, update
from pydantic import BaseModel
from backend.database import get_db
from backend.models import (
    AttendanceRecord, ApprovalHistory, ApprovalStatus,
    MonthClose, User, UserRole, AuditLog, Site
)
from backend.auth import get_current_user, require_site_manager, require_admin

router = APIRouter(prefix="/api/approval", tags=["approval"])


class ApprovalRequest(BaseModel):
    attendance_ids: list[int]
    comment: Optional[str] = None


class MonthCloseRequest(BaseModel):
    site_id: int
    year_month: str  # YYYY-MM
    note: Optional[str] = None


@router.post("/site-approve")
async def site_approve(
    body: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """
    現場責任者承認
    DRAFT → SITE_APPROVED
    """
    result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.id.in_(body.attendance_ids),
            AttendanceRecord.approval_status == ApprovalStatus.DRAFT,
            AttendanceRecord.is_locked == False,
        )
    )
    records = result.scalars().all()

    if not records:
        raise HTTPException(400, "承認対象の勤怠レコードが見つかりません（既に承認済みまたはロック済みの可能性があります）")

    approved_ids = []
    for att in records:
        att.approval_status = ApprovalStatus.SITE_APPROVED
        att.site_approved_by = current_user.id
        att.site_approved_at = datetime.utcnow()

        history = ApprovalHistory(
            attendance_id=att.id,
            approver_id=current_user.id,
            approver_role=current_user.role.value,
            action="site_approve",
            comment=body.comment,
        )
        db.add(history)
        approved_ids.append(att.id)

    log = AuditLog(
        user_id=current_user.id,
        action="site_approve",
        target_type="attendance_record",
        new_value=json.dumps({"ids": approved_ids, "comment": body.comment}, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "approved_count": len(records), "message": f"{len(records)}件を現場承認しました"}


@router.post("/hq-approve")
async def hq_approve(
    body: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    本社承認
    SITE_APPROVED → HQ_APPROVED
    """
    result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.id.in_(body.attendance_ids),
            AttendanceRecord.approval_status == ApprovalStatus.SITE_APPROVED,
            AttendanceRecord.is_locked == False,
        )
    )
    records = result.scalars().all()

    if not records:
        raise HTTPException(400, "本社承認対象の勤怠レコードが見つかりません（現場承認が完了していない可能性があります）")

    approved_ids = []
    for att in records:
        att.approval_status = ApprovalStatus.HQ_APPROVED
        att.hq_approved_by = current_user.id
        att.hq_approved_at = datetime.utcnow()

        history = ApprovalHistory(
            attendance_id=att.id,
            approver_id=current_user.id,
            approver_role=current_user.role.value,
            action="hq_approve",
            comment=body.comment,
        )
        db.add(history)
        approved_ids.append(att.id)

    log = AuditLog(
        user_id=current_user.id,
        action="hq_approve",
        target_type="attendance_record",
        new_value=json.dumps({"ids": approved_ids}, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "approved_count": len(records), "message": f"{len(records)}件を本社承認しました"}


@router.post("/finalize")
async def finalize(
    body: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    最終確定（HQ_APPROVED → FINALIZED）
    確定後はデータロック
    """
    result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.id.in_(body.attendance_ids),
            AttendanceRecord.approval_status == ApprovalStatus.HQ_APPROVED,
        )
    )
    records = result.scalars().all()

    if not records:
        raise HTTPException(400, "確定対象の勤怠レコードが見つかりません（本社承認が完了していない可能性があります）")

    finalized_ids = []
    for att in records:
        att.approval_status = ApprovalStatus.FINALIZED
        att.finalized_at = datetime.utcnow()
        att.is_locked = True  # データロック

        history = ApprovalHistory(
            attendance_id=att.id,
            approver_id=current_user.id,
            approver_role=current_user.role.value,
            action="finalize",
            comment=body.comment,
        )
        db.add(history)
        finalized_ids.append(att.id)

    log = AuditLog(
        user_id=current_user.id,
        action="finalize",
        target_type="attendance_record",
        new_value=json.dumps({"ids": finalized_ids}, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "finalized_count": len(records), "message": f"{len(records)}件を確定・ロックしました"}


@router.post("/reject")
async def reject(
    body: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """承認差し戻し"""
    if not body.comment:
        raise HTTPException(400, "差し戻し時はコメント（理由）を入力してください")

    result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.id.in_(body.attendance_ids),
            AttendanceRecord.is_locked == False,
        )
    )
    records = result.scalars().all()

    for att in records:
        att.approval_status = ApprovalStatus.DRAFT
        att.site_approved_by = None
        att.site_approved_at = None
        att.hq_approved_by = None
        att.hq_approved_at = None

        history = ApprovalHistory(
            attendance_id=att.id,
            approver_id=current_user.id,
            approver_role=current_user.role.value,
            action="reject",
            comment=body.comment,
        )
        db.add(history)

    await db.commit()
    return {"success": True, "message": f"{len(records)}件を差し戻しました"}


@router.get("/{attendance_id}/history")
async def get_approval_history(
    attendance_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """承認履歴取得"""
    result = await db.execute(
        select(ApprovalHistory, User.name.label("approver_name"))
        .join(User, ApprovalHistory.approver_id == User.id)
        .where(ApprovalHistory.attendance_id == attendance_id)
        .order_by(ApprovalHistory.created_at)
    )
    rows = result.all()

    action_labels = {
        "site_approve": "現場承認",
        "hq_approve": "本社承認",
        "finalize": "確定",
        "reject": "差し戻し",
        "comment": "コメント",
    }

    return [
        {
            "id": h.id,
            "action": h.action,
            "action_label": action_labels.get(h.action, h.action),
            "approver_name": name,
            "approver_role": h.approver_role,
            "comment": h.comment,
            "created_at": h.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for h, name in rows
    ]


# ─────────────────────────────────────────
# 月末締め処理
# ─────────────────────────────────────────

@router.post("/month-close")
async def month_close(
    body: MonthCloseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    月末締めボタン
    - 指定月の勤怠を全てロック
    - 締め後の修正は管理者のみ可能
    """
    try:
        ym = datetime.strptime(body.year_month, "%Y-%m")
    except ValueError:
        raise HTTPException(400, "年月形式が不正です（例：2024-04）")

    # 既存の締めレコード確認
    existing = await db.execute(
        select(MonthClose).where(
            MonthClose.site_id == body.site_id,
            MonthClose.year_month == body.year_month,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(400, f"{body.year_month} はすでに締め処理済みです")

    # 該当月・現場のユーザーの勤怠レコードを取得
    month_start = date(ym.year, ym.month, 1)
    month_end = date(ym.year + 1, 1, 1) if ym.month == 12 else date(ym.year, ym.month + 1, 1)

    result = await db.execute(
        select(AttendanceRecord)
        .join(User, AttendanceRecord.user_id == User.id)
        .where(
            User.site_id == body.site_id,
            AttendanceRecord.work_date >= month_start,
            AttendanceRecord.work_date < month_end,
        )
    )
    records = result.scalars().all()

    locked_count = 0
    for att in records:
        att.is_locked = True
        if att.approval_status != ApprovalStatus.FINALIZED:
            att.approval_status = ApprovalStatus.FINALIZED
            att.finalized_at = datetime.utcnow()
        locked_count += 1

    # 締めレコード作成
    close_record = MonthClose(
        site_id=body.site_id,
        year_month=body.year_month,
        closed_by=current_user.id,
        note=body.note,
    )
    db.add(close_record)

    log = AuditLog(
        user_id=current_user.id,
        action="month_close",
        target_type="site",
        target_id=body.site_id,
        new_value=json.dumps({
            "year_month": body.year_month,
            "locked_records": locked_count,
        }, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {
        "success": True,
        "locked_count": locked_count,
        "message": f"{body.year_month} の締め処理が完了しました（{locked_count}件をロック）",
    }


@router.post("/unlock/{attendance_id}")
async def unlock_record(
    attendance_id: int,
    reason: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """締め後ロック解除（管理者のみ）"""
    result = await db.execute(
        select(AttendanceRecord).where(AttendanceRecord.id == attendance_id)
    )
    att = result.scalar_one_or_none()
    if not att:
        raise HTTPException(404, "勤怠レコードが見つかりません")

    att.is_locked = False
    att.approval_status = ApprovalStatus.HQ_APPROVED

    log = AuditLog(
        user_id=current_user.id,
        action="unlock",
        target_type="attendance_record",
        target_id=attendance_id,
        new_value=json.dumps({"reason": reason}, ensure_ascii=False),
    )
    db.add(log)
    await db.commit()

    return {"success": True, "message": "ロックを解除しました（管理者操作）"}
