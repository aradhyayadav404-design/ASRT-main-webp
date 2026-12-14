import re
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import require_roles
from app.models.cms import BrandSettings, NavigationItem, PageSection, PageVersion, SitePage
from app.models.users import AdminAuditLog, User
from app.schemas.cms import (
    BrandSettingsOut,
    BrandSettingsUpdate,
    NavigationItemInput,
    NavigationItemOut,
    PageSectionOut,
    PageSectionReorderRequest,
    PageSectionUpdate,
    SiteConfigOut,
    SitePageOut,
)

router = APIRouter(prefix="/cms", tags=["CMS & Owner Visual Control"])


async def _record_page_version(
    db: AsyncSession,
    page_id: str,
    user_id: str,
    summary: str,
) -> int:
    await db.flush()
    versions_res = await db.execute(
        select(PageVersion)
        .where(PageVersion.page_id == page_id)
        .order_by(PageVersion.version_number.desc())
        .limit(1)
    )
    latest = versions_res.scalar_one_or_none()
    next_version = (latest.version_number + 1) if latest else 1

    all_sections_res = await db.execute(
        select(PageSection)
        .where(PageSection.page_id == page_id)
        .order_by(PageSection.sort_order.asc())
    )
    snapshot_sections = [
        {
            "section_key": s.section_key,
            "section_type": s.section_type,
            "title": s.title,
            "sort_order": s.sort_order,
            "is_visible": s.is_visible,
            "content_json": s.content_json,
            "style_json": s.style_json,
            "animation_json": s.animation_json,
            "responsive_json": s.responsive_json,
        }
        for s in all_sections_res.scalars().all()
    ]

    db.add(
        PageVersion(
            page_id=page_id,
            version_number=next_version,
            status="published",
            change_summary=summary,
            snapshot_json={"sections": snapshot_sections},
            created_by_user_id=user_id,
        )
    )
    return next_version


@router.get("/site-config", response_model=SiteConfigOut)
async def get_site_config(db: AsyncSession = Depends(get_db)):
    brand_res = await db.execute(
        select(BrandSettings).where(BrandSettings.singleton_key == "primary")
    )
    brand = brand_res.scalar_one_or_none()
    if brand is None:
        raise HTTPException(status_code=500, detail="Brand settings not initialized.")

    nav_res = await db.execute(
        select(NavigationItem)
        .where(NavigationItem.is_visible.is_(True))
        .order_by(NavigationItem.sort_order.asc())
    )
    nav_rows = [
        n
        for n in nav_res.scalars().all()
        if brand.pit_shop_public_enabled or n.href not in ("/pit-stop", "/pit-shop")
    ]
    return SiteConfigOut(
        brand=BrandSettingsOut.model_validate(brand),
        navigation=[NavigationItemOut.model_validate(n) for n in nav_rows],
    )


@router.get("/pages/{slug}", response_model=SitePageOut)
async def get_public_page(slug: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(SitePage)
        .options(selectinload(SitePage.sections))
        .where(SitePage.slug == slug, SitePage.status == "published")
    )
    page = result.scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found.")
    return SitePageOut.from_public_page(page)


@router.get("/admin/pages/{slug}/preview", response_model=SitePageOut)
async def preview_page_admin(
    slug: str,
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    """Owner/editor preview endpoint returning draft, scheduled, or published page state."""
    result = await db.execute(
        select(SitePage)
        .options(selectinload(SitePage.sections))
        .where(SitePage.slug == slug)
    )
    page = result.scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found.")
    return SitePageOut.model_validate(page)


@router.patch("/admin/brand", response_model=BrandSettingsOut)
async def update_brand_settings(
    payload: BrandSettingsUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    brand_res = await db.execute(
        select(BrandSettings).where(BrandSettings.singleton_key == "primary")
    )
    brand = brand_res.scalar_one_or_none()
    if brand is None:
        raise HTTPException(status_code=404, detail="Brand settings not found.")

    changes = payload.model_dump(exclude_unset=True)
    if "discord_invite_url" in changes and changes["discord_invite_url"] is not None:
        raw_inv = changes["discord_invite_url"].strip()
        if raw_inv and not re.match(
            r"^https://(discord\.gg|discord\.com/invite|discordapp\.com/invite)/[A-Za-z0-9\-_]{2,64}/?$",
            raw_inv,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Discord invite URL must be a valid official invite link "
                    "(e.g. https://discord.gg/yourcode or https://discord.com/invite/yourcode), "
                    "or empty to clear."
                ),
            )
        changes["discord_invite_url"] = raw_inv
    for field, value in changes.items():
        setattr(brand, field, value)

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="brand.update",
            resource_type="brand_settings",
            resource_id=brand.id,
            metadata_json={"updated_fields": list(changes.keys())},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    await db.refresh(brand)
    return BrandSettingsOut.model_validate(brand)


@router.patch("/admin/sections/{section_id}", response_model=PageSectionOut)
async def update_page_section(
    section_id: str,
    payload: PageSectionUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    sec_res = await db.execute(select(PageSection).where(PageSection.id == section_id))
    section = sec_res.scalar_one_or_none()
    if section is None:
        raise HTTPException(status_code=404, detail="Page section not found.")

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(section, field, value)

    next_version = await _record_page_version(
        db, section.page_id, current_user.id, f"Updated section '{section.section_key}'"
    )
    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="cms.section.update",
            resource_type="page_section",
            resource_id=section.id,
            metadata_json={"section_key": section.section_key, "version": next_version},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    await db.refresh(section)
    return PageSectionOut.model_validate(section)


@router.put("/admin/pages/{slug}/sections/reorder", response_model=list[PageSectionOut])
async def reorder_page_sections(
    slug: str,
    payload: PageSectionReorderRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    page_res = await db.execute(
        select(SitePage)
        .options(selectinload(SitePage.sections))
        .where(SitePage.slug == slug)
    )
    page = page_res.scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found.")

    section_map = {s.id: s for s in page.sections}
    for item in payload.items:
        if item.section_id not in section_map:
            raise HTTPException(
                status_code=400,
                detail=f"Section '{item.section_id}' does not belong to page '{slug}'.",
            )
        section_map[item.section_id].sort_order = item.sort_order

    next_version = await _record_page_version(
        db, page.id, current_user.id, f"Reordered sections on page '{slug}'"
    )
    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="cms.sections.reorder",
            resource_type="site_page",
            resource_id=page.id,
            metadata_json={"slug": slug, "version": next_version, "count": len(payload.items)},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()

    ordered = sorted(page.sections, key=lambda s: s.sort_order)
    return [PageSectionOut.model_validate(s) for s in ordered]


@router.put("/admin/navigation", response_model=list[NavigationItemOut])
async def replace_navigation(
    items: list[NavigationItemInput],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    await db.execute(delete(NavigationItem))
    created: list[NavigationItem] = []
    for item in items:
        row = NavigationItem(**item.model_dump())
        db.add(row)
        created.append(row)
    await db.flush()

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="cms.navigation.replace",
            resource_type="navigation_items",
            resource_id="global",
            metadata_json={"item_count": len(created)},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return [NavigationItemOut.model_validate(r) for r in sorted(created, key=lambda x: x.sort_order)]
