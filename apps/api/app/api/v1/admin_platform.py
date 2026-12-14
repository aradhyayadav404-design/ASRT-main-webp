"""
Owner Admin Control Centre API — Pit Stop Retailers/Feeds/Matching/Analytics,
Driver Simulator Sync & Manual Review, and Audited Social Moderation.

Security & Integrity Invariants:
- All endpoints protected by require_roles("owner", "admin").
- Every mutating or sensitive inspection action records an immutable AdminAuditLog entry.
- Retailer API credentials are encrypted via Fernet and NEVER returned in plaintext.
- Admins CANNOT browse arbitrary private conversations — ONLY messages explicitly reported
  via a UserReport can be inspected, and every inspection is logged to AdminAuditLog.
- Manual simulator review sets verification_status="admin_verified" (NEVER "provider_verified").
"""

from datetime import datetime, timedelta, timezone
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.crypto import encrypt_secret
from app.core.database import get_db
from app.core.security import require_roles
from app.models.drivers import (
    DriverNotification,
    DriverProfile,
    DriverProviderSyncJob,
    DriverSimulatorProfile,
)
from app.models.marketplace import (
    AffiliateClickEvent,
    AffiliateCommissionReport,
    CanonicalProduct,
    ProductCategory,
    ProductMatchingReview,
    Retailer,
    RetailerImportJob,
    RetailerIntegration,
    RetailerOffer,
)
from app.models.social import DirectMessage, UserReport
from app.models.users import AdminAuditLog, User
from app.services.marketplace import (
    CATEGORY_ALIASES,
    INDIAN_RETAILER_PROSPECTS,
    STALE_OFFER_DAYS,
    build_canonical_key,
    build_offer_affiliate_url,
    catalogue_categories,
    evaluate_conservative_match,
    feed_hostname,
    import_retailer_feed_items,
    is_bundle_text,
    unavailable_price,
    make_slug,
    parse_feed_payload,
    safe_http_url,
)

router = APIRouter(prefix="/admin", tags=["Owner Admin Control Centre"])


def _audit(
    db: AsyncSession,
    *,
    actor: User,
    action: str,
    resource_type: str,
    resource_id: str | None,
    request: Request,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            actor_user_id=actor.id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            metadata_json=metadata or {},
            ip_address=request.client.host if request.client else None,
        )
    )


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class RetailerCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str | None = Field(default=None, max_length=120)
    website_url: str = Field(default="", max_length=512)
    logo_url: str = Field(default="", max_length=512)
    contact_email: str = Field(default="", max_length=255)
    country_code: str = Field(default="IN", max_length=8)
    affiliate_program_name: str = Field(default="", max_length=160)
    affiliate_status: str = Field(default="prospect", pattern=r"^(prospect|pending|approved|paused)$")
    is_active: bool = True
    is_test_data: bool = False
    disclosure_text: str = Field(default="", max_length=320)
    notes: str = Field(default="", max_length=2000)


class RetailerUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    website_url: str | None = Field(default=None, max_length=512)
    logo_url: str | None = Field(default=None, max_length=512)
    contact_email: str | None = Field(default=None, max_length=255)
    affiliate_program_name: str | None = Field(default=None, max_length=160)
    affiliate_status: str | None = Field(
        default=None, pattern=r"^(prospect|pending|approved|paused)$"
    )
    is_active: bool | None = None
    disclosure_text: str | None = Field(default=None, max_length=320)
    notes: str | None = Field(default=None, max_length=2000)


class RetailerIntegrationUpsertRequest(BaseModel):
    adapter_type: str = Field(
        default="json_feed", pattern=r"^(manual|json_feed|csv_feed|xml_feed|authorized_api)$"
    )
    feed_url: str = Field(default="", max_length=512)
    # Plaintext dict submitted once; encrypted with Fernet at rest and NEVER returned!
    api_credentials: dict[str, str] | None = None
    clear_credentials: bool = False
    field_mapping: dict[str, str] = Field(default_factory=dict)
    affiliate_url_template: str = Field(default="", max_length=512)
    affiliate_params: dict[str, str] = Field(default_factory=dict)
    sync_interval_minutes: int = Field(default=360, ge=15, le=10080)
    is_enabled: bool = True
    auto_refresh: bool = False


class FeedImportPayloadRequest(BaseModel):
    adapter_type: str = Field(
        default="json_feed", pattern=r"^(manual|json_feed|csv_feed|xml_feed|authorized_api)$"
    )
    raw_content: str = Field(min_length=2, max_length=500_000)
    field_mapping: dict[str, str] | None = None
    auto_publish: bool = False
    is_test_data: bool = False


class MatchingReviewDecisionRequest(BaseModel):
    decision: str = Field(pattern=r"^(approved_merge|created_new|rejected)$")
    target_canonical_product_id: str | None = None
    publish_offer: bool = True


class OfferAdminUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    offer_status: str | None = Field(
        default=None, pattern=r"^(pending_review|published|paused|broken|expired)$"
    )
    canonical_product_id: str | None = None
    price_inr: int | None = Field(default=None, ge=1, le=2_147_483_647)
    retailer_title: str | None = Field(default=None, min_length=1, max_length=260)
    retailer_product_url: str | None = Field(default=None, max_length=512)
    affiliate_url: str | None = Field(default=None, max_length=512)
    shipping_info: str | None = Field(default=None, max_length=240)
    verified_now: bool = False
    availability_status: str | None = Field(
        default=None, pattern=r"^(in_stock|low_stock|preorder|out_of_stock|check_retailer)$"
    )


class ProductAdminUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str | None = Field(default=None, min_length=2, max_length=220)
    brand: str | None = Field(default=None, min_length=1, max_length=100)
    model: str | None = Field(default=None, min_length=1, max_length=140)
    variant: str | None = Field(default=None, min_length=1, max_length=140)
    category: str | None = Field(default=None, min_length=1, max_length=48)
    description: str | None = Field(default=None, max_length=4000)
    image_url: str | None = Field(default=None, max_length=512)
    is_published: bool | None = None
    sponsored_label: str | None = Field(default=None, max_length=120)
    specs: dict[str, Any] | None = None
    compatible_accessories: list[str] | None = None


class CategoryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    label: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=240)
    is_enabled: bool = True


class CommissionReportCreateRequest(BaseModel):
    retailer_id: str
    period_start: datetime
    period_end: datetime
    reported_conversions: int = Field(ge=0)
    confirmed_sales: int = Field(ge=0)
    reported_commission_inr: int = Field(ge=0)
    confirmed_paid_commission_inr: int = Field(ge=0)
    source_reference: str = Field(default="", max_length=255)
    notes: str = Field(default="", max_length=2000)


class AdminSimulatorReviewRequest(BaseModel):
    verification_status: str = Field(pattern=r"^(admin_verified|unverified|self_declared)$")
    notes: str = Field(default="", max_length=500)


class AdminReportDecisionRequest(BaseModel):
    status: str = Field(pattern=r"^(under_review|resolved|dismissed)$")
    resolution_notes: str = Field(default="", max_length=2000)


class UserSuspensionRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# ---------------------------------------------------------------------------
# Pit Stop Retailers, Prospects & Encrypted Integrations
# ---------------------------------------------------------------------------
def _serialize_retailer(r: Retailer) -> dict[str, Any]:
    integration = r.integrations[0] if r.integrations else None
    return {
        "id": r.id,
        "slug": r.slug,
        "name": r.name,
        "logo_url": r.logo_url,
        "website_url": r.website_url,
        "contact_email": r.contact_email,
        "country_code": r.country_code,
        "affiliate_program_name": r.affiliate_program_name,
        "affiliate_status": r.affiliate_status,
        "is_active": r.is_active,
        "is_test_data": r.is_test_data,
        "disclosure_text": r.disclosure_text,
        "notes": r.notes,
        "offer_count": len(r.offers),
        "created_at": r.created_at.isoformat(),
        "integration": (
            {
                "id": integration.id,
                "adapter_type": integration.adapter_type,
                "feed_url": integration.feed_url,
                "has_credentials": bool(integration.encrypted_credentials),
                "field_mapping": integration.field_mapping_json,
                "affiliate_url_template": integration.affiliate_url_template,
                "affiliate_params": integration.affiliate_params_json,
                "sync_interval_minutes": integration.sync_interval_minutes,
                "is_enabled": integration.is_enabled,
                "auto_refresh": integration.auto_refresh,
                "last_attempt_at": integration.last_attempt_at,
                "last_synced_at": (
                    integration.last_synced_at.isoformat() if integration.last_synced_at else None
                ),
                "last_sync_status": integration.last_sync_status,
                "last_sync_error": integration.last_sync_error,
            }
            if integration
            else None
        ),
    }


@router.get("/pit-stop/prospects")
async def admin_list_indian_prospects(
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    return {
        "label": "Prospects only — not confirmed partners until approved in ASRT Admin.",
        "prospects": INDIAN_RETAILER_PROSPECTS,
    }


@router.get("/pit-stop/retailers")
async def admin_list_retailers(
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations), selectinload(Retailer.offers))
            .order_by(Retailer.created_at.desc())
        )
    ).scalars().unique().all()
    return [_serialize_retailer(r) for r in rows]


@router.post("/pit-stop/retailers", status_code=status.HTTP_201_CREATED)
async def admin_create_retailer(
    payload: RetailerCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    slug = make_slug(payload.slug or payload.name)[:120]
    exists = (
        await db.execute(select(Retailer.id).where(Retailer.slug == slug))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"Retailer slug '{slug}' already exists.")

    r = Retailer(
        slug=slug,
        name=payload.name.strip(),
        logo_url=safe_http_url(payload.logo_url),
        website_url=safe_http_url(payload.website_url),
        contact_email=payload.contact_email.strip(),
        country_code=payload.country_code.strip().upper() or "IN",
        affiliate_program_name=payload.affiliate_program_name.strip(),
        affiliate_status=payload.affiliate_status,
        is_active=payload.is_active,
        is_test_data=payload.is_test_data,
        disclosure_text=payload.disclosure_text.strip(),
        notes=payload.notes.strip(),
    )
    db.add(r)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.retailer.create",
        resource_type="retailer",
        resource_id=r.id,
        request=request,
        metadata={"slug": r.slug, "affiliate_status": r.affiliate_status},
    )
    retailer_pk = r.id
    await db.commit()
    db.expire_all()
    loaded = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations), selectinload(Retailer.offers))
            .where(Retailer.id == retailer_pk)
        )
    ).scalar_one()
    return _serialize_retailer(loaded)


@router.patch("/pit-stop/retailers/{retailer_id}")
async def admin_update_retailer(
    retailer_id: str,
    payload: RetailerUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    r = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations), selectinload(Retailer.offers))
            .where(Retailer.id == retailer_id)
        )
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in changes.items():
        if k in ("website_url", "logo_url") and v is not None:
            v = safe_http_url(v)
        setattr(r, k, v)

    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.retailer.update",
        resource_type="retailer",
        resource_id=r.id,
        request=request,
        metadata={"fields": list(changes.keys()), "is_active": r.is_active},
    )
    await db.commit()
    await db.refresh(r)
    return _serialize_retailer(r)


@router.put("/pit-stop/retailers/{retailer_id}/integration")
async def admin_upsert_retailer_integration(
    retailer_id: str,
    payload: RetailerIntegrationUpsertRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    r = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations), selectinload(Retailer.offers))
            .where(Retailer.id == retailer_id)
        )
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    integ = r.integrations[0] if r.integrations else None
    if payload.auto_refresh and (not payload.is_enabled or payload.adapter_type == "manual" or not payload.feed_url):
        raise HTTPException(status_code=422, detail="Choose a feed format and HTTPS URL for automatic refresh.")
    if payload.feed_url:
        try:
            feed_hostname(payload.feed_url)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.api_credentials:
        if set(payload.api_credentials) not in ({"api_key"}, {"bearer_token"}) or any(
            not value or not value.isascii() or not value.isprintable() or len(value) > 2048
            for value in payload.api_credentials.values()
        ):
            raise HTTPException(status_code=422, detail="Provide one valid API key or bearer token.")
    if integ and integ.feed_url != payload.feed_url and integ.encrypted_credentials and not (
        payload.clear_credentials or payload.api_credentials
    ):
        raise HTTPException(status_code=409, detail="Replace or clear the saved credential before changing the URL.")
    if integ is None:
        integ = RetailerIntegration(retailer_id=r.id)
        db.add(integ)

    if integ.feed_url != payload.feed_url:
        integ.last_synced_at = None
        integ.last_sync_status = "never"
        integ.last_sync_error = ""
    integ.auto_refresh = payload.auto_refresh
    integ.last_attempt_at = None
    integ.adapter_type = payload.adapter_type
    integ.feed_url = safe_http_url(payload.feed_url)
    integ.field_mapping_json = payload.field_mapping
    integ.affiliate_url_template = payload.affiliate_url_template.strip()
    integ.affiliate_params_json = payload.affiliate_params
    integ.sync_interval_minutes = payload.sync_interval_minutes
    integ.is_enabled = payload.is_enabled

    if payload.clear_credentials:
        integ.encrypted_credentials = ""
    elif payload.api_credentials:
        integ.encrypted_credentials = encrypt_secret(json.dumps(payload.api_credentials))

    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.integration.upsert",
        resource_type="retailer_integration",
        resource_id=r.id,
        request=request,
        metadata={
            "adapter_type": integ.adapter_type,
            "credentials_updated": bool(payload.api_credentials or payload.clear_credentials),
        },
    )
    retailer_pk = r.id
    await db.commit()
    db.expire_all()
    loaded = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations), selectinload(Retailer.offers))
            .where(Retailer.id == retailer_pk)
        )
    ).scalar_one()
    return _serialize_retailer(loaded)


@router.post("/pit-stop/retailers/{retailer_id}/test-feed")
async def admin_test_retailer_feed(
    retailer_id: str,
    payload: FeedImportPayloadRequest,
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    r = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations))
            .where(Retailer.id == retailer_id)
        )
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    integ = r.integrations[0] if r.integrations else None
    mapping = payload.field_mapping if payload.field_mapping is not None else (integ.field_mapping_json if integ else {})
    try:
        items = parse_feed_payload(
            adapter_type=payload.adapter_type,
            raw_content=payload.raw_content,
            field_mapping=mapping,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Feed validation failed: {exc}") from exc

    return {
        "valid": True,
        "item_count": len(items),
        "sample": [
            {
                "external_product_id": i.external_product_id,
                "retailer_title": i.retailer_title,
                "brand": i.brand,
                "model": i.model,
                "variant": i.variant,
                "category": i.category,
                "price_inr": i.price_inr,
                "availability_status": i.availability_status,
            }
            for i in items[:10]
        ],
    }


@router.post("/pit-stop/retailers/{retailer_id}/preview-import")
async def admin_preview_retailer_import(
    retailer_id: str,
    payload: FeedImportPayloadRequest,
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    """Dry-run preview: classifies every feed item (exact_match, ambiguous_review, create_new) without DB writes."""
    r = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations))
            .where(Retailer.id == retailer_id)
        )
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    integ = r.integrations[0] if r.integrations else None
    mapping = payload.field_mapping if payload.field_mapping is not None else (integ.field_mapping_json if integ else {})
    try:
        items = parse_feed_payload(
            adapter_type=payload.adapter_type,
            raw_content=payload.raw_content,
            field_mapping=mapping,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Feed parsing failed: {exc}") from exc

    preview_rows = []
    for item in items:
        decision, cand, conf, reason = await evaluate_conservative_match(
            db, item, is_test_data=payload.is_test_data or r.is_test_data
        )
        aff_url, aff_ok = build_offer_affiliate_url(
            item.retailer_product_url, item.affiliate_url, r, integ
        )
        preview_rows.append(
            {
                "external_product_id": item.external_product_id,
                "retailer_title": item.retailer_title,
                "price_inr": item.price_inr,
                "availability_status": item.availability_status,
                "decision": decision,
                "confidence": conf,
                "reason": reason,
                "matched_canonical_product": (
                    {"id": cand.id, "slug": cand.slug, "name": cand.name} if cand else None
                ),
                "is_affiliate_approved": aff_ok,
                "resolved_affiliate_url": aff_url,
            }
        )

    return {"dry_run": True, "item_count": len(preview_rows), "items": preview_rows}


@router.post("/pit-stop/retailers/{retailer_id}/import")
async def admin_execute_retailer_import(
    retailer_id: str,
    payload: FeedImportPayloadRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    r = (
        await db.execute(
            select(Retailer)
            .options(selectinload(Retailer.integrations))
            .where(Retailer.id == retailer_id)
        )
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    integ = r.integrations[0] if r.integrations else None
    mapping = payload.field_mapping if payload.field_mapping is not None else (integ.field_mapping_json if integ else {})
    try:
        items = parse_feed_payload(
            adapter_type=payload.adapter_type,
            raw_content=payload.raw_content,
            field_mapping=mapping,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Feed parsing failed: {exc}") from exc

    try:
        job = await import_retailer_feed_items(
            db,
            retailer=r,
            integration=integ,
            items=items,
            adapter_type=payload.adapter_type,
            auto_publish=payload.auto_publish,
            is_test_data=payload.is_test_data or r.is_test_data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (DataError, IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="Check product identifiers, lengths and duplicate variants.") from exc
    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.feed.import",
        resource_type="retailer_import_job",
        resource_id=job.id,
        request=request,
        metadata={
            "retailer_id": r.id,
            "items_processed": job.items_processed,
            "offers_created": job.offers_created,
            "offers_updated": job.offers_updated,
            "queued_for_review": job.queued_for_review,
        },
    )
    await db.commit()
    return {
        "job_id": job.id,
        "status": job.status,
        "items_processed": job.items_processed,
        "offers_created": job.offers_created,
        "offers_updated": job.offers_updated,
        "queued_for_review": job.queued_for_review,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


@router.get("/pit-stop/import-jobs")
async def admin_list_import_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(RetailerImportJob, Retailer.name)
            .join(Retailer, RetailerImportJob.retailer_id == Retailer.id)
            .order_by(RetailerImportJob.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": j.id,
            "retailer_id": j.retailer_id,
            "retailer_name": r_name,
            "adapter_type": j.adapter_type,
            "status": j.status,
            "items_processed": j.items_processed,
            "offers_created": j.offers_created,
            "offers_updated": j.offers_updated,
            "queued_for_review": j.queued_for_review,
            "error_message": j.error_message,
            "completed_at": j.completed_at.isoformat() if j.completed_at else None,
        }
        for j, r_name in rows
    ]


# ---------------------------------------------------------------------------
# Matching Review Queue, Offers & Canonical Products
# ---------------------------------------------------------------------------
@router.get("/pit-stop/matching-reviews")
async def admin_list_matching_reviews(
    status_filter: str = Query(default="pending", alias="status"),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(ProductMatchingReview)
            .where(ProductMatchingReview.status == status_filter)
            .order_by(ProductMatchingReview.created_at.desc())
            .limit(100)
        )
    ).scalars().all()

    out = []
    for rev in rows:
        offer = (
            await db.execute(
                select(RetailerOffer)
                .options(selectinload(RetailerOffer.retailer))
                .where(RetailerOffer.id == rev.offer_id)
            )
        ).scalar_one_or_none()
        cand = None
        if rev.suggested_canonical_product_id:
            cand = (
                await db.execute(
                    select(CanonicalProduct).where(
                        CanonicalProduct.id == rev.suggested_canonical_product_id
                    )
                )
            ).scalar_one_or_none()
        out.append(
            {
                "id": rev.id,
                "status": rev.status,
                "confidence_score": rev.confidence_score,
                "match_reason": rev.match_reason,
                "created_at": rev.created_at.isoformat(),
                "offer": (
                    {
                        "id": offer.id,
                        "retailer_name": offer.retailer.name if offer.retailer else "",
                        "retailer_title": offer.retailer_title,
                        "brand_raw": offer.brand_raw,
                        "model_code": offer.model_code,
                        "variant_raw": offer.variant_raw,
                        "price_inr": offer.price_inr,
                        "availability_status": offer.availability_status,
                    }
                    if offer
                    else None
                ),
                "suggested_product": (
                    {
                        "id": cand.id,
                        "slug": cand.slug,
                        "brand": cand.brand,
                        "name": cand.name,
                        "model": cand.model,
                        "variant": cand.variant,
                    }
                    if cand
                    else None
                ),
            }
        )
    return out


@router.post("/pit-stop/matching-reviews/{review_id}/decide")
async def admin_decide_matching_review(
    review_id: str,
    payload: MatchingReviewDecisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    rev = (
        await db.execute(
            select(ProductMatchingReview).where(ProductMatchingReview.id == review_id)
        )
    ).scalar_one_or_none()
    if rev is None or rev.status != "pending":
        raise HTTPException(status_code=404, detail="Pending matching review not found.")

    offer = (
        await db.execute(select(RetailerOffer).where(RetailerOffer.id == rev.offer_id))
    ).scalar_one_or_none()
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found.")

    now = datetime.now(timezone.utc)
    if payload.decision == "approved_merge":
        target_id = payload.target_canonical_product_id or rev.suggested_canonical_product_id
        if not target_id:
            raise HTTPException(status_code=400, detail="Target canonical product ID is required.")
        target = await db.get(CanonicalProduct, target_id)
        if target is None or target.is_test_data != offer.is_test_data:
            raise HTTPException(status_code=409, detail="Select a product in the same test or live catalogue.")
        offer.canonical_product_id = target_id
        offer.offer_status = "published" if payload.publish_offer else "pending_review"
    elif payload.decision == "created_new":
        bundle = is_bundle_text(offer.retailer_title, offer.variant_raw)
        ckey = build_canonical_key(
            offer.brand_raw, offer.model_code or offer.retailer_title, offer.variant_raw or "Standard", bundle
        )
        if offer.is_test_data:
            ckey = f"test::{ckey}"
        # Ensure canonical_key uniqueness if an identical key already exists
        dup_key = (
            await db.execute(select(CanonicalProduct.id).where(CanonicalProduct.canonical_key == ckey))
        ).scalar_one_or_none()
        if dup_key:
            ckey = f"{ckey}::{offer.id[:6]}"
        slug = make_slug(f"{offer.brand_raw} {offer.retailer_title}")
        dup_slug = (
            await db.execute(select(CanonicalProduct.id).where(CanonicalProduct.slug == slug))
        ).scalar_one_or_none()
        if dup_slug:
            slug = f"{slug}-{offer.id[:6]}"
        new_cp = CanonicalProduct(
            slug=slug,
            brand=offer.brand_raw or "Unbranded",
            name=offer.retailer_title[:220],
            model=offer.model_code or offer.retailer_title[:140],
            variant=offer.variant_raw or "Standard",
            category=offer.category_raw or "accessory",
            canonical_key=ckey,
            image_url=offer.image_url,
            is_published=payload.publish_offer,
            is_test_data=offer.is_test_data,
        )
        db.add(new_cp)
        await db.flush()
        offer.canonical_product_id = new_cp.id
        offer.offer_status = "published" if payload.publish_offer else "pending_review"
    elif payload.decision == "rejected":
        offer.offer_status = "paused"

    rev.status = payload.decision
    rev.reviewed_by_user_id = current_user.id
    rev.reviewed_at = now
    _audit(
        db,
        actor=current_user,
        action=f"admin.pit_stop.matching.{payload.decision}",
        resource_type="product_matching_review",
        resource_id=rev.id,
        request=request,
        metadata={"offer_id": offer.id, "canonical_product_id": offer.canonical_product_id},
    )
    await db.commit()
    return {
        "review_id": rev.id,
        "decision": rev.status,
        "offer_id": offer.id,
        "canonical_product_id": offer.canonical_product_id,
        "offer_status": offer.offer_status,
    }


@router.get("/pit-stop/offers")
async def admin_list_offers(
    status_filter: str | None = Query(default=None, alias="status"),
    stale_only: bool = Query(default=False),
    product_id: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    query = select(RetailerOffer).options(
        selectinload(RetailerOffer.retailer),
        selectinload(RetailerOffer.canonical_product),
    )
    if status_filter:
        query = query.where(RetailerOffer.offer_status == status_filter)
    if product_id:
        query = query.where(RetailerOffer.canonical_product_id == product_id)
    if stale_only:
        query = query.where(or_(
            RetailerOffer.feed_unavailable.is_(True),
            RetailerOffer.last_synced_at < datetime.now(timezone.utc) - timedelta(days=STALE_OFFER_DAYS),
        ))
    rows = (
        await db.execute(query.order_by(RetailerOffer.last_synced_at.desc(), RetailerOffer.id).offset(offset).limit(200))
    ).scalars().unique().all()

    out = []
    for o in rows:
        stale = unavailable_price(o)
        if stale_only and not stale:
            continue
        out.append(
            {
                "id": o.id,
                "retailer_id": o.retailer_id,
                "retailer_name": o.retailer.name if o.retailer else "",
                "retailer_active": o.retailer.is_active if o.retailer else False,
                "canonical_product_id": o.canonical_product_id,
                "canonical_product_name": o.canonical_product.name if o.canonical_product else None,
                "canonical_product_slug": o.canonical_product.slug if o.canonical_product else None,
                "retailer_title": o.retailer_title,
                "retailer_product_url": o.retailer_product_url,
                "affiliate_url": o.affiliate_url,
                "shipping_info": o.shipping_info,
                "source_type": o.source_type,
                "price_inr": o.price_inr,
                "availability_status": o.availability_status,
                "offer_status": o.offer_status,
                "is_affiliate_approved": o.is_affiliate_approved,
                "is_stale": stale,
                "is_test_data": o.is_test_data,
                "last_synced_at": o.last_synced_at.isoformat(),
            }
        )
    return out


@router.patch("/pit-stop/offers/{offer_id}")
async def admin_update_offer(
    offer_id: str,
    payload: OfferAdminUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    offer = (
        await db.execute(select(RetailerOffer).where(RetailerOffer.id == offer_id))
    ).scalar_one_or_none()
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found.")

    changes = payload.model_dump(exclude_unset=True, exclude_none=True, exclude={"verified_now"})
    if not payload.verified_now and any(
        field in changes and changes[field] != getattr(offer, field)
        for field in ("price_inr", "availability_status")
    ):
        raise HTTPException(status_code=422, detail="Verify the current retailer price and stock before changing them.")
    if "canonical_product_id" in changes or payload.offer_status == "published":
        target_id = changes.get("canonical_product_id", offer.canonical_product_id)
        target = await db.get(CanonicalProduct, target_id) if target_id else None
        if target is None or target.is_test_data != offer.is_test_data:
            raise HTTPException(status_code=409, detail="Match the offer to a product in the same catalogue first.")
    if "retailer_product_url" in changes and not safe_http_url(payload.retailer_product_url):
        raise HTTPException(status_code=422, detail="Use a valid retailer product URL.")
    if payload.affiliate_url:
        retailer = await db.get(Retailer, offer.retailer_id)
        if not safe_http_url(payload.affiliate_url) or not retailer or retailer.affiliate_status != "approved":
            raise HTTPException(status_code=422, detail="A valid URL and an approved affiliate programme are required.")
    if "affiliate_url" in changes:
        offer.is_affiliate_approved = bool(payload.affiliate_url)
    elif "retailer_product_url" in changes and offer.retailer_product_url != payload.retailer_product_url:
        offer.affiliate_url = ""
        offer.is_affiliate_approved = False
    if payload.verified_now:
        offer.last_synced_at = datetime.now(timezone.utc)
        offer.feed_unavailable = False
        offer.source_type = "manual_approved"
    for k, v in changes.items():
        setattr(offer, k, v)
    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.offer.update",
        resource_type="retailer_offer",
        resource_id=offer.id,
        request=request,
        metadata={"fields": list(changes), "verified_now": payload.verified_now},
    )
    await db.commit()
    return {"id": offer.id, "offer_status": offer.offer_status, "price_inr": offer.price_inr}


@router.get("/pit-stop/categories")
async def admin_categories(
    db: AsyncSession = Depends(get_db),
    _actor: User = Depends(require_roles("owner", "admin")),
):
    return list((await catalogue_categories(db)).values())


@router.put("/pit-stop/categories/{key}")
async def save_category(
    key: str,
    payload: CategoryRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_roles("owner")),
):
    if not key or key == "all" or key in CATEGORY_ALIASES or len(key) > 48 or key != make_slug(key).replace("-", "_"):
        raise HTTPException(status_code=422, detail="Choose a unique category key in lower case with underscores.")
    row = await db.get(ProductCategory, key)
    if not row:
        row = ProductCategory(key=key)
        db.add(row)
    row.label = payload.label
    row.note = payload.note
    row.is_enabled = payload.is_enabled
    _audit(db, actor=actor, action="admin.pit_stop.category.save", resource_type="product_category",
           resource_id=None, request=request, metadata={"key": key, "is_enabled": payload.is_enabled})
    await db.commit()
    return {"key": key, **payload.model_dump()}


@router.get("/pit-stop/products")
async def admin_list_canonical_products(
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=120),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(CanonicalProduct)
            .options(selectinload(CanonicalProduct.offers))
            .where(or_(CanonicalProduct.name.icontains(q, autoescape=True),
                       CanonicalProduct.model.icontains(q, autoescape=True),
                       CanonicalProduct.brand.icontains(q, autoescape=True)))
            .order_by(CanonicalProduct.created_at.desc(), CanonicalProduct.id)
            .offset(offset)
            .limit(200)
        )
    ).scalars().unique().all()
    return [
        {
            "id": cp.id,
            "slug": cp.slug,
            "brand": cp.brand,
            "name": cp.name,
            "model": cp.model,
            "variant": cp.variant,
            "category": cp.category,
            "description": cp.description,
            "image_url": cp.image_url,
            "is_published": cp.is_published,
            "is_test_data": cp.is_test_data,
            "sponsored_label": cp.sponsored_label,
            "view_count": cp.view_count,
            "offer_count": len(cp.offers),
        }
        for cp in rows
    ]


@router.patch("/pit-stop/products/{product_id}")
async def admin_update_canonical_product(
    product_id: str,
    payload: ProductAdminUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    cp = (
        await db.execute(select(CanonicalProduct).where(CanonicalProduct.id == product_id))
    ).scalar_one_or_none()
    if cp is None:
        raise HTTPException(status_code=404, detail="Canonical product not found.")

    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if payload.image_url and not safe_http_url(payload.image_url):
        raise HTTPException(status_code=422, detail="Use a valid product image URL.")
    if payload.category and payload.category != cp.category and payload.category not in await catalogue_categories(db):
        raise HTTPException(status_code=422, detail="Create the product category before assigning it.")
    if "specs" in changes:
        cp.specs_json = changes.pop("specs") or {}
    if "compatible_accessories" in changes:
        cp.compatible_accessories_json = changes.pop("compatible_accessories") or []
    for k, v in changes.items():
        setattr(cp, k, v)

    if {"brand", "model", "variant", "name"} & changes.keys():
        key = build_canonical_key(cp.brand, cp.model, cp.variant, is_bundle_text(cp.name, cp.variant))
        cp.canonical_key = f"test::{key}" if cp.is_test_data else key
        if await db.scalar(select(CanonicalProduct.id).where(
            CanonicalProduct.canonical_key == cp.canonical_key, CanonicalProduct.id != cp.id,
        )):
            raise HTTPException(status_code=409, detail="That model and variant already exist in this catalogue.")

    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.product.update",
        resource_type="canonical_product",
        resource_id=cp.id,
        request=request,
        metadata={"is_published": cp.is_published, "sponsored_label": cp.sponsored_label},
    )
    await db.commit()
    return {"id": cp.id, "slug": cp.slug, "is_published": cp.is_published}


# ---------------------------------------------------------------------------
# Affiliate Analytics & Commission Reconciliation (Honest Separation)
# ---------------------------------------------------------------------------
@router.get("/pit-stop/analytics")
async def admin_pit_stop_analytics(
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    """
    Strictly separates:
    - Product views & offer views
    - Outbound clicks (affiliate vs non-affiliate)
    - Reported conversions vs confirmed sales (from imported retailer reports ONLY)
    - Reported commission vs confirmed paid commission
    """
    retailers = (
        await db.execute(select(Retailer).order_by(Retailer.name.asc()))
    ).scalars().all()

    total_product_views = (
        await db.execute(select(func.coalesce(func.sum(CanonicalProduct.view_count), 0)))
    ).scalar_one() or 0

    by_retailer = []
    totals = {
        "product_views": int(total_product_views),
        "offer_views": 0,
        "affiliate_clicks": 0,
        "non_affiliate_clicks": 0,
        "reported_conversions": 0,
        "confirmed_sales": 0,
        "reported_commission_inr": 0,
        "confirmed_paid_commission_inr": 0,
    }

    for r in retailers:
        offer_views = (
            await db.execute(
                select(func.coalesce(func.sum(RetailerOffer.view_count), 0)).where(
                    RetailerOffer.retailer_id == r.id
                )
            )
        ).scalar_one() or 0
        aff_clicks = (
            await db.execute(
                select(func.count(AffiliateClickEvent.id)).where(
                    AffiliateClickEvent.retailer_id == r.id,
                    AffiliateClickEvent.is_affiliate.is_(True),
                )
            )
        ).scalar_one() or 0
        std_clicks = (
            await db.execute(
                select(func.count(AffiliateClickEvent.id)).where(
                    AffiliateClickEvent.retailer_id == r.id,
                    AffiliateClickEvent.is_affiliate.is_(False),
                )
            )
        ).scalar_one() or 0
        rep_row = (
            await db.execute(
                select(
                    func.coalesce(func.sum(AffiliateCommissionReport.reported_conversions), 0),
                    func.coalesce(func.sum(AffiliateCommissionReport.confirmed_sales), 0),
                    func.coalesce(func.sum(AffiliateCommissionReport.reported_commission_inr), 0),
                    func.coalesce(
                        func.sum(AffiliateCommissionReport.confirmed_paid_commission_inr), 0
                    ),
                ).where(AffiliateCommissionReport.retailer_id == r.id)
            )
        ).one()

        entry = {
            "retailer_id": r.id,
            "retailer_name": r.name,
            "affiliate_status": r.affiliate_status,
            "is_active": r.is_active,
            "offer_views": int(offer_views),
            "affiliate_clicks": int(aff_clicks),
            "non_affiliate_clicks": int(std_clicks),
            "reported_conversions": int(rep_row[0]),
            "confirmed_sales": int(rep_row[1]),
            "reported_commission_inr": int(rep_row[2]),
            "confirmed_paid_commission_inr": int(rep_row[3]),
        }
        by_retailer.append(entry)
        for k in (
            "offer_views",
            "affiliate_clicks",
            "non_affiliate_clicks",
            "reported_conversions",
            "confirmed_sales",
            "reported_commission_inr",
            "confirmed_paid_commission_inr",
        ):
            totals[k] += entry[k]

    return {
        "note": (
            "Clicks record outbound redirects only. Reported conversions, confirmed sales, "
            "and commission figures come exclusively from imported retailer/affiliate reports."
        ),
        "totals": totals,
        "by_retailer": by_retailer,
    }


@router.get("/pit-stop/commission-reports")
async def admin_list_commission_reports(
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(AffiliateCommissionReport, Retailer.name)
            .join(Retailer, AffiliateCommissionReport.retailer_id == Retailer.id)
            .order_by(AffiliateCommissionReport.period_end.desc())
            .limit(100)
        )
    ).all()
    return [
        {
            "id": rep.id,
            "retailer_id": rep.retailer_id,
            "retailer_name": r_name,
            "period_start": rep.period_start.isoformat(),
            "period_end": rep.period_end.isoformat(),
            "reported_conversions": rep.reported_conversions,
            "confirmed_sales": rep.confirmed_sales,
            "reported_commission_inr": rep.reported_commission_inr,
            "confirmed_paid_commission_inr": rep.confirmed_paid_commission_inr,
            "source_reference": rep.source_reference,
            "notes": rep.notes,
        }
        for rep, r_name in rows
    ]


@router.post("/pit-stop/commission-reports", status_code=status.HTTP_201_CREATED)
async def admin_create_commission_report(
    payload: CommissionReportCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    r = (
        await db.execute(select(Retailer).where(Retailer.id == payload.retailer_id))
    ).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Retailer not found.")

    rep = AffiliateCommissionReport(
        retailer_id=r.id,
        period_start=payload.period_start,
        period_end=payload.period_end,
        reported_conversions=payload.reported_conversions,
        confirmed_sales=payload.confirmed_sales,
        reported_commission_inr=payload.reported_commission_inr,
        confirmed_paid_commission_inr=payload.confirmed_paid_commission_inr,
        source_reference=payload.source_reference.strip(),
        notes=payload.notes.strip(),
        imported_by_user_id=current_user.id,
    )
    db.add(rep)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.pit_stop.commission_report.import",
        resource_type="affiliate_commission_report",
        resource_id=rep.id,
        request=request,
        metadata={
            "retailer_id": r.id,
            "confirmed_sales": rep.confirmed_sales,
            "confirmed_paid_commission_inr": rep.confirmed_paid_commission_inr,
        },
    )
    await db.commit()
    return {"id": rep.id, "retailer_id": r.id, "status": "imported"}


# ---------------------------------------------------------------------------
# Driver Simulator Sync Jobs & Manual Verification (Distinct from Provider Verified)
# ---------------------------------------------------------------------------
@router.get("/drivers/sync-jobs")
async def admin_list_driver_sync_jobs(
    limit: int = Query(default=40, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    rows = (
        await db.execute(
            select(DriverProviderSyncJob, DriverProfile.racing_name)
            .join(DriverProfile, DriverProviderSyncJob.driver_id == DriverProfile.id)
            .order_by(DriverProviderSyncJob.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": j.id,
            "driver_id": j.driver_id,
            "driver_racing_name": racing_name,
            "provider": j.provider,
            "triggered_by": j.triggered_by,
            "status": j.status,
            "games_detected": j.games_detected,
            "details": j.details_json,
            "error_message": j.error_message,
            "created_at": j.created_at.isoformat(),
        }
        for j, racing_name in rows
    ]


@router.patch("/drivers/{driver_id}/simulators/{simulator}/review")
async def admin_review_driver_simulator(
    driver_id: str,
    simulator: str,
    payload: AdminSimulatorReviewRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    """
    Manual admin verification sets verification_status='admin_verified' — NEVER 'provider_verified',
    so official API verification and manual staff review stay transparently distinct.
    """
    sim_key = simulator.lower().strip()
    sim_row = (
        await db.execute(
            select(DriverSimulatorProfile).where(
                DriverSimulatorProfile.driver_id == driver_id,
                DriverSimulatorProfile.simulator == sim_key,
            )
        )
    ).scalar_one_or_none()
    if sim_row is None:
        raise HTTPException(status_code=404, detail="Driver simulator entry not found.")

    sim_row.verification_status = payload.verification_status
    sim_row.verification_source = (
        "Admin Manual Review" if payload.verification_status == "admin_verified" else "Driver Self-Declared"
    )
    sim_row.manually_reviewed_by_user_id = current_user.id
    sim_row.manually_reviewed_at = datetime.now(timezone.utc)
    if payload.notes:
        stats = dict(sim_row.stats_json or {})
        stats["admin_review_notes"] = payload.notes.strip()
        sim_row.stats_json = stats

    _audit(
        db,
        actor=current_user,
        action="admin.driver.simulator_review",
        resource_type="driver_simulator_profile",
        resource_id=sim_row.id,
        request=request,
        metadata={
            "driver_id": driver_id,
            "simulator": sim_key,
            "verification_status": sim_row.verification_status,
        },
    )
    await db.commit()
    return {
        "driver_id": driver_id,
        "simulator": sim_key,
        "verification_status": sim_row.verification_status,
        "verification_source": sim_row.verification_source,
    }


# ---------------------------------------------------------------------------
# Audited Social Moderation (Privacy-Preserving: Reported Messages Only!)
# ---------------------------------------------------------------------------
@router.get("/social/reports")
async def admin_list_social_reports(
    status_filter: str | None = Query(default=None, alias="status"),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner", "admin")),
):
    query = select(UserReport)
    if status_filter:
        query = query.where(UserReport.status == status_filter)
    rows = (
        await db.execute(query.order_by(UserReport.created_at.desc()).limit(100))
    ).scalars().all()

    driver_ids = {r.reporter_driver_id for r in rows} | {r.reported_driver_id for r in rows}
    drv_map: dict[str, DriverProfile] = {}
    if driver_ids:
        drvs = (
            await db.execute(select(DriverProfile).where(DriverProfile.id.in_(driver_ids)))
        ).scalars().all()
        drv_map = {d.id: d for d in drvs}

    return [
        {
            "id": r.id,
            "category": r.category,
            "details": r.details,
            "status": r.status,
            "has_reported_message": r.message_id is not None,
            "message_id": r.message_id,
            "reporter": {
                "driver_id": r.reporter_driver_id,
                "racing_name": drv_map[r.reporter_driver_id].racing_name
                if r.reporter_driver_id in drv_map
                else "Unknown",
            },
            "reported": {
                "driver_id": r.reported_driver_id,
                "user_id": drv_map[r.reported_driver_id].user_id
                if r.reported_driver_id in drv_map
                else None,
                "racing_name": drv_map[r.reported_driver_id].racing_name
                if r.reported_driver_id in drv_map
                else "Unknown",
            },
            "resolution_notes": r.resolution_notes,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/social/reports/{report_id}/reported-message")
async def admin_inspect_reported_message(
    report_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    """
    Permission-controlled, strictly audited inspection of ONLY the single message
    explicitly cited by a UserReport. Never exposes full private conversation history.
    """
    rep = (
        await db.execute(select(UserReport).where(UserReport.id == report_id))
    ).scalar_one_or_none()
    if rep is None or not rep.message_id:
        raise HTTPException(status_code=404, detail="No reported message attached to this report.")

    msg = (
        await db.execute(select(DirectMessage).where(DirectMessage.id == rep.message_id))
    ).scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Reported message no longer exists.")

    _audit(
        db,
        actor=current_user,
        action="admin.social.inspect_reported_message",
        resource_type="direct_message",
        resource_id=msg.id,
        request=request,
        metadata={"report_id": rep.id},
    )
    await db.commit()
    return {
        "report_id": rep.id,
        "message_id": msg.id,
        "sender_driver_id": msg.sender_driver_id,
        "is_deleted": msg.is_deleted,
        "body": "[Deleted by sender]" if msg.is_deleted else msg.body,
        "created_at": msg.created_at.isoformat(),
        "audit_notice": "This single reported message inspection has been logged in AdminAuditLog.",
    }


@router.patch("/social/reports/{report_id}")
async def admin_decide_social_report(
    report_id: str,
    payload: AdminReportDecisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    rep = (
        await db.execute(select(UserReport).where(UserReport.id == report_id))
    ).scalar_one_or_none()
    if rep is None:
        raise HTTPException(status_code=404, detail="Report not found.")

    rep.status = payload.status
    rep.resolution_notes = payload.resolution_notes.strip()
    rep.reviewed_by_user_id = current_user.id
    rep.reviewed_at = datetime.now(timezone.utc)
    _audit(
        db,
        actor=current_user,
        action=f"admin.social.report.{payload.status}",
        resource_type="user_report",
        resource_id=rep.id,
        request=request,
        metadata={"reported_driver_id": rep.reported_driver_id},
    )
    await db.commit()
    return {"id": rep.id, "status": rep.status}


@router.post("/users/{user_id}/suspend")
async def admin_suspend_user(
    user_id: str,
    payload: UserSuspensionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.role == "owner":
        raise HTTPException(status_code=400, detail="Cannot suspend an owner account.")

    if target.role != "driver":
        raise HTTPException(status_code=403, detail="Manage staff from the owner staff panel.")
    target.is_active = False
    target.session_version += 1
    drv = (
        await db.execute(select(DriverProfile).where(DriverProfile.user_id == target.id))
    ).scalar_one_or_none()
    if drv is not None:
        drv.is_public = False
        db.add(
            DriverNotification(
                driver_id=drv.id,
                category="moderation",
                title="Account Suspended",
                message=f"Reason: {payload.reason}",
            )
        )
    _audit(
        db,
        actor=current_user,
        action="admin.user.suspend",
        resource_type="user",
        resource_id=target.id,
        request=request,
        metadata={"reason": payload.reason},
    )
    await db.commit()
    return {"user_id": target.id, "is_active": False}


@router.post("/users/{user_id}/reactivate")
async def admin_reactivate_user(
    user_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.role != "driver":
        raise HTTPException(status_code=403, detail="Manage staff from the owner staff panel.")
    target.is_active = True
    _audit(
        db,
        actor=current_user,
        action="admin.user.reactivate",
        resource_type="user",
        resource_id=target.id,
        request=request,
    )
    await db.commit()
    return {"user_id": target.id, "is_active": True}
