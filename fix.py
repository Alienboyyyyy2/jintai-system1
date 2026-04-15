"""
models.py を正しい内容で上書き修正するスクリプト
"""
import os

content = '''"""
models.py - SQLAlchemy ORM モデル定義
"""
import enum
from datetime import datetime, date
from typing import Optional
from sqlalchemy import (
    String, Integer, DateTime, Date, Boolean, Text, Float,
    ForeignKey, Enum as SAEnum, Index, UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from backend.database import Base


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    SITE_MANAGER = "site_manager"
    STAFF = "staff"


class PunchType(str, enum.Enum):
    IN = "in"
    OUT = "out"
    BREAK_START = "break_start"
    BREAK_END = "break_end"


class DiffType(str, enum.Enum):
    LATE_IN = "late_in"
    EARLY_OUT = "early_out"
    MISSING_IN = "missing_in"
    MISSING_OUT = "missing_out"
    BREAK_DIFF = "break_diff"
    OVERTIME = "overtime"


class DiffStatus(str, enum.Enum):
    PENDING = "pending"
    CORRECTED = "corrected"
    APPROVED = "approved"
    COMMENTED = "commented"


class ApprovalStatus(str, enum.Enum):
    DRAFT = "draft"
    SITE_APPROVED = "site_approved"
    HQ_APPROVED = "hq_approved"
    FINALIZED = "finalized"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class ImportStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    PARTIAL = "partial"
    FAILED = "failed"


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sites: Mapped[list["Site"]] = relationship("Site", back_populates="company")
    csv_templates: Mapped[list["CsvTemplate"]] = relationship("CsvTemplate", back_populates="company")


class Site(Base):
    __tablename__ = "sites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(500))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    gps_radius_meters: Mapped[int] = mapped_column(Integer, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    company: Mapped["Company"] = relationship("Company", back_populates="sites")
    users: Mapped[list["User"]] = relationship("User", back_populates="site")
    __table_args__ = (
        Index("ix_sites_company_id", "company_id"),
    )


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("sites.id"))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole), default=UserRole.STAFF)
    employee_code: Mapped[Optional[str]] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    site: Mapped[Optional["Site"]] = relationship("Site", back_populates="users")
    punch_records: Mapped[list["PunchRecord"]] = relationship("PunchRecord", back_populates="user")
    attendance_records: Mapped[list["AttendanceRecord"]] = relationship("AttendanceRecord", back_populates="user")
    __table_args__ = (
        Index("ix_users_site_id", "site_id"),
        Index("ix_users_email", "email"),
        Index("ix_users_employee_code", "employee_code"),
    )


class Schedule(Base):
    __tablename__ = "schedules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_in: Mapped[Optional[datetime]] = mapped_column(DateTime)
    scheduled_out: Mapped[Optional[datetime]] = mapped_column(DateTime)
    scheduled_break_minutes: Mapped[int] = mapped_column(Integer, default=60)
    is_holiday: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    __table_args__ = (
        Index("ix_schedules_user_date", "user_id", "work_date"),
        UniqueConstraint("user_id", "work_date", name="uq_schedule_user_date"),
    )


class PunchRecord(Base):
    __tablename__ = "punch_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    punch_time: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    punch_type: Mapped[PunchType] = mapped_column(SAEnum(PunchType), nullable=False)
    source: Mapped[str] = mapped_column(String(50), default="app")
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    device_id: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    is_processed: Mapped[bool] = mapped_column(Boolean, default=False)
    user: Mapped["User"] = relationship("User", back_populates="punch_records")
    __table_args__ = (
        Index("ix_punch_user_id", "user_id"),
        Index("ix_punch_time", "punch_time"),
        Index("ix_punch_user_date", "user_id", "punch_time"),
        Index("ix_punch_unprocessed", "is_processed", "created_at"),
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_in: Mapped[Optional[datetime]] = mapped_column(DateTime)
    actual_out: Mapped[Optional[datetime]] = mapped_column(DateTime)
    actual_break_minutes: Mapped[int] = mapped_column(Integer, default=0)
    actual_work_minutes: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_in: Mapped[Optional[datetime]] = mapped_column(DateTime)
    scheduled_out: Mapped[Optional[datetime]] = mapped_column(DateTime)
    scheduled_break_minutes: Mapped[int] = mapped_column(Integer, default=60)
    has_diff: Mapped[bool] = mapped_column(Boolean, default=False)
    diff_count: Mapped[int] = mapped_column(Integer, default=0)
    approval_status: Mapped[ApprovalStatus] = mapped_column(SAEnum(ApprovalStatus), default=ApprovalStatus.DRAFT)
    site_approved_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"))
    site_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    hq_approved_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"))
    hq_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id], back_populates="attendance_records")
    diffs: Mapped[list["AttendanceDiff"]] = relationship("AttendanceDiff", back_populates="attendance")
    __table_args__ = (
        Index("ix_attendance_user_id", "user_id"),
        Index("ix_attendance_date", "work_date"),
        Index("ix_attendance_user_date", "user_id", "work_date"),
        Index("ix_attendance_has_diff", "has_diff", "work_date"),
        Index("ix_attendance_approval", "approval_status"),
        UniqueConstraint("user_id", "work_date", name="uq_attendance_user_date"),
    )


class AttendanceDiff(Base):
    __tablename__ = "attendance_diffs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int] = mapped_column(Integer, ForeignKey("attendance_records.id"), nullable=False)
    diff_type: Mapped[DiffType] = mapped_column(SAEnum(DiffType), nullable=False)
    diff_minutes: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[DiffStatus] = mapped_column(SAEnum(DiffStatus), default=DiffStatus.PENDING)
    correction_value: Mapped[Optional[str]] = mapped_column(String(200))
    comment: Mapped[Optional[str]] = mapped_column(Text)
    resolved_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    attendance: Mapped["AttendanceRecord"] = relationship("AttendanceRecord", back_populates="diffs")
    __table_args__ = (
        Index("ix_diff_attendance_id", "attendance_id"),
        Index("ix_diff_status", "status"),
        Index("ix_diff_type_status", "diff_type", "status"),
    )


class ApprovalHistory(Base):
    __tablename__ = "approval_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int] = mapped_column(Integer, ForeignKey("attendance_records.id"), nullable=False)
    approver_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    approver_role: Mapped[str] = mapped_column(String(50))
    action: Mapped[str] = mapped_column(String(50))
    comment: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    __table_args__ = (
        Index("ix_approval_history_attendance", "attendance_id"),
        Index("ix_approval_history_approver", "approver_id"),
    )


class MonthClose(Base):
    __tablename__ = "month_closes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site_id: Mapped[int] = mapped_column(Integer, ForeignKey("sites.id"), nullable=False)
    year_month: Mapped[str] = mapped_column(String(7), nullable=False)
    closed_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    note: Mapped[Optional[str]] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("site_id", "year_month", name="uq_month_close"),
    )


class CsvTemplate(Base):
    __tablename__ = "csv_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    column_mappings: Mapped[str] = mapped_column(Text, nullable=False)
    encoding: Mapped[str] = mapped_column(String(20), default="utf-8")
    delimiter: Mapped[str] = mapped_column(String(5), default=",")
    has_header: Mapped[bool] = mapped_column(Boolean, default=True)
    date_format: Mapped[str] = mapped_column(String(50), default="%Y-%m-%d")
    time_format: Mapped[str] = mapped_column(String(50), default="%H:%M")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    company: Mapped["Company"] = relationship("Company", back_populates="csv_templates")
    __table_args__ = (
        Index("ix_csv_template_company", "company_id"),
    )


class CsvImportJob(Base):
    __tablename__ = "csv_import_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, ForeignKey("companies.id"), nullable=False)
    template_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("csv_templates.id"))
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000))
    status: Mapped[ImportStatus] = mapped_column(SAEnum(ImportStatus), default=ImportStatus.PENDING)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_details: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    __table_args__ = (
        Index("ix_csv_import_status", "status"),
        Index("ix_csv_import_company", "company_id"),
    )


class TaskQueue(Base):
    __tablename__ = "task_queue"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[TaskStatus] = mapped_column(SAEnum(TaskStatus), default=TaskStatus.PENDING)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    __table_args__ = (
        Index("ix_task_status_created", "status", "created_at"),
        Index("ix_task_type", "task_type"),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), default="")
    target_id: Mapped[Optional[int]] = mapped_column(Integer)
    old_value: Mapped[Optional[str]] = mapped_column(Text)
    new_value: Mapped[Optional[str]] = mapped_column(Text)
    ip_address: Mapped[Optional[str]] = mapped_column(String(50))
    user_agent: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    __table_args__ = (
        Index("ix_audit_user_id", "user_id"),
        Index("ix_audit_action", "action"),
        Index("ix_audit_target", "target_type", "target_id"),
        Index("ix_audit_created", "created_at"),
    )


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    link: Mapped[Optional[str]] = mapped_column(String(500))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    __table_args__ = (
        Index("ix_notification_user_unread", "user_id", "is_read"),
    )
'''

# models.py を上書き保存
with open("backend/models.py", "w", encoding="utf-8") as f:
    f.write(content)

print("✅ backend/models.py を修正しました！")
print("次に ./start.sh を実行してください")
