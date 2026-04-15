"""
audit.py - 監査ログ閲覧 + バックアップ管理
"""
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from backend.database import get_db
from backend.models import AuditLog, User, TaskQueue, TaskStatus
from backend.auth import get_current_user, require_admin
import json

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/logs")
async def get_audit_logs(
    user_id: Optional[int] = None,
    action: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """監査ログ一覧（管理者のみ）"""
    query = (
        select(AuditLog, User.name.label("user_name"))
        .outerjoin(User, AuditLog.user_id == User.id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if user_id:
        query = query.where(AuditLog.user_id == user_id)
    if action:
        query = query.where(AuditLog.action == action)

    result = await db.execute(query)
    rows = result.all()

    action_labels = {
        "punch": "打刻",
        "manual_update": "手動修正",
        "diff_correct": "差分修正",
        "diff_approve": "差分承認",
        "diff_comment": "差分コメント",
        "site_approve": "現場承認",
        "hq_approve": "本社承認",
        "finalize": "確定",
        "month_close": "月末締め",
        "unlock": "ロック解除",
        "csv_upload": "CSVアップロード",
        "csv_import": "CSVインポート",
        "export": "エクスポート",
    }

    return [
        {
            "id": log.id,
            "user_name": name or "システム",
            "action": log.action,
            "action_label": action_labels.get(log.action, log.action),
            "target_type": log.target_type,
            "target_id": log.target_id,
            "old_value": _safe_json(log.old_value),
            "new_value": _safe_json(log.new_value),
            "ip_address": log.ip_address,
            "created_at": log.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for log, name in rows
    ]


@router.post("/backup")
async def trigger_backup(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """手動バックアップ実行"""
    task = TaskQueue(
        task_type="backup",
        payload=json.dumps({"triggered_by": current_user.id}),
        status=TaskStatus.PENDING,
    )
    db.add(task)
    await db.commit()
    return {"success": True, "message": "バックアップをキューに追加しました。バックグラウンドで実行されます。"}


def _safe_json(val):
    if not val:
        return None
    try:
        return json.loads(val)
    except Exception:
        return val
