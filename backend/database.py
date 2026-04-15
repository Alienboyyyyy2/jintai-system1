"""
database.py - SQLAlchemy + aiosqlite による非同期DB接続
人材派遣向け勤怠差分チェックシステム
"""
import os
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event
from sqlalchemy.pool import StaticPool

# DB ファイルパス（環境変数で上書き可能）
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite+aiosqlite:///./attendance.db"
)

# エンジン作成
engine = create_async_engine(
    DATABASE_URL,
    echo=False,  # 本番時は False
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {},
    poolclass=StaticPool if "sqlite" in DATABASE_URL else None,
)

# セッションファクトリ
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    pass


async def init_db():
    """テーブル作成 + WAL モード有効化（SQLite並行性向上）"""
    async with engine.begin() as conn:
        # SQLite WAL モード: 同時読み書き性能向上
        if "sqlite" in DATABASE_URL:
            await conn.execute(__import__("sqlalchemy").text("PRAGMA journal_mode=WAL"))
            await conn.execute(__import__("sqlalchemy").text("PRAGMA synchronous=NORMAL"))
            await conn.execute(__import__("sqlalchemy").text("PRAGMA cache_size=10000"))
            await conn.execute(__import__("sqlalchemy").text("PRAGMA foreign_keys=ON"))

        from backend import models  # noqa: F401
        await conn.run_sync(Base.metadata.create_all)


async def get_db():
    """FastAPI Depends で使用するDBセッション生成器"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
