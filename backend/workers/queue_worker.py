"""
queue_worker.py - 非同期タスクキューワーカー
スパイク対策：打刻とは完全分離された重処理バックグラウンド実行
"""
import asyncio
import json
import logging
from datetime import datetime, timezone, date, timedelta
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from backend.database import AsyncSessionLocal
from backend.models import (
    TaskQueue, TaskStatus, PunchRecord, AttendanceRecord,
    AttendanceDiff, Schedule, DiffType, DiffStatus, ApprovalStatus,
    Notification, User, AuditLog, CsvImportJob, ImportStatus
)

logger = logging.getLogger(__name__)

# タスク処理間隔（秒）
WORKER_INTERVAL = 2.0
# 差分判定閾値（分）
DIFF_THRESHOLD_MINUTES = 5


class QueueWorker:
    """
    バックグラウンドタスクキューワーカー
    ユーザー操作と完全分離して以下を実行：
    - 勤怠差分計算
    - CSVインポート処理
    - データ集計
    - 通知送信
    - バックアップ
    """

    def __init__(self):
        self._running = False
        self._task: Optional[asyncio.Task] = None

    async def start(self):
        """ワーカー開始"""
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("QueueWorker started")

    async def stop(self):
        """ワーカー停止"""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("QueueWorker stopped")

    async def _run_loop(self):
        """メインループ：キューからタスクを取得して実行"""
        while self._running:
            try:
                await self._process_next_task()
                # 未処理打刻の差分計算をスケジュール
                await self._schedule_punch_diff_tasks()
            except Exception as e:
                logger.error(f"Worker loop error: {e}", exc_info=True)
            await asyncio.sleep(WORKER_INTERVAL)

    async def _schedule_punch_diff_tasks(self):
        """未処理打刻レコードの差分計算タスクを自動スケジュール"""
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(PunchRecord)
                .where(PunchRecord.is_processed == False)
                .order_by(PunchRecord.created_at)
                .limit(50)
            )
            punches = result.scalars().all()

            if not punches:
                return

            # ユーザー+日付でグルーピング
            user_dates: set[tuple[int, str]] = set()
            for punch in punches:
                date_str = punch.punch_time.strftime("%Y-%m-%d")
                user_dates.add((punch.user_id, date_str))

                # 打刻済みフラグ更新
                punch.is_processed = True

            await db.commit()

            # 差分計算タスクをキューに追加
            for user_id, date_str in user_dates:
                await self._enqueue_task(
                    db, "calc_diff",
                    {"user_id": user_id, "work_date": date_str}
                )
            await db.commit()

    async def _enqueue_task(self, db: AsyncSession, task_type: str, payload: dict):
        """タスクをキューに追加（重複チェック付き）"""
        payload_json = json.dumps(payload, ensure_ascii=False)

        # 同一タスクが pending/processing でなければ追加
        existing = await db.execute(
            select(TaskQueue).where(
                TaskQueue.task_type == task_type,
                TaskQueue.payload == payload_json,
                TaskQueue.status.in_([TaskStatus.PENDING, TaskStatus.PROCESSING])
            )
        )
        if existing.scalar_one_or_none():
            return

        task = TaskQueue(
            task_type=task_type,
            payload=payload_json,
            status=TaskStatus.PENDING,
        )
        db.add(task)

    async def _process_next_task(self):
        """キューから1件取得して処理"""
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(TaskQueue)
                .where(TaskQueue.status == TaskStatus.PENDING)
                .order_by(TaskQueue.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            task = result.scalar_one_or_none()
            if not task:
                return

            # 処理中に更新
            task.status = TaskStatus.PROCESSING
            task.started_at = datetime.now(timezone.utc)
            await db.commit()

        try:
            payload = json.loads(task.payload)
            if task.task_type == "calc_diff":
                await self._calc_diff(task.id, payload)
            elif task.task_type == "process_csv":
                await self._process_csv(task.id, payload)
            elif task.task_type == "aggregate":
                await self._aggregate(task.id, payload)
            elif task.task_type == "backup":
                await self._backup(task.id, payload)
            elif task.task_type == "notify":
                await self._send_notification(task.id, payload)

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(TaskQueue)
                    .where(TaskQueue.id == task.id)
                    .values(status=TaskStatus.DONE, completed_at=datetime.now(timezone.utc))
                )
                await db.commit()

        except Exception as e:
            logger.error(f"Task {task.id} ({task.task_type}) failed: {e}", exc_info=True)
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(TaskQueue)
                    .where(TaskQueue.id == task.id)
                    .values(
                        status=TaskStatus.FAILED,
                        error_message=str(e)[:1000],
                        completed_at=datetime.now(timezone.utc),
                    )
                )
                await db.commit()

    async def _calc_diff(self, task_id: int, payload: dict):
        """
        勤怠差分計算（最重要ロジック）
        差分判定ルール:
        - 5分以上のズレ → エラー判定
        - 休憩時間の差異検知
        - 出勤/退勤の欠損チェック
        """
        user_id = payload["user_id"]
        work_date = datetime.strptime(payload["work_date"], "%Y-%m-%d").date()

        async with AsyncSessionLocal() as db:
            # 当日の打刻レコード取得
            result = await db.execute(
                select(PunchRecord)
                .where(
                    PunchRecord.user_id == user_id,
                    PunchRecord.punch_time >= datetime.combine(work_date, datetime.min.time()),
                    PunchRecord.punch_time < datetime.combine(work_date + timedelta(days=1), datetime.min.time()),
                )
                .order_by(PunchRecord.punch_time)
            )
            punches = result.scalars().all()

            # スケジュール取得
            sched_result = await db.execute(
                select(Schedule).where(
                    Schedule.user_id == user_id,
                    Schedule.work_date == work_date,
                )
            )
            schedule = sched_result.scalar_one_or_none()

            # 打刻を種別ごとに分類
            actual_in = next((p.punch_time for p in punches if p.punch_type.value == "in"), None)
            actual_out = next(
                (p.punch_time for p in reversed(punches) if p.punch_type.value == "out"), None
            )
            break_starts = [p.punch_time for p in punches if p.punch_type.value == "break_start"]
            break_ends = [p.punch_time for p in punches if p.punch_type.value == "break_end"]

            # 休憩時間計算
            actual_break_minutes = 0
            for bs, be in zip(break_starts, break_ends):
                actual_break_minutes += int((be - bs).total_seconds() / 60)

            # 実労働時間
            actual_work_minutes = 0
            if actual_in and actual_out:
                total = int((actual_out - actual_in).total_seconds() / 60)
                actual_work_minutes = max(0, total - actual_break_minutes)

            # 既存の AttendanceRecord を取得または作成
            att_result = await db.execute(
                select(AttendanceRecord).where(
                    AttendanceRecord.user_id == user_id,
                    AttendanceRecord.work_date == work_date,
                )
            )
            att = att_result.scalar_one_or_none()

            if not att:
                att = AttendanceRecord(
                    user_id=user_id,
                    work_date=work_date,
                    approval_status=ApprovalStatus.DRAFT,
                )
                db.add(att)
                await db.flush()
            elif att.is_locked:
                # ロック済みは計算スキップ
                return

            # 実績更新
            att.actual_in = actual_in
            att.actual_out = actual_out
            att.actual_break_minutes = actual_break_minutes
            att.actual_work_minutes = actual_work_minutes

            if schedule:
                att.scheduled_in = schedule.scheduled_in
                att.scheduled_out = schedule.scheduled_out
                att.scheduled_break_minutes = schedule.scheduled_break_minutes

            # ─── 差分検知ロジック ───────────────────────────
            diffs = []

            # 【欠損チェック】出勤打刻なし
            if not actual_in:
                diffs.append({
                    "diff_type": DiffType.MISSING_IN,
                    "diff_minutes": 0,
                    "description": "出勤打刻がありません",
                })

            # 【欠損チェック】退勤打刻なし（スケジュールがある場合）
            if not actual_out and schedule and schedule.scheduled_out:
                diffs.append({
                    "diff_type": DiffType.MISSING_OUT,
                    "diff_minutes": 0,
                    "description": "退勤打刻がありません",
                })

            # スケジュールがある場合の時刻比較
            if schedule:
                # 【出勤遅延】5分以上
                if actual_in and schedule.scheduled_in:
                    diff_min = int((actual_in - schedule.scheduled_in).total_seconds() / 60)
                    if diff_min >= DIFF_THRESHOLD_MINUTES:
                        diffs.append({
                            "diff_type": DiffType.LATE_IN,
                            "diff_minutes": diff_min,
                            "description": f"出勤が{diff_min}分遅刻しています（予定：{schedule.scheduled_in.strftime('%H:%M')} 実績：{actual_in.strftime('%H:%M')}）",
                        })

                # 【早退】5分以上
                if actual_out and schedule.scheduled_out:
                    diff_min = int((schedule.scheduled_out - actual_out).total_seconds() / 60)
                    if diff_min >= DIFF_THRESHOLD_MINUTES:
                        diffs.append({
                            "diff_type": DiffType.EARLY_OUT,
                            "diff_minutes": diff_min,
                            "description": f"退勤が{diff_min}分早退しています（予定：{schedule.scheduled_out.strftime('%H:%M')} 実績：{actual_out.strftime('%H:%M')}）",
                        })

                    # 【残業】
                    overtime_min = int((actual_out - schedule.scheduled_out).total_seconds() / 60)
                    if overtime_min >= DIFF_THRESHOLD_MINUTES:
                        diffs.append({
                            "diff_type": DiffType.OVERTIME,
                            "diff_minutes": overtime_min,
                            "description": f"残業{overtime_min}分（予定退勤：{schedule.scheduled_out.strftime('%H:%M')} 実績：{actual_out.strftime('%H:%M')}）",
                        })

                # 【休憩時間差異】
                break_diff = abs(actual_break_minutes - schedule.scheduled_break_minutes)
                if break_diff >= DIFF_THRESHOLD_MINUTES:
                    diffs.append({
                        "diff_type": DiffType.BREAK_DIFF,
                        "diff_minutes": break_diff,
                        "description": f"休憩時間が{break_diff}分ずれています（予定：{schedule.scheduled_break_minutes}分 実績：{actual_break_minutes}分）",
                    })

            # ─── 差分レコード更新 ───────────────────────────
            # 既存差分（pending状態のもの）を削除して再作成
            existing_diffs = await db.execute(
                select(AttendanceDiff).where(
                    AttendanceDiff.attendance_id == att.id,
                    AttendanceDiff.status == DiffStatus.PENDING,
                )
            )
            for old_diff in existing_diffs.scalars().all():
                await db.delete(old_diff)

            for d in diffs:
                diff_record = AttendanceDiff(
                    attendance_id=att.id,
                    diff_type=d["diff_type"],
                    diff_minutes=d["diff_minutes"],
                    description=d["description"],
                    status=DiffStatus.PENDING,
                )
                db.add(diff_record)

            att.has_diff = len(diffs) > 0
            att.diff_count = len(diffs)

            await db.commit()

            # 差分発生時の通知作成
            if diffs:
                await self._create_diff_notification(db, user_id, att.id, diffs)

            logger.info(f"calc_diff done: user={user_id} date={work_date} diffs={len(diffs)}")

    async def _create_diff_notification(
        self, db: AsyncSession, user_id: int, attendance_id: int, diffs: list
    ):
        """差分発生時に通知作成"""
        async with AsyncSessionLocal() as db2:
            # 現場責任者・管理者への通知
            user_result = await db2.execute(select(User).where(User.id == user_id))
            user = user_result.scalar_one_or_none()
            if not user or not user.site_id:
                return

            managers_result = await db2.execute(
                select(User).where(
                    User.site_id == user.site_id,
                    User.role.in_(["admin", "site_manager"]),
                    User.is_active == True,
                )
            )
            managers = managers_result.scalars().all()

            diff_types_str = "、".join(
                {"late_in": "遅刻", "early_out": "早退", "missing_in": "出勤欠損",
                 "missing_out": "退勤欠損", "break_diff": "休憩差異", "overtime": "残業"}
                .get(d["diff_type"].value if hasattr(d["diff_type"], "value") else d["diff_type"], "差分")
                for d in diffs
            )

            for manager in managers:
                notif = Notification(
                    user_id=manager.id,
                    notification_type="diff_detected",
                    title=f"勤怠差分検知：{user.name}",
                    message=f"{user.name}の勤怠に差分が発生しました（{diff_types_str}）",
                    link=f"/attendance/{attendance_id}",
                )
                db2.add(notif)
            await db2.commit()

    async def _process_csv(self, task_id: int, payload: dict):
        """CSVインポート処理（非同期）"""
        from backend.workers.csv_processor import process_csv_file
        job_id = payload.get("job_id")
        if job_id:
            await process_csv_file(job_id)

    async def _aggregate(self, task_id: int, payload: dict):
        """月次集計"""
        logger.info(f"Aggregation task {task_id}: {payload}")

    async def _backup(self, task_id: int, payload: dict):
        """DBバックアップ"""
        import shutil
        import os
        from datetime import datetime
        db_path = "attendance.db"
        if os.path.exists(db_path):
            backup_dir = "backups"
            os.makedirs(backup_dir, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = os.path.join(backup_dir, f"attendance_{timestamp}.db")
            shutil.copy2(db_path, backup_path)

            # 30日以上前のバックアップ削除
            for f in os.listdir(backup_dir):
                fpath = os.path.join(backup_dir, f)
                if os.path.isfile(fpath):
                    mtime = datetime.fromtimestamp(os.path.getmtime(fpath))
                    if (datetime.now() - mtime).days > 30:
                        os.remove(fpath)

            logger.info(f"Backup created: {backup_path}")

    async def _send_notification(self, task_id: int, payload: dict):
        """通知送信（WebSocket / メール等に拡張可能）"""
        logger.info(f"Notification task {task_id}: {payload}")


# グローバルワーカーインスタンス
worker = QueueWorker()
