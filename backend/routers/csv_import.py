"""
csv_import.py - CSVインポート + テンプレート管理
複数フォーマット対応・カラムマッピング・非同期処理
"""
import json
import os
import shutil
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from backend.database import get_db
from backend.models import (
    CsvImportJob, CsvTemplate, ImportStatus, User, TaskQueue, TaskStatus, AuditLog
)
from backend.auth import get_current_user, require_site_manager

router = APIRouter(prefix="/api/csv", tags=["csv"])

UPLOAD_DIR = "uploads/csv"
os.makedirs(UPLOAD_DIR, exist_ok=True)


class CsvTemplateCreate(BaseModel):
    company_id: int
    name: str
    column_mappings: dict  # {"user_id": "社員番号", "date": "日付", ...}
    encoding: str = "utf-8"
    delimiter: str = ","
    has_header: bool = True
    date_format: str = "%Y-%m-%d"
    time_format: str = "%H:%M"
    is_default: bool = False


@router.post("/upload")
async def upload_csv(
    company_id: int = Form(...),
    template_id: Optional[int] = Form(None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """
    CSVアップロード → 非同期インポートジョブ登録
    即座にjob_idを返し、処理はバックグラウンドで実行
    """
    if not file.filename.endswith(".csv"):
        raise HTTPException(400, "CSVファイル（.csv）のみアップロードできます")

    # ファイル保存
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = f"{timestamp}_{file.filename.replace(' ', '_')}"
    file_path = os.path.join(UPLOAD_DIR, safe_name)

    with open(file_path, "wb") as f:
        content = await file.read()
        f.write(content)

    # インポートジョブ作成
    job = CsvImportJob(
        company_id=company_id,
        template_id=template_id,
        filename=file.filename,
        file_path=file_path,
        status=ImportStatus.PENDING,
        created_by=current_user.id,
    )
    db.add(job)
    await db.flush()

    # タスクキューに追加（非同期処理）
    task = TaskQueue(
        task_type="process_csv",
        payload=json.dumps({"job_id": job.id}),
        status=TaskStatus.PENDING,
    )
    db.add(task)

    log = AuditLog(
        user_id=current_user.id,
        action="csv_upload",
        target_type="csv_import_job",
        target_id=job.id,
        new_value=json.dumps({"filename": file.filename, "company_id": company_id}),
    )
    db.add(log)
    await db.commit()

    return {
        "success": True,
        "job_id": job.id,
        "message": "CSVのアップロードが完了しました。処理はバックグラウンドで実行されます。",
        "status_url": f"/api/csv/jobs/{job.id}",
    }


@router.get("/jobs/{job_id}")
async def get_job_status(
    job_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """インポートジョブの進捗確認"""
    result = await db.execute(select(CsvImportJob).where(CsvImportJob.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "ジョブが見つかりません")

    errors = []
    if job.error_details:
        try:
            errors = json.loads(job.error_details)
        except Exception:
            errors = [job.error_details]

    progress = 0
    if job.total_rows > 0:
        progress = int((job.processed_rows / job.total_rows) * 100)

    status_labels = {
        "pending": "待機中",
        "processing": "処理中",
        "done": "完了",
        "partial": "一部エラー",
        "failed": "失敗",
    }

    return {
        "id": job.id,
        "filename": job.filename,
        "status": job.status.value,
        "status_label": status_labels.get(job.status.value, job.status.value),
        "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "error_rows": job.error_rows,
        "progress": progress,
        "errors": errors[:50],  # 最大50件表示
        "created_at": job.created_at.strftime("%Y-%m-%d %H:%M"),
        "completed_at": job.completed_at.strftime("%Y-%m-%d %H:%M") if job.completed_at else None,
    }


@router.get("/jobs")
async def list_jobs(
    company_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """インポートジョブ一覧"""
    query = select(CsvImportJob).order_by(CsvImportJob.created_at.desc()).limit(50)
    if company_id:
        query = query.where(CsvImportJob.company_id == company_id)

    result = await db.execute(query)
    jobs = result.scalars().all()

    return [
        {
            "id": j.id,
            "filename": j.filename,
            "status": j.status.value,
            "total_rows": j.total_rows,
            "error_rows": j.error_rows,
            "created_at": j.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for j in jobs
    ]


# ─────────────────────────────────────────
# CSVテンプレート管理
# ─────────────────────────────────────────

@router.post("/templates")
async def create_template(
    body: CsvTemplateCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """CSVフォーマットテンプレート登録（企業ごとに保存）"""
    # デフォルト設定時は同社の既存デフォルトを解除
    if body.is_default:
        result = await db.execute(
            select(CsvTemplate).where(
                CsvTemplate.company_id == body.company_id,
                CsvTemplate.is_default == True,
            )
        )
        for t in result.scalars().all():
            t.is_default = False

    template = CsvTemplate(
        company_id=body.company_id,
        name=body.name,
        column_mappings=json.dumps(body.column_mappings, ensure_ascii=False),
        encoding=body.encoding,
        delimiter=body.delimiter,
        has_header=body.has_header,
        date_format=body.date_format,
        time_format=body.time_format,
        is_default=body.is_default,
    )
    db.add(template)
    await db.commit()

    return {
        "success": True,
        "template_id": template.id,
        "message": "テンプレートを保存しました。次回以降に自動適用されます。",
    }


@router.get("/templates")
async def list_templates(
    company_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """テンプレート一覧"""
    query = select(CsvTemplate)
    if company_id:
        query = query.where(CsvTemplate.company_id == company_id)
    query = query.order_by(CsvTemplate.is_default.desc(), CsvTemplate.created_at.desc())

    result = await db.execute(query)
    templates = result.scalars().all()

    return [
        {
            "id": t.id,
            "company_id": t.company_id,
            "name": t.name,
            "column_mappings": json.loads(t.column_mappings),
            "encoding": t.encoding,
            "delimiter": t.delimiter,
            "date_format": t.date_format,
            "time_format": t.time_format,
            "is_default": t.is_default,
        }
        for t in templates
    ]


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """テンプレート削除"""
    result = await db.execute(select(CsvTemplate).where(CsvTemplate.id == template_id))
    template = result.scalar_one_or_none()
    if not template:
        raise HTTPException(404, "テンプレートが見つかりません")

    await db.delete(template)
    await db.commit()
    return {"success": True, "message": "テンプレートを削除しました"}
