"""
export.py - 給与ソフト用CSVエクスポート・カスタム形式対応
"""
import csv
import io
from datetime import datetime, date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from backend.database import get_db
from backend.models import AttendanceRecord, User, Site, AuditLog
from backend.auth import get_current_user, require_site_manager

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("/attendance")
async def export_attendance(
    site_id: Optional[int] = None,
    year_month: str = Query(..., description="YYYY-MM"),
    format: str = Query("standard", description="standard / payroll / custom"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_site_manager),
):
    """
    勤怠データCSVエクスポート
    - standard: 標準フォーマット
    - payroll: 給与ソフト向け（弥生・freee等を想定）
    - custom: カスタム
    """
    try:
        ym = datetime.strptime(year_month, "%Y-%m")
    except ValueError:
        raise HTTPException(400, "年月形式が不正です（例：2024-04）")

    month_start = date(ym.year, ym.month, 1)
    month_end = date(ym.year + 1, 1, 1) if ym.month == 12 else date(ym.year, ym.month + 1, 1)

    query = (
        select(AttendanceRecord, User.name.label("user_name"), User.employee_code,
               Site.name.label("site_name"))
        .join(User, AttendanceRecord.user_id == User.id)
        .outerjoin(Site, User.site_id == Site.id)
        .where(
            AttendanceRecord.work_date >= month_start,
            AttendanceRecord.work_date < month_end,
        )
        .order_by(AttendanceRecord.work_date, User.employee_code)
    )

    if site_id:
        query = query.where(User.site_id == site_id)

    result = await db.execute(query)
    rows = result.all()

    output = io.StringIO()

    if format == "payroll":
        # 給与ソフト向け（月次集計形式）
        writer = csv.writer(output)
        writer.writerow([
            "社員番号", "氏名", "現場名", "年月",
            "出勤日数", "総労働時間", "残業時間", "遅刻回数", "早退回数", "欠勤日数",
        ])
        # 社員ごとに集計
        user_summary: dict[str, dict] = {}
        for att, user_name, emp_code, site_name in rows:
            key = emp_code or str(att.user_id)
            if key not in user_summary:
                user_summary[key] = {
                    "name": user_name, "site": site_name, "days": 0,
                    "work_min": 0, "overtime_min": 0, "late": 0, "early_out": 0, "absent": 0
                }
            s = user_summary[key]
            if att.actual_in:
                s["days"] += 1
                s["work_min"] += att.actual_work_minutes
            else:
                s["absent"] += 1

        for emp_code, s in user_summary.items():
            h, m = divmod(s["work_min"], 60)
            writer.writerow([
                emp_code, s["name"], s["site"] or "", year_month,
                s["days"], f"{h}:{m:02d}", "0:00", s["late"], s["early_out"], s["absent"],
            ])

    else:
        # 標準フォーマット（日次明細）
        writer = csv.writer(output)
        writer.writerow([
            "社員番号", "氏名", "現場名", "日付",
            "出勤時刻", "退勤時刻", "休憩時間(分)", "実労働時間(分)",
            "予定出勤", "予定退勤", "差分あり", "承認状態", "ロック",
        ])
        for att, user_name, emp_code, site_name in rows:
            writer.writerow([
                emp_code or att.user_id,
                user_name,
                site_name or "",
                att.work_date.isoformat(),
                att.actual_in.strftime("%H:%M") if att.actual_in else "",
                att.actual_out.strftime("%H:%M") if att.actual_out else "",
                att.actual_break_minutes,
                att.actual_work_minutes,
                att.scheduled_in.strftime("%H:%M") if att.scheduled_in else "",
                att.scheduled_out.strftime("%H:%M") if att.scheduled_out else "",
                "有" if att.has_diff else "無",
                att.approval_status.value,
                "ロック" if att.is_locked else "",
            ])

    # 監査ログ
    async with __import__("backend.database", fromlist=["AsyncSessionLocal"]).AsyncSessionLocal() as log_db:
        log = AuditLog(
            user_id=current_user.id,
            action="export",
            target_type="attendance",
            new_value=f'{{"year_month": "{year_month}", "format": "{format}", "rows": {len(rows)}}}',
        )
        log_db.add(log)
        await log_db.commit()

    output.seek(0)
    filename = f"attendance_{year_month}_{format}.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8-sig",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
