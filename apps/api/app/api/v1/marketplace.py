"""
ASRT Pit Stop — Public Canonical Product Comparison & Affiliate Click Redirect API.

Rules:
- Groups exact matching products from participating Indian retailers into ONE canonical product.
- Never fabricates prices, stock, retailers, or affiliate links.
- Sponsored placement labels NEVER secretly distort price-sorted rankings.
- Clicks are tracked strictly via central redirect (/go/{offer_id}) as clicks — never confirmed sales.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_policy import get_pit_shop_visibility, require_pit_shop_access
from app.core.database import get_db
from app.models.marketplace import (
    AffiliateClickEvent,
    CanonicalProduct,
    Retailer,
    RetailerOffer,
)
from app.services.marketplace import is_offer_stale, safe_http_url

router = APIRouter(prefix="/public/pit-stop", tags=["ASRT Pit Stop Marketplace"])

AFFILIATE_DISCLOSURE = (
    "ASRT.co Pit Shop compares sim-racing hardware across participating Indian retailers in INR. "
    "ASRT does not own, stock, dispatch, or sell listed products — purchases happen directly with each retailer. "
    "Some outbound links marked 'Affiliate Link' may earn ASRT a commission at no extra cost to you."
)

CATEGORY_GROUPS: dict[str, set[str]] = {
    "wheelbase": {"wheelbase"},
    "steering_wheel": {"steering_wheel"},
    "pedals": {"pedals"},
    "cockpit": {"cockpit", "wheel_stand"},
    "seat": {"seat"},
    "shifters_handbrakes": {"shifter", "handbrake", "shifters_handbrakes"},
    "shifter": {"shifter"},
    "handbrake": {"handbrake"},
    "monitor": {"monitor"},
    "accessory": {"accessory"},
    "other": {"other", "3d_printed", "bundle"},
    "bundle": {"bundle"},
}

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
    return {
        "id": offer.id,
        "retailer_id": offer.retailer_id,
        "retailer_slug": offer.retailer.slug if offer.retailer else "",
        "retailer_name": offer.retailer.name if offer.retailer else "",
        "retailer_country": offer.retailer.country_code if offer.retailer else "IN",
        "retailer_title": offer.retailer_title,
        "price_inr": offer.price_inr,
        "mrp_inr": offer.mrp_inr,
        "currency": offer.currency,
        "availability_status": offer.availability_status,
        "shipping_info": offer.shipping_info,
        "is_affiliate_approved": offer.is_affiliate_approved,
        "link_disclosure": (
            "Affiliate Link (Approved Partner)"
            if offer.is_affiliate_approved
            else "Standard Retailer Link (Non-Affiliate)"
        ),
        "redirect_url": f"/api/v1/public/pit-stop/go/{offer.id}",
        "image_url": offer.image_url,
        "last_synced_at": offer.last_synced_at.isoformat(),
        "is_stale": is_offer_stale(offer.last_synced_at),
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

    query = (
        select(CanonicalProduct)
        .options(selectinload(CanonicalProduct.offers).selectinload(RetailerOffer.retailer))
        .where(CanonicalProduct.is_published.is_(True))
    )
    if not include_test:
        query = query.where(CanonicalProduct.is_test_data.is_(False))
    if category:
        cat_norm = category.lower().strip()
        allowed_cats = CATEGORY_GROUPS.get(cat_norm, {cat_norm})
        query = query.where(CanonicalProduct.category.in_(allowed_cats))

    rows = (await db.execute(query)).scalars().unique().all()

    cards: list[dict[str, Any]] = []
    available_brands: dict[str, str] = {}
    price_filter_available = False
    filter_by_price = min_price_inr is not None or max_price_inr is not None
    q_norm = (q or "").strip().lower()
    retailer_norm = (retailer or "").strip().lower()
    brand_norm = (brand or "").strip().casefold()

    for cp in rows:
        offers = _active_published_offers(cp)
        if not include_test:
            offers = [o for o in offers if not o.is_test_data and not o.retailer.is_test_data]
        if not offers:
            continue

        product_brand = cp.brand.strip()
        if product_brand:
            available_brands.setdefault(product_brand.casefold(), product_brand)
        if not price_filter_available:
            price_filter_available = any(o.price_inr > 0 and o.currency.upper() == "INR" for o in offers)

        if brand_norm and product_brand.casefold() != brand_norm:
            continue
        if q_norm:
            haystack = f"{cp.brand} {cp.name} {cp.model} {cp.variant} {cp.category}".lower()
            if q_norm not in haystack:
                continue

        if filter_by_price:
            offers = [
                o for o in offers
                if o.currency.upper() == "INR"
                and o.price_inr > 0
                and (min_price_inr is None or o.price_inr >= min_price_inr)
                and (max_price_inr is None or o.price_inr <= max_price_inr)
                and (not retailer_norm or o.retailer.slug.lower() == retailer_norm)
            ]
            if not offers:
                continue
        elif retailer_norm and not any(o.retailer.slug.lower() == retailer_norm for o in offers):
            continue

        offers_sorted = sorted(offers, key=lambda o: o.price_inr)
        min_price = offers_sorted[0].price_inr
        max_price = offers_sorted[-1].price_inr
        best_avail = min(
            AVAILABILITY_PRIORITY.get(o.availability_status, 5) for o in offers_sorted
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
                "image_url": cp.image_url or offers_sorted[0].image_url or "",
                "min_price_inr": min_price,
                "max_price_inr": max_price,
                "offer_count": len(offers_sorted),
                "retailers": [o.retailer.name for o in offers_sorted],
                "best_availability": next(
                    (k for k, v in AVAILABILITY_PRIORITY.items() if v == best_avail),
                    "check_retailer",
                ),
                "has_stale_offer": any(is_offer_stale(o.last_synced_at) for o in offers_sorted),
                "sponsored_label": cp.sponsored_label,
                "is_test_data": cp.is_test_data,
                "offers": [_serialize_offer(o) for o in offers_sorted],
                "_avail_rank": best_avail,
            }
        )

    # Strictly preserve honest sorting: sponsored_label NEVER distorts price_asc / price_desc
    if sort == "price_asc":
        cards.sort(key=lambda c: (c["min_price_inr"], c["name"]))
    elif sort == "price_desc":
        cards.sort(key=lambda c: (-c["min_price_inr"], c["name"]))
    elif sort == "availability":
        cards.sort(key=lambda c: (c["_avail_rank"], c["min_price_inr"], c["name"]))

    total = len(cards)
    page_items = cards[offset : offset + limit]
    for item in page_items:
        item.pop("_avail_rank", None)

    return {
        "disclosure": AFFILIATE_DISCLOSURE,
        "admin_preview_hidden": admin_preview,
        "total": total,
        "available_brands": sorted(available_brands.values(), key=str.casefold),
        "price_filter_available": price_filter_available,
        "products": page_items,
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
    if cp is None or (cp.is_test_data and not include_test):
        raise HTTPException(status_code=404, detail="Product not found.")

    offers = _active_published_offers(cp)
    if not include_test:
        offers = [o for o in offers if not o.is_test_data and not o.retailer.is_test_data]
    offers.sort(key=lambda o: o.price_inr)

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
            "specs": cp.specs_json,
            "compatible_accessories": cp.compatible_accessories_json,
            "image_url": cp.image_url or (offers[0].image_url if offers else ""),
            "view_count": cp.view_count,
            "sponsored_label": cp.sponsored_label,
            "is_test_data": cp.is_test_data,
            "min_price_inr": offers[0].price_inr if offers else None,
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
    query = select(Retailer).where(Retailer.is_active.is_(True))
    if not include_test:
        query = query.where(Retailer.is_test_data.is_(False))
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

    referrer = (request.headers.get("referer") or "")[:255]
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
