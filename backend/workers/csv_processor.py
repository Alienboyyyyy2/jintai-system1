"""
csv_processor.py - CSVインポート非同期処理
複数フォーマット対応・カラムマッピング・エラー検出
"""
import csv
import json
import io
import os
import logging
from datetime import datetime, date
from typing import Optional
from sqlalchemy import select, update
from backend.database import AsyncSessionLocal
from backend.models import (
    CsvImportJob, CsvTemplate, PunchRecord, User, ImportStatus,
    PunchType, AuditLog, TaskQueue
)

logger = logging.getLogger(__name__)

# カラム名の自動補正マッピング（よく使われる表記の揺れ）
COLUMN_ALIASES = {
    "user_id": ["ユーザーID", "社員番号", "employee_id", "staff_id", "worker_id", "社員ID"],
    "date": ["日付", "work_date", "勤務日", "打刻日", "date", "Date"],
    "in_time": ["出勤時刻", "出勤", "clock_in", "in_time", "start_time", "開始時刻"],
    "out_time": ["退勤時刻", "退勤", "clock_out", "out_time", "end_time", "終了時刻"],
    "break_start": ["休憩開始", "break_start", "break_in"],
    "break_end": ["休憩終了", "break_end", "break_out"],
    "name": ["氏名", "名前", "name", "worker_name", "employee_name"],
}


def detect_column_mapping(headers: list[str]) -> dict:
    """CSVヘッダーから自動でカラムマッピングを検出"""
    mapping = {}
    for field, aliases in COLUMN_ALIASES.items():
        for header in headers:
            if header.strip() in aliases or header.strip().lower() in [a.lower() for a in aliases]:
                mapping[field] = header.strip()
                break
    return mapping


def parse_datetime(date_str: str, time_str: str, date_fmt: str = "%Y-%m-%d", time_fmt: str = "%H:%M") -> Optional[datetime]:
    """日付文字列 + 時刻文字列を datetime に変換（複数フォーマット試行）"""
    date_formats = [date_fmt, "%Y/%m/%d", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"]
    time_formats = [time_fmt, "%H:%M", "%H:%M:%S", "%H時%M分"]

    parsed_date = None
    for fmt in date_formats:
        try:
            parsed_date = datetime.strptime(date_str.strip(), fmt).date()
            break
        except ValueError:
            continue

    if not parsed_date:
        return None

    parsed_time = None
    for fmt in time_formats:
        try:
            parsed_time = datetime.strptime(time_str.strip(), fmt).time()
            break
        except ValueError:
            continue

    if not parsed_time:
        return None

    return datetime.combine(parsed_date, parsed_time)


async def process_csv_file(job_id: int):
    """
    CSVインポートメイン処理
    エラー行は記録して続行（全件失敗でなければ partial として完了）
    """
    async with AsyncSessionLocal() as db:
        job_result = await db.execute(select(CsvImportJob).where(CsvImportJob.id == job_id))
        job = job_result.scalar_one_or_none()
        if not job:
            logger.error(f"CSV Job {job_id} not found")
            return

        # テンプレート取得
        template = None
        if job.template_id:
            tmpl_result = await db.execute(
                select(CsvTemplate).where(CsvTemplate.id == job.template_id)
            )
            template = tmpl_result.scalar_one_or_none()

        job.status = ImportStatus.PROCESSING
        await db.commit()

    errors = []
    processed = 0
    error_count = 0

    try:
        # ファイル読み込み
        encoding = template.encoding if template else "utf-8"
        delimiter = template.delimiter if template else ","
        has_header = template.has_header if template else True
        date_fmt = template.date_format if template else "%Y-%m-%d"
        time_fmt = template.time_format if template else "%H:%M"
        col_mapping = json.loads(template.column_mappings) if template else {}

        file_path = job.file_path
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"CSVファイルが見つかりません: {file_path}")

        with open(file_path, encoding=encoding, errors="replace") as f:
            content = f.read()

        # 自動エンコーディング検出（BOM対応）
        if content.startswith("\ufeff"):
            content = content[1:]

        reader = csv.DictReader(
            io.StringIO(content),
            delimiter=delimiter,
        ) if has_header else csv.reader(io.StringIO(content), delimiter=delimiter)

        rows = list(reader)
        total = len(rows)

        async with AsyncSessionLocal() as db:
            await db.execute(
                update(CsvImportJob)
                .where(CsvImportJob.id == job_id)
                .values(total_rows=total)
            )
            await db.commit()

        for row_num, row in enumerate(rows, start=2 if has_header else 1):
            try:
                if has_header:
                    row_dict = dict(row)
                else:
                    row_dict = {f"col_{i}": v for i, v in enumerate(row)}

                # ヘッダー自動検出（テンプレートなし時）
                if not col_mapping:
                    col_mapping = detect_column_mapping(list(row_dict.keys()))

                # 必須フィールド取得
                user_code = row_dict.get(col_mapping.get("user_id", ""), "").strip()
                date_str = row_dict.get(col_mapping.get("date", ""), "").strip()
                in_time_str = row_dict.get(col_mapping.get("in_time", ""), "").strip()
                out_time_str = row_dict.get(col_mapping.get("out_time", ""), "").strip()

                if not user_code:
                    raise ValueError(f"{row_num}行目：ユーザーID（社員番号）が空です")
                if not date_str:
                    raise ValueError(f"{row_num}行目：日付が空です")

                # ユーザー検索
                async with AsyncSessionLocal() as db:
                    user_result = await db.execute(
                        select(User).where(User.employee_code == user_code, User.is_active == True)
                    )
                    user = user_result.scalar_one_or_none()
                    if not user:
                        raise ValueError(f"{row_num}行目：社員番号 [{user_code}] のユーザーが見つかりません")

                    # 出勤打刻
                    if in_time_str:
                        actual_in = parse_datetime(date_str, in_time_str, date_fmt, time_fmt)
                        if not actual_in:
                            raise ValueError(
                                f"{row_num}行目：出勤時刻の形式が不正です（値：{in_time_str}、期待形式：{time_fmt}）"
                            )
                        punch_in = PunchRecord(
                            user_id=user.id,
                            punch_time=actual_in,
                            punch_type=PunchType.IN,
                            source="csv",
                        )
                        db.add(punch_in)

                    # 退勤打刻
                    if out_time_str:
                        actual_out = parse_datetime(date_str, out_time_str, date_fmt, time_fmt)
                        if not actual_out:
                            raise ValueError(
                                f"{row_num}行目：退勤時刻の形式が不正です（値：{out_time_str}、期待形式：{time_fmt}）"
                            )
                        punch_out = PunchRecord(
                            user_id=user.id,
                            punch_time=actual_out,
                            punch_type=PunchType.OUT,
                            source="csv",
                        )
                        db.add(punch_out)

                    await db.commit()

                processed += 1

            except ValueError as e:
                error_count += 1
                errors.append(str(e))
                logger.warning(f"CSV row error: {e}")
            except Exception as e:
                error_count += 1
                errors.append(f"{row_num}行目：予期しないエラー ({e})")
                logger.error(f"CSV row unexpected error at row {row_num}: {e}")

        # ジョブ完了更新
        async with AsyncSessionLocal() as db:
            status = ImportStatus.DONE if error_count == 0 else (
                ImportStatus.PARTIAL if processed > 0 else ImportStatus.FAILED
            )
            await db.execute(
                update(CsvImportJob).where(CsvImportJob.id == job_id).values(
                    status=status,
                    processed_rows=processed,
                    error_rows=error_count,
                    error_details=json.dumps(errors, ensure_ascii=False)[:10000],
                    completed_at=datetime.utcnow(),
                )
            )
            # 監査ログ
            log = AuditLog(
                user_id=job.created_by,
                action="csv_import",
                target_type="csv_import_job",
                target_id=job_id,
                new_value=json.dumps({
                    "total": total, "processed": processed, "errors": error_count
                }, ensure_ascii=False),
            )
            db.add(log)
            await db.commit()

        logger.info(f"CSV import done: job={job_id} processed={processed} errors={error_count}")

    except Exception as e:
        logger.error(f"CSV import failed: job={job_id} error={e}", exc_info=True)
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(CsvImportJob).where(CsvImportJob.id == job_id).values(
                    status=ImportStatus.FAILED,
                    error_details=json.dumps([str(e)], ensure_ascii=False),
                    completed_at=datetime.utcnow(),
                )
            )
            await db.commit()
