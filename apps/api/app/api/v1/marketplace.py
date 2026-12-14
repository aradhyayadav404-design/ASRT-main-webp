"""
ASRT Pit Stop — Public Canonical Product Comparison & Affiliate Click Redirect API.

Rules:
- Groups exact matching products from participating Indian retailers into ONE canonical product.
- Never fabricates prices, stock, retailers, or affiliate links.
- Sponsored placement labels NEVER secretly distort price-sorted rankings.
- Clicks are tracked strictly via central redirect (/go/{offer_id}) as clicks — never confirmed sales.
"""

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.core.access_policy import get_pit_shop_visibility, require_pit_shop_access
from app.core.database import get_db
from app.models.marketplace import (
    AffiliateClickEvent,
    CanonicalProduct,
    Retailer,
    RetailerOffer,
)
from app.services.marketplace import (
    STALE_OFFER_DAYS, catalogue_categories, category_key, category_members, hidden_categories,
    safe_http_url, unavailable_price,
)

router = APIRouter(prefix="/public/pit-stop", tags=["ASRT Pit Stop Marketplace"])

AFFILIATE_DISCLOSURE = (
    "ASRT.co Pit Shop compares sim-racing hardware across participating Indian retailers in INR. "
    "ASRT does not own, stock, dispatch, or sell listed products — purchases happen directly with each retailer. "
    "Some outbound links marked 'Affiliate Link' may earn ASRT a commission at no extra cost to you."
)

AVAILABILITY_PRIORITY = {
    "in_stock": 0,
    "low_stock": 1,
    "preorder": 2,
    "check_retailer": 3,
    "out_of_stock": 4,
}


def _active_published_offers(product: CanonicalProduct) -> list[RetailerOffer]:
    return [
        o
        for o in product.offers
        if o.offer_status == "published" and o.retailer is not None and o.retailer.is_active
    ]


def _serialize_offer(offer: RetailerOffer) -> dict[str, Any]:
    stale = unavailable_price(offer)
    affiliate = bool(offer.is_affiliate_approved and offer.retailer.affiliate_status == "approved"
                     and safe_http_url(offer.affiliate_url))
    return {
        "id": offer.id,
        "retailer_id": offer.retailer_id,
        "retailer_slug": offer.retailer.slug if offer.retailer else "",
        "retailer_name": offer.retailer.name if offer.retailer else "",
        "retailer_country": offer.retailer.country_code if offer.retailer else "IN",
        "retailer_title": offer.retailer_title,
        "price_inr": None if stale else offer.price_inr,
        "mrp_inr": None if stale else offer.mrp_inr,
        "currency": offer.currency,
        "availability_status": "check_retailer" if stale else offer.availability_status,
        "shipping_info": "" if stale else offer.shipping_info,
        "retailer_domain": urlparse(safe_http_url(offer.retailer_product_url)).hostname or "",
        "is_affiliate_approved": affiliate,
        "link_disclosure": (
            "Affiliate Link (Approved Partner)"
            if affiliate
            else "Standard Retailer Link (Non-Affiliate)"
        ),
        "redirect_url": f"/api/v1/public/pit-stop/go/{offer.id}",
        "image_url": offer.image_url,
        "last_synced_at": offer.last_synced_at.isoformat(),
        "is_stale": stale,
        "source_type": offer.source_type,
    }


@router.get("/status")
async def get_pit_shop_public_status(
    vis: tuple[bool, bool] = Depends(get_pit_shop_visibility),
):
    """Safe visibility check — exposes ZERO products, offers, or retailers when Hidden."""
    enabled, is_admin = vis
    return {
        "pit_shop_public_enabled": enabled,
        "can_admin_preview": is_admin,
        "status": "published" if enabled else "hidden",
    }


def _include_test_data(
    include_test: bool = Query(default=False),
    visibility: tuple[bool, bool] = Depends(get_pit_shop_visibility),
) -> bool:
    return include_test and visibility[1]


@router.get("/products")
async def list_canonical_products(
    q: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=48),
    retailer: str | None = Query(default=None, max_length=120),
    brand: str | None = Query(default=None, max_length=100),
    min_price_inr: int | None = Query(default=None, ge=1, le=2_147_483_647),
    max_price_inr: int | None = Query(default=None, ge=1, le=2_147_483_647),
    sort: str = Query(default="price_asc", pattern=r"^(price_asc|price_desc|availability)$"),
    include_test: bool = Depends(_include_test_data),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin_preview: bool = Depends(require_pit_shop_access),
    db: AsyncSession = Depends(get_db),
):
    if min_price_inr is not None and max_price_inr is not None and min_price_inr > max_price_inr:
        raise HTTPException(
            status_code=422,
            detail="Minimum price must be less than or equal to maximum price.",
        )

    categories = await catalogue_categories(db)
    # Apply visibility to both the ranked products and each offer returned in a card.
    query = (
        select(CanonicalProduct)
        .join(CanonicalProduct.offers)
        .join(RetailerOffer.retailer)
        .where(CanonicalProduct.is_published.is_(True),
               CanonicalProduct.category.notin_(hidden_categories(categories)),
               RetailerOffer.offer_status == "published", Retailer.is_active.is_(True))
    )
    if not include_test:
        query = query.where(CanonicalProduct.is_test_data.is_(False),
                            RetailerOffer.is_test_data.is_(False), Retailer.is_test_data.is_(False))
    if category:
        query = query.where(CanonicalProduct.category.in_(category_members(category.lower().strip())))
    if retailer and retailer.strip():
        query = query.where(func.lower(Retailer.slug) == retailer.lower().strip())

    current = and_(
        RetailerOffer.feed_unavailable.is_(False), RetailerOffer.currency == "INR", RetailerOffer.price_inr > 0,
        RetailerOffer.last_synced_at >= datetime.now(timezone.utc) - timedelta(days=STALE_OFFER_DAYS),
    )
    # Keep the filter options independent of search, brand and price selection.
    facets = query.with_only_columns(
        CanonicalProduct.brand, CanonicalProduct.category, func.max(case((current, 1), else_=0)),
    ).group_by(CanonicalProduct.brand, CanonicalProduct.category)
    available_brands: dict[str, str] = {}
    price_filter_available = False
    for name, kind, has_price in await db.execute(facets):
        if name.strip():
            available_brands.setdefault(name.strip().casefold(), name.strip())
        price_filter_available |= bool(has_price)
        key = category_key(kind)
        if key not in categories:
            categories[key] = {"key": key, "label": key.replace("_", " ").title(), "note": "", "is_enabled": True}

    if brand and brand.strip():
        query = query.where(func.lower(func.trim(CanonicalProduct.brand)) == brand.lower().strip())
    term = (q or "").lower().strip()
    if term:
        searchable = (CanonicalProduct.brand + " " + CanonicalProduct.name + " " + CanonicalProduct.model
                      + " " + CanonicalProduct.variant + " " + CanonicalProduct.category + " " + CanonicalProduct.description)
        matches = {alias for key, row in categories.items() if term in row["label"].lower()
                   for alias in category_members(key)}
        query = query.where(or_(func.lower(searchable).contains(term, autoescape=True),
                                CanonicalProduct.category.in_(matches)))
    if min_price_inr is not None:
        query = query.where(current, RetailerOffer.price_inr >= min_price_inr)
    if max_price_inr is not None:
        query = query.where(current, RetailerOffer.price_inr <= max_price_inr)

    # Rank on the cheapest eligible offer. Ignore sponsorship, put unknown prices
    # last in both directions, and page the product IDs before loading any offers.
    cheapest = func.min(case((current, RetailerOffer.price_inr)))
    ordering = []
    if sort == "availability":
        rank = case(AVAILABILITY_PRIORITY, value=RetailerOffer.availability_status, else_=5)
        ordering.append(func.min(case((current, rank), else_=5)))
    ordering.extend([(cheapest.desc() if sort == "price_desc" else cheapest.asc()).nulls_last(),
                     CanonicalProduct.name, CanonicalProduct.id])
    page = (query.with_only_columns(CanonicalProduct.id, func.count().over().label("total"),
                                    func.row_number().over(order_by=ordering).label("position"))
            .group_by(CanonicalProduct.id, CanonicalProduct.name)
            .order_by(*ordering).offset(offset).limit(limit).subquery())
    page_query = (query.add_columns(page.c.total)
                  .join(page, CanonicalProduct.id == page.c.id)
                  .options(contains_eager(CanonicalProduct.offers).contains_eager(RetailerOffer.retailer))
                  .order_by(page.c.position, RetailerOffer.id))
    rows = (await db.execute(page_query)).unique().all()
    total = rows[0].total if rows else 0
    if not rows and offset:
        total = await db.scalar(query.with_only_columns(func.count(func.distinct(CanonicalProduct.id))))

    cards: list[dict[str, Any]] = []
    for cp, _ in rows:
        key = category_key(cp.category)
        offers_sorted = sorted(cp.offers, key=lambda o: (unavailable_price(o), o.price_inr))
        fresh = [o for o in offers_sorted if not unavailable_price(o)]
        min_price = fresh[0].price_inr if fresh else None
        max_price = fresh[-1].price_inr if fresh else None
        best_avail = min(
            (AVAILABILITY_PRIORITY.get(o.availability_status, 5) for o in fresh), default=5,
        )
        cards.append(
            {
                "id": cp.id,
                "slug": cp.slug,
                "brand": cp.brand,
                "name": cp.name,
                "model": cp.model,
                "variant": cp.variant,
                "category": cp.category,
                "category_label": categories[key]["label"],
                "description": cp.description,
                "image_url": cp.image_url or offers_sorted[0].image_url or "",
                "min_price_inr": min_price,
                "max_price_inr": max_price,
                "offer_count": len(offers_sorted),
                "retailers": [o.retailer.name for o in offers_sorted],
                "best_availability": next(
                    (k for k, v in AVAILABILITY_PRIORITY.items() if v == best_avail),
                    "check_retailer",
                ),
                "has_stale_offer": len(fresh) != len(offers_sorted),
                "sponsored_label": cp.sponsored_label,
                "is_test_data": cp.is_test_data,
                "offers": [_serialize_offer(o) for o in offers_sorted],
            }
        )

    return {
        "disclosure": AFFILIATE_DISCLOSURE,
        "admin_preview_hidden": admin_preview,
        "total": total,
        "categories": [row for row in categories.values() if row["is_enabled"]],
        "available_brands": sorted(available_brands.values(), key=str.casefold),
        "price_filter_available": price_filter_available,
        "products": cards,
    }


@router.get("/products/{slug}")
async def get_canonical_product_detail(
    slug: str,
    include_test: bool = Depends(_include_test_data),
    admin_preview: bool = Depends(require_pit_shop_access),
    db: AsyncSession = Depends(get_db),
):
    cp = (
        await db.execute(
            select(CanonicalProduct)
            .options(selectinload(CanonicalProduct.offers).selectinload(RetailerOffer.retailer))
            .where(CanonicalProduct.slug == slug, CanonicalProduct.is_published.is_(True))
        )
    ).scalar_one_or_none()
    categories = await catalogue_categories(db)
    if cp is None or (cp.is_test_data and not include_test) or cp.category in hidden_categories(categories):
        raise HTTPException(status_code=404, detail="Product not found.")

    offers = _active_published_offers(cp)
    if not include_test:
        offers = [o for o in offers if not o.is_test_data and not o.retailer.is_test_data]
    if not offers:
        raise HTTPException(status_code=404, detail="Product unavailable.")
    offers.sort(key=lambda o: (unavailable_price(o), o.price_inr))

    # Increment real product & active offer view counts
    cp.view_count += 1
    for o in offers:
        o.view_count += 1
    await db.commit()

    return {
        "disclosure": AFFILIATE_DISCLOSURE,
        "admin_preview_hidden": admin_preview,
        "product": {
            "id": cp.id,
            "slug": cp.slug,
            "brand": cp.brand,
            "name": cp.name,
            "model": cp.model,
            "variant": cp.variant,
            "category": cp.category,
            "category_label": categories.get(category_key(cp.category), {}).get("label", cp.category.replace("_", " ")),
            "description": cp.description,
            "specs": cp.specs_json,
            "compatible_accessories": cp.compatible_accessories_json,
            "image_url": cp.image_url or (offers[0].image_url if offers else ""),
            "view_count": cp.view_count,
            "sponsored_label": cp.sponsored_label,
            "is_test_data": cp.is_test_data,
            "min_price_inr": None if unavailable_price(offers[0]) else offers[0].price_inr,
            "offer_count": len(offers),
            "offers": [_serialize_offer(o) for o in offers],
        },
    }


@router.get("/retailers")
async def list_public_retailers(
    include_test: bool = Depends(_include_test_data),
    _admin_preview: bool = Depends(require_pit_shop_access),
    db: AsyncSession = Depends(get_db),
):
    categories = await catalogue_categories(db)
    query = (select(Retailer).join(RetailerOffer).join(CanonicalProduct)
             .where(Retailer.is_active.is_(True), RetailerOffer.offer_status == "published",
                    CanonicalProduct.is_published.is_(True),
                    CanonicalProduct.category.notin_(hidden_categories(categories))).distinct())
    if not include_test:
        query = query.where(Retailer.is_test_data.is_(False), RetailerOffer.is_test_data.is_(False),
                            CanonicalProduct.is_test_data.is_(False))
    rows = (await db.execute(query.order_by(Retailer.name.asc()))).scalars().all()
    return [
        {
            "id": r.id,
            "slug": r.slug,
            "name": r.name,
            "country_code": r.country_code,
            "website_url": safe_http_url(r.website_url),
            "affiliate_status": r.affiliate_status,
            "disclosure_text": r.disclosure_text,
        }
        for r in rows
    ]


@router.get("/go/{offer_id}")
async def redirect_to_retailer_offer(
    offer_id: str,
    request: Request,
    _admin_preview: bool = Depends(require_pit_shop_access),
    visibility: tuple[bool, bool] = Depends(get_pit_shop_visibility),
    db: AsyncSession = Depends(get_db),
):
    """
    Central affiliate / retailer click-tracking redirect endpoint.
    Logs an AffiliateClickEvent (click only, NEVER revenue) and issues HTTP 302 to the retailer.
    """
    offer = (
        await db.execute(
            select(RetailerOffer)
            .options(selectinload(RetailerOffer.retailer), selectinload(RetailerOffer.canonical_product))
            .where(RetailerOffer.id == offer_id)
        )
    ).scalar_one_or_none()
    if (
        offer is None
        or offer.offer_status != "published"
        or offer.canonical_product is None
        or not offer.canonical_product.is_published
        or offer.canonical_product.category in hidden_categories(await catalogue_categories(db))
        or offer.retailer is None
        or not offer.retailer.is_active
        or (
            not visibility[1]
            and (
                offer.is_test_data
                or offer.retailer.is_test_data
                or (offer.canonical_product is not None and offer.canonical_product.is_test_data)
            )
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retailer offer is currently unavailable or paused.",
        )

    use_affiliate = bool(
        offer.is_affiliate_approved
        and offer.retailer.affiliate_status == "approved"
        and safe_http_url(offer.affiliate_url)
    )
    destination = safe_http_url(offer.affiliate_url) if use_affiliate else safe_http_url(offer.retailer_product_url)
    if not destination:
        raise HTTPException(status_code=400, detail="Retailer destination URL is invalid.")

    # Do not retain query strings, sign-in tokens or arbitrary external referrers.
    referrer = f"/pit-shop/{offer.canonical_product.slug}"
    db.add(
        AffiliateClickEvent(
            offer_id=offer.id,
            canonical_product_id=offer.canonical_product_id,
            retailer_id=offer.retailer_id,
            destination_url=destination,
            is_affiliate=use_affiliate,
            referrer_path=referrer,
        )
    )
    await db.commit()
    return RedirectResponse(url=destination, status_code=status.HTTP_302_FOUND)
