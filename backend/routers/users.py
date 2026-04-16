"""
users.py - ユーザー管理 + 現場管理
"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, EmailStr
from backend.database import get_db
from backend.models import User, Site, Company, UserRole
from backend.auth import get_current_user, require_admin, get_password_hash

router = APIRouter(prefix="/api/users", tags=["users"])
public_users_router = APIRouter(tags=["users"])
sites_router = APIRouter(prefix="/api/sites", tags=["sites"])
companies_router = APIRouter(prefix="/api/companies", tags=["companies"])


class UserCreate(BaseModel):
    name: str
    email: str
    password: str
    role: str = "staff"
    site_id: Optional[int] = None
    employee_code: Optional[str] = None


class UserUpdate(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    site_id: Optional[int] = None
    employee_code: Optional[str] = None
    is_active: Optional[bool] = None


class SiteCreate(BaseModel):
    company_id: int
    name: str
    code: str
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    gps_radius_meters: int = 100


class CompanyCreate(BaseModel):
    name: str
    code: str


# ── ユーザー管理 ──────────────────────────────────

@router.post("")
async def create_user(
    body: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """ユーザー作成（管理者のみ）"""
    # メール重複チェック
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(400, f"メールアドレス [{body.email}] は既に登録されています")

    try:
        role = UserRole(body.role)
    except ValueError:
        raise HTTPException(400, f"ロールが不正です: {body.role}（admin / site_manager / staff）")

    user = User(
        name=body.name,
        email=body.email,
        hashed_password=get_password_hash(body.password),
        role=role,
        site_id=body.site_id,
        employee_code=body.employee_code,
    )
    db.add(user)
    await db.commit()
    return {"success": True, "user_id": user.id, "message": "ユーザーを作成しました"}


@router.get("")
@public_users_router.get("/users")
async def list_users(
    site_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ユーザー一覧（現場責任者は自現場のみ）"""
    query = select(User, Site.name.label("site_name")).outerjoin(Site, User.site_id == Site.id).where(User.is_active == True)
    if current_user.role == UserRole.SITE_MANAGER and current_user.site_id:
        query = query.where(User.site_id == current_user.site_id)
    elif site_id and current_user.role == UserRole.ADMIN:
        query = query.where(User.site_id == site_id)

    result = await db.execute(query.order_by(User.name))
    rows = result.all()
    return [
        {
            "id": u.id, "name": u.name, "email": u.email,
            "role": u.role.value, "site_id": u.site_id,
            "site_name": site_name,
            "employee_code": u.employee_code,
        }
        for u, site_name in rows
    ]


@router.patch("/{user_id}")
async def update_user(
    user_id: int,
    body: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """ユーザー更新（管理者のみ）"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(404, "ユーザーが見つかりません")

    if body.name is not None:
        user.name = body.name
    if body.role is not None:
        try:
            user.role = UserRole(body.role)
        except ValueError:
            raise HTTPException(400, f"ロールが不正です: {body.role}")
    if body.site_id is not None:
        user.site_id = body.site_id
    if body.employee_code is not None:
        user.employee_code = body.employee_code
    if body.is_active is not None:
        user.is_active = body.is_active

    await db.commit()
    return {"success": True, "message": "ユーザーを更新しました"}


# ── 現場管理 ──────────────────────────────────

@sites_router.post("")
async def create_site(
    body: SiteCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    site = Site(**body.model_dump())
    db.add(site)
    await db.commit()
    return {"success": True, "site_id": site.id}


@sites_router.get("")
async def list_sites(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(Site, Company.name.label("company_name")).join(
        Company, Site.company_id == Company.id
    ).where(Site.is_active == True)

    if current_user.role == UserRole.SITE_MANAGER and current_user.site_id:
        query = query.where(Site.id == current_user.site_id)

    result = await db.execute(query.order_by(Site.name))
    rows = result.all()
    return [
        {
            "id": s.id, "name": s.name, "code": s.code,
            "company_name": company_name,
            "location": s.location,
            "latitude": s.latitude, "longitude": s.longitude,
            "gps_radius_meters": s.gps_radius_meters,
        }
        for s, company_name in rows
    ]


# ── 企業管理 ──────────────────────────────────

@companies_router.post("")
async def create_company(
    body: CompanyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    existing = await db.execute(select(Company).where(Company.code == body.code))
    if existing.scalar_one_or_none():
        raise HTTPException(400, f"企業コード [{body.code}] は既に存在します")
    company = Company(name=body.name, code=body.code)
    db.add(company)
    await db.commit()
    return {"success": True, "company_id": company.id}


@companies_router.get("")
async def list_companies(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Company).order_by(Company.name))
    companies = result.scalars().all()
    return [{"id": c.id, "name": c.name, "code": c.code} for c in companies]
