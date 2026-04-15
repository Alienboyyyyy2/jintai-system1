"""
seed_data.py - 初期データ投入スクリプト
デモ用のユーザー・現場・会社データを作成
"""
import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.database import init_db, AsyncSessionLocal
from backend.models import Company, Site, User, UserRole, Schedule
from backend.auth import get_password_hash
from datetime import datetime, date, time, timedelta


async def seed():
    await init_db()

    async with AsyncSessionLocal() as db:
        # ─── 企業 ───────────────────────────────
        company = Company(name="株式会社サンプル", code="SAMPLE001")
        db.add(company)
        await db.flush()

        # ─── 現場 ───────────────────────────────
        site1 = Site(
            company_id=company.id,
            name="東京本社",
            code="TOKYO",
            location="東京都千代田区",
            latitude=35.6762,
            longitude=139.6503,
            gps_radius_meters=200,
        )
        site2 = Site(
            company_id=company.id,
            name="大阪支社",
            code="OSAKA",
            location="大阪府大阪市北区",
            latitude=34.7024,
            longitude=135.4937,
            gps_radius_meters=150,
        )
        db.add(site1)
        db.add(site2)
        await db.flush()

        # ─── ユーザー ───────────────────────────────
        admin = User(
            name="管理者 太郎",
            email="admin@example.com",
            hashed_password=get_password_hash("admin1234"),
            role=UserRole.ADMIN,
            site_id=site1.id,
            employee_code="EMP001",
        )
        site_mgr = User(
            name="現場 花子",
            email="manager@example.com",
            hashed_password=get_password_hash("manager1234"),
            role=UserRole.SITE_MANAGER,
            site_id=site1.id,
            employee_code="EMP002",
        )
        staff1 = User(
            name="スタッフ 一郎",
            email="staff1@example.com",
            hashed_password=get_password_hash("staff1234"),
            role=UserRole.STAFF,
            site_id=site1.id,
            employee_code="EMP003",
        )
        staff2 = User(
            name="スタッフ 二子",
            email="staff2@example.com",
            hashed_password=get_password_hash("staff1234"),
            role=UserRole.STAFF,
            site_id=site1.id,
            employee_code="EMP004",
        )
        staff3 = User(
            name="スタッフ 三郎",
            email="staff3@example.com",
            hashed_password=get_password_hash("staff1234"),
            role=UserRole.STAFF,
            site_id=site2.id,
            employee_code="EMP005",
        )
        for u in [admin, site_mgr, staff1, staff2, staff3]:
            db.add(u)
        await db.flush()

        # ─── スケジュール（今週分）───────────────────────────────
        today = date.today()
        for user in [staff1, staff2]:
            for i in range(-7, 3):
                d = today + timedelta(days=i)
                if d.weekday() < 5:  # 平日のみ
                    sched = Schedule(
                        user_id=user.id,
                        work_date=d,
                        scheduled_in=datetime.combine(d, time(9, 0)),
                        scheduled_out=datetime.combine(d, time(18, 0)),
                        scheduled_break_minutes=60,
                    )
                    db.add(sched)

        await db.commit()

        print("=" * 50)
        print("✅ 初期データ投入完了")
        print("=" * 50)
        print("\n📋 ログイン情報:")
        print("  [管理者]     admin@example.com / admin1234")
        print("  [現場責任者] manager@example.com / manager1234")
        print("  [スタッフ1]  staff1@example.com / staff1234")
        print("  [スタッフ2]  staff2@example.com / staff1234")
        print("  [スタッフ3]  staff3@example.com / staff1234")
        print("\n🌐 アクセス URL: http://localhost:8000")
        print("📖 API ドキュメント: http://localhost:8000/docs")
        print("=" * 50)


if __name__ == "__main__":
    asyncio.run(seed())
