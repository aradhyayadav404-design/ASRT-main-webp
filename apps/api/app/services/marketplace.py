"""
ASRT Pit Stop — Conservative Canonical Product Matching, Feed Adapters & Affiliate URL Resolution.

Rules:
1. Never fabricate retailers, prices, stock, affiliate URLs, or commissions.
2. Conservative matching ONLY:
   - Never merge bundles with standalone products.
   - Never merge different wheelbase models (e.g., R5 vs R9 vs R12), pedal versions (SRP vs SRP-Lite),
     or different product generations (V1 vs V2 vs V3).
   - Uncertain/partial matches MUST go to ProductMatchingReview (admin queue) rather than auto-merging.
3. Clicks are tracked strictly as clicks — never presented as confirmed sales or earned commission.
"""

import asyncio
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import io
from ipaddress import ip_address
import json
import re
import socket
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import uuid4
import xml.etree.ElementTree as ET

import httpx
from sqlalchemy import select, update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret
from app.models.marketplace import (
    CanonicalProduct,
    ProductCategory,
    ProductMatchingReview,
    Retailer,
    RetailerImportJob,
    RetailerIntegration,
    RetailerOffer,
)

STALE_OFFER_DAYS = 14

CATEGORY_DEFAULTS = {
    "wheelbase": ("Wheelbases", "Direct-drive and belt-driven wheelbases."),
    "steering_wheel": ("Steering wheels", "GT and formula rims, quick releases and controls."),
    "pedals": ("Pedals", "Pedal sets, load cells and heel plates."),
    "cockpit": ("Cockpits and rigs", "Cockpits, wheel stands and mounts."),
    "seat": ("Seats", "Bucket seats, reclining seats and brackets."),
    "shifters_handbrakes": ("Shifters and handbrakes", "H-pattern, sequential and hydraulic controls."),
    "monitor": ("Monitors and displays", "Single, ultrawide and triple-screen setups."),
    "accessory": ("Accessories", "Button boxes, telemetry displays and gloves."),
    "other": ("Other sim gear", "Bundles, custom parts and other equipment."),
}
CATEGORY_ALIASES = {
    "wheel_stand": "cockpit",
    "shifter": "shifters_handbrakes",
    "handbrake": "shifters_handbrakes",
    "3d_printed": "other",
    "bundle": "other",
}


def category_key(value: str) -> str:
    return CATEGORY_ALIASES.get(value, value)


def category_members(key: str) -> set[str]:
    return {key, *(alias for alias, group in CATEGORY_ALIASES.items() if group == key)}


async def catalogue_categories(db: AsyncSession) -> dict[str, dict[str, Any]]:
    categories = {
        key: {"key": key, "label": label, "note": note, "is_enabled": True}
        for key, (label, note) in CATEGORY_DEFAULTS.items()
    }
    for row in (await db.scalars(select(ProductCategory).order_by(ProductCategory.created_at))).all():
        categories[row.key] = {
            "key": row.key, "label": row.label, "note": row.note, "is_enabled": row.is_enabled,
        }
    return categories


def hidden_categories(categories: dict[str, dict[str, Any]]) -> set[str]:
    return {key for group, row in categories.items() if not row["is_enabled"] for key in category_members(group)}

# Indian sim-racing prospect list (STRICTLY prospects, NOT confirmed affiliate partners!)
INDIAN_RETAILER_PROSPECTS = [
    {"slug": "racesims", "name": "RaceSims", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "virtual-racing-hub", "name": "Virtual Racing Hub", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "simforge", "name": "Simforge", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "raceworld", "name": "RaceWorld", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "techcure-india", "name": "TechCure India", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "logtech-infoway", "name": "Logtech Infoway", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "mig-gaming", "name": "MIG Gaming", "country_code": "IN", "affiliate_status": "prospect"},
    {"slug": "india-sim-racing", "name": "India Sim Racing", "country_code": "IN", "affiliate_status": "prospect"},
]

BUNDLE_KEYWORDS = ("bundle", "combo", "kit", "pack", "ready2race", "ready to race")
GENERATION_PATTERN = re.compile(r"\b(v\d+|gen\s*\d+|mk\s*\d+|pro|lite|plus|se|ultra|max)\b", re.I)


def normalize_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def make_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:160] or "product"


def is_bundle_text(title: str, variant: str = "") -> bool:
    combined = f"{title} {variant}".lower()
    return any(k in combined for k in BUNDLE_KEYWORDS)


def extract_variant_markers(text: str) -> set[str]:
    return {m.group(1).lower().replace(" ", "") for m in GENERATION_PATTERN.finditer(text or "")}


def build_canonical_key(brand: str, model: str, variant: str, bundle_flag: bool) -> str:
    b = normalize_token(brand)
    m = normalize_token(model)
    v = normalize_token(variant or "standard")
    kind = "bundle" if bundle_flag else "single"
    key = f"{b}::{m}::{v}::{kind}"
    return key if len(key) <= 240 else hashlib.sha256(key.encode()).hexdigest()


def safe_http_url(url: str | None) -> str:
    if not url:
        return ""
    u = url.strip()
    if len(u) > 512 or any(ord(ch) <= 32 or ch == "\\" for ch in u):
        return ""
    try:
        parsed = urlparse(u)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
            return ""
        if parsed.port == 0:
            return ""
    except ValueError:
        return ""
    return u


def build_offer_affiliate_url(
    retailer_product_url: str,
    explicit_affiliate_url: str,
    retailer: Retailer,
    integration: RetailerIntegration | None,
) -> tuple[str, bool]:
    """
    Resolves the approved affiliate URL without EVER fabricating an unapproved tracking link.
    Returns (resolved_affiliate_url, is_affiliate_approved).
    """
    base_url = safe_http_url(retailer_product_url)
    direct_aff = safe_http_url(explicit_affiliate_url)

    if retailer.affiliate_status != "approved":
        return "", False

    if direct_aff:
        return direct_aff, True

    if integration and integration.affiliate_url_template and base_url:
        template = integration.affiliate_url_template.strip()
        resolved = template.replace("{url}", base_url)
        if safe_http_url(resolved):
            return resolved, True

    if integration and integration.affiliate_params_json and base_url:
        parsed = urlparse(base_url)
        q = dict(parse_qsl(parsed.query, keep_blank_values=True))
        for k, v in integration.affiliate_params_json.items():
            if k and v:
                q[str(k)] = str(v)
        updated = urlunparse(parsed._replace(query=urlencode(q)))
        if safe_http_url(updated):
            return updated, True

    return "", False


def is_offer_stale(last_synced_at: datetime) -> bool:
    now = datetime.now(timezone.utc)
    ts = last_synced_at
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (now - ts) > timedelta(days=STALE_OFFER_DAYS)


def unavailable_price(offer: RetailerOffer) -> bool:
    return bool(
        offer.feed_unavailable or is_offer_stale(offer.last_synced_at)
        or offer.price_inr <= 0 or offer.currency != "INR"
    )


@dataclass
class NormalizedFeedItem:
    external_product_id: str
    retailer_title: str
    brand: str
    model: str
    variant: str
    category: str
    price_inr: int
    mrp_inr: int | None
    availability_status: str
    shipping_info: str
    retailer_product_url: str
    affiliate_url: str
    sku: str
    gtin: str
    image_url: str
    description: str


def _map_row(row: dict[str, Any], mapping: dict[str, str]) -> NormalizedFeedItem:
    def pick(field: str, *fallbacks: str, default: Any = "") -> Any:
        mapped_key = mapping.get(field)
        if mapped_key and mapped_key in row and row[mapped_key] not in (None, ""):
            return row[mapped_key]
        for key in (field, *fallbacks):
            if key in row and row[key] not in (None, ""):
                return row[key]
        return default

    title = str(pick("retailer_title", "title", "name")).strip()
    brand = str(pick("brand", default="")).strip()
    model = str(pick("model", "model_code", default=title)).strip()
    variant = str(pick("variant", default="Standard")).strip() or "Standard"
    category = str(pick("category", default="accessory")).strip().lower() or "accessory"
    price_raw = pick("price_inr", "price", default=0)
    price_inr = int(round(float(str(price_raw).replace(",", "").strip())))
    mrp_raw = pick("mrp_inr", "mrp", default=None)
    mrp_inr = (
        int(round(float(str(mrp_raw).replace(",", "").strip())))
        if mrp_raw not in (None, "")
        else None
    )
    availability = str(pick("availability_status", "availability", "stock", default="check_retailer")).strip().lower()
    if availability in ("instock", "in stock", "available", "true", "yes"):
        availability = "in_stock"
    elif availability in ("outofstock", "out of stock", "unavailable", "false", "no"):
        availability = "out_of_stock"
    elif availability in ("low stock", "limited"):
        availability = "low_stock"
    elif availability not in ("in_stock", "low_stock", "preorder", "out_of_stock", "check_retailer"):
        availability = "check_retailer"

    ext_id = str(pick("external_product_id", "id", "sku", default=make_slug(title))).strip()
    product_url = safe_http_url(str(pick("retailer_product_url", "url", "product_url", default="")))
    aff_url = safe_http_url(str(pick("affiliate_url", default="")))
    image_url = safe_http_url(str(pick("image_url", "image", default="")))

    if str(pick("currency", default="INR")).upper() != "INR":
        raise ValueError("Only INR prices can be compared in Pit Shop.")
    if mrp_inr is not None and not 0 < mrp_inr <= 2_147_483_647:
        raise ValueError("MRP must be a positive INR value.")
    if not title or not ext_id or not 0 < price_inr <= 2_147_483_647 or not product_url:
        raise ValueError(
            f"Feed row '{ext_id or title}' missing required title, positive INR price, or valid URL."
        )

    return NormalizedFeedItem(
        external_product_id=ext_id[:160],
        retailer_title=title[:260],
        brand=brand[:100],
        model=model[:120],
        variant=variant[:140],
        category=category[:48],
        price_inr=price_inr,
        mrp_inr=mrp_inr,
        availability_status=availability,
        shipping_info=str(pick("shipping_info", "shipping", default="")).strip()[:240],
        retailer_product_url=product_url[:512],
        affiliate_url=aff_url[:512],
        sku=str(pick("sku", default="")).strip()[:120],
        gtin=str(pick("gtin", "ean", "upc", default="")).strip()[:64],
        image_url=image_url[:512],
        description=str(pick("description")).strip()[:4000],
    )


def parse_feed_payload(
    *,
    adapter_type: str,
    raw_content: str,
    field_mapping: dict[str, str] | None = None,
) -> list[NormalizedFeedItem]:
    mapping = field_mapping or {}
    rows: list[dict[str, Any]] = []

    if adapter_type in ("json_feed", "authorized_api", "manual"):
        parsed = json.loads(raw_content)
        if isinstance(parsed, dict):
            parsed = parsed.get("items") or parsed.get("products") or []
        if not isinstance(parsed, list):
            raise ValueError("JSON feed must be a list of product objects or contain an 'items' list.")
        if not all(isinstance(r, dict) for r in parsed):
            raise ValueError("Every product must be a JSON object.")
        rows = parsed
    elif adapter_type == "csv_feed":
        reader = csv.DictReader(io.StringIO(raw_content.strip()))
        rows = [dict(r) for r in reader]
    elif adapter_type == "xml_feed":
        if "<!DOCTYPE" in raw_content.upper():
            raise ValueError("XML document type declarations are not supported.")
        root = ET.fromstring(raw_content.strip())
        for elem in root.findall(".//product") or root.findall(".//item") or list(root):
            row_dict = {child.tag: (child.text or "").strip() for child in elem}
            if row_dict:
                rows.append(row_dict)
    else:
        raise ValueError(f"Unsupported feed adapter_type '{adapter_type}'.")

    if not 1 <= len(rows) <= 1000:
        raise ValueError("Provide between 1 and 1,000 approved product rows per import.")
    items = [_map_row(r, mapping) for r in rows]
    if len({i.external_product_id for i in items}) != len(items):
        raise ValueError("Use a unique external product ID for each offer.")
    return items


async def evaluate_conservative_match(
    db: AsyncSession,
    item: NormalizedFeedItem,
    *,
    is_test_data: bool = False,
) -> tuple[str, CanonicalProduct | None, float, str]:
    """
    Conservative product matching engine:
    Returns (decision, canonical_product_or_none, confidence, reason)
    decision in:
      - "exact_match": safe to attach offer directly to canonical_product
      - "ambiguous_review": MUST be queued for admin review (e.g. similar brand/model, different variant/bundle)
      - "create_new": clearly distinct product, safe to create new canonical product (draft until approved/published)
    """
    item_bundle = is_bundle_text(item.retailer_title, item.variant)
    item_markers = extract_variant_markers(f"{item.retailer_title} {item.variant}")

    # 1. Exact GTIN / canonical_identifier match (highest confidence)
    if item.gtin:
        by_gtin = (
            await db.execute(
                select(CanonicalProduct).where(
                    CanonicalProduct.canonical_identifier == (f"test::{item.gtin}" if is_test_data else item.gtin),
                    CanonicalProduct.is_test_data.is_(is_test_data),
                )
            )
        ).scalar_one_or_none()
        if by_gtin is not None:
            return "exact_match", by_gtin, 1.0, f"Exact GTIN match ({item.gtin})."

    # 2. Exact normalized (brand, model, variant, bundle) canonical_key match
    ckey = build_canonical_key(item.brand, item.model, item.variant, item_bundle)
    if is_test_data:
        ckey = f"test::{ckey}"
    by_key = (
        await db.execute(
            select(CanonicalProduct).where(
                CanonicalProduct.canonical_key == ckey,
                CanonicalProduct.is_test_data.is_(is_test_data),
            )
        )
    ).scalar_one_or_none()
    if by_key is not None:
        identifier = f"test::{item.gtin}" if is_test_data else item.gtin
        if item.gtin and by_key.canonical_identifier and by_key.canonical_identifier != identifier:
            return "ambiguous_review", by_key, 0.5, "Matching names have conflicting GTINs."
        if extract_variant_markers(f"{by_key.name} {by_key.variant}") != item_markers:
            return "ambiguous_review", by_key, 0.5, "Product edition needs review before comparing offers."
        return "exact_match", by_key, 0.96, "Exact normalized brand + model + variant + bundle match."

    # 3. Check for conservative conflict / ambiguity among same-brand products
    same_brand = (
        await db.execute(
            select(CanonicalProduct).where(
                CanonicalProduct.is_test_data.is_(is_test_data),
            )
        )
    ).scalars().all()

    norm_brand = normalize_token(item.brand)
    norm_model = normalize_token(item.model)
    norm_title = normalize_token(item.retailer_title)

    for cand in same_brand:
        if normalize_token(cand.brand) != norm_brand or not norm_brand:
            continue
        cand_model = normalize_token(cand.model)
        cand_bundle = is_bundle_text(cand.name, cand.variant)
        cand_markers = extract_variant_markers(f"{cand.name} {cand.variant}")

        # NEVER merge bundles with standalone items — treat as clearly separate products!
        if item_bundle != cand_bundle:
            continue

        # NEVER auto-merge different explicit generation/edition markers (e.g. Lite vs Pro, V1 vs V2)
        if item_markers != cand_markers and (item_markers or cand_markers):
            continue

        # Exact same model tokens but different/uncertain variant phrasing -> route to Admin Review Queue!
        if cand_model == norm_model and normalize_token(cand.variant) != normalize_token(item.variant):
            return (
                "ambiguous_review",
                cand,
                0.72,
                (
                    f"Same brand & model ({cand.brand} {cand.model}) but variant differs "
                    f"('{item.variant}' vs '{cand.variant}'). Routed to admin review."
                ),
            )

        # Partial title token overlap without exact model match -> route to Admin Review Queue!
        item_tokens = set(norm_title.split())
        cand_tokens = set(normalize_token(cand.name).split())
        if item_tokens and cand_tokens:
            overlap = len(item_tokens & cand_tokens) / max(len(item_tokens), len(cand_tokens))
            if 0.65 <= overlap < 1.0 and cand_model != norm_model:
                # Guard against distinct numeric model numbers (e.g. R5 vs R9 vs R12)
                item_nums = set(re.findall(r"\d+", norm_model or norm_title))
                cand_nums = set(re.findall(r"\d+", cand_model or cand.name))
                if item_nums == cand_nums:
                    return (
                        "ambiguous_review",
                        cand,
                        round(overlap, 2),
                        (
                            f"Partial title similarity ({int(overlap * 100)}%) with '{cand.name}'. "
                            "Conservative matching requires admin confirmation."
                        ),
                    )

    return "create_new", None, 0.0, "Distinct canonical product."


async def import_retailer_feed_items(
    db: AsyncSession,
    *,
    retailer: Retailer,
    integration: RetailerIntegration | None,
    items: list[NormalizedFeedItem],
    adapter_type: str,
    auto_publish: bool = False,
    is_test_data: bool = False,
    remote: bool = False,
) -> RetailerImportJob:
    """
    Imports normalized feed items for a retailer, updating existing offers on price/stock changes,
    conservatively matching exact products, and queuing ambiguous matches for admin review.
    """
    now = datetime.now(timezone.utc)
    created = 0
    updated = 0
    queued = 0

    for item in items:
        existing_offer = (
            await db.execute(
                select(RetailerOffer).where(
                    RetailerOffer.retailer_id == retailer.id,
                    RetailerOffer.external_product_id == item.external_product_id,
                )
            )
        ).scalar_one_or_none()

        aff_url, aff_ok = build_offer_affiliate_url(
            item.retailer_product_url, item.affiliate_url, retailer, integration
        )

        if existing_offer is not None:
            if existing_offer.is_test_data != is_test_data:
                raise ValueError("This external ID is already used in a different test or live catalogue.")
            if remote and existing_offer.source_type in ("manual", "manual_approved"):
                continue
            # Preserve the reviewed match. Reused retailer IDs must not silently reprice another model.
            identities = (
                (existing_offer.brand_raw, item.brand),
                (existing_offer.model_code, item.model),
                (existing_offer.variant_raw, item.variant),
            )
            if (
                any(old and normalize_token(old) != normalize_token(new) for old, new in identities)
                or (existing_offer.gtin and item.gtin and existing_offer.gtin != item.gtin)
                or is_bundle_text(existing_offer.retailer_title, existing_offer.variant_raw)
                != is_bundle_text(item.retailer_title, item.variant)
            ):
                raise ValueError("Product identity changed for an existing external ID. Review this feed.")
            existing_offer.retailer_title = item.retailer_title
            existing_offer.price_inr = item.price_inr
            existing_offer.mrp_inr = item.mrp_inr
            existing_offer.availability_status = item.availability_status
            existing_offer.shipping_info = item.shipping_info
            existing_offer.retailer_product_url = item.retailer_product_url
            existing_offer.affiliate_url = aff_url
            existing_offer.is_affiliate_approved = aff_ok
            existing_offer.image_url = item.image_url or existing_offer.image_url
            existing_offer.last_synced_at = now
            existing_offer.feed_unavailable = False
            existing_offer.source_type = f"remote_{adapter_type}" if remote else adapter_type
            if existing_offer.offer_status == "expired":
                existing_offer.offer_status = "published" if auto_publish else "pending_review"
            updated += 1
            continue

        decision, matched_product, confidence, reason = await evaluate_conservative_match(
            db, item, is_test_data=is_test_data
        )
        item_bundle = is_bundle_text(item.retailer_title, item.variant)

        canonical_id: str | None = None
        offer_status = "pending_review"

        if decision == "exact_match" and matched_product is not None:
            canonical_id = matched_product.id
            offer_status = "published" if (auto_publish and retailer.is_active) else "pending_review"
        elif decision == "create_new":
            ckey = build_canonical_key(item.brand, item.model, item.variant, item_bundle)
            if is_test_data:
                ckey = f"test::{ckey}"
            slug_base = make_slug(f"{item.brand} {item.model} {item.variant}")
            existing_slug = (
                await db.execute(
                    select(CanonicalProduct.id).where(CanonicalProduct.slug == slug_base)
                )
            ).scalar_one_or_none()
            slug = f"{slug_base}-{uuid4().hex[:12]}" if existing_slug else slug_base
            new_cp = CanonicalProduct(
                slug=slug,
                brand=item.brand or "Unbranded",
                name=item.retailer_title[:220],
                description=item.description,
                model=item.model,
                variant=item.variant,
                category=item.category,
                canonical_key=ckey,
                canonical_identifier=(f"test::{item.gtin}" if is_test_data and item.gtin else item.gtin) or None,
                image_url=item.image_url,
                is_published=auto_publish,
                is_test_data=is_test_data,
            )
            db.add(new_cp)
            await db.flush()
            canonical_id = new_cp.id
            offer_status = "published" if (auto_publish and retailer.is_active) else "pending_review"

        offer = RetailerOffer(
            canonical_product_id=canonical_id,
            retailer_id=retailer.id,
            external_product_id=item.external_product_id,
            sku=item.sku,
            gtin=item.gtin,
            model_code=item.model,
            retailer_title=item.retailer_title,
            brand_raw=item.brand,
            variant_raw=item.variant,
            category_raw=item.category,
            price_inr=item.price_inr,
            mrp_inr=item.mrp_inr,
            availability_status=item.availability_status,
            shipping_info=item.shipping_info,
            retailer_product_url=item.retailer_product_url,
            affiliate_url=aff_url,
            is_affiliate_approved=aff_ok,
            image_url=item.image_url,
            image_provenance=f"{retailer.name} feed"[:120] if item.image_url else "",
            source_type=f"remote_{adapter_type}" if remote else adapter_type,
            offer_status=offer_status,
            last_synced_at=now,
            is_test_data=is_test_data,
        )
        db.add(offer)
        await db.flush()
        created += 1

        if decision == "ambiguous_review":
            db.add(
                ProductMatchingReview(
                    offer_id=offer.id,
                    suggested_canonical_product_id=matched_product.id if matched_product else None,
                    confidence_score=confidence,
                    match_reason=reason,
                    status="pending",
                )
            )
            queued += 1

    if integration is not None and (remote or not integration.auto_refresh) and not (is_test_data and not retailer.is_test_data):
        integration.last_synced_at = now
        integration.last_sync_status = "success"
        integration.last_sync_error = ""

    job = RetailerImportJob(
        retailer_id=retailer.id,
        adapter_type=adapter_type,
        status="success",
        items_processed=len(items),
        offers_created=created,
        offers_updated=updated,
        queued_for_review=queued,
        completed_at=now,
    )
    db.add(job)
    await db.flush()
    return job


def feed_hostname(url: str) -> str:
    """Credentials belong in the encrypted header field, never in the URL."""
    if not safe_http_url(url):
        raise ValueError("Enter a valid feed URL.")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.query or parsed.fragment:
        raise ValueError("Use an HTTPS feed URL on port 443 without credentials, query or fragment.")
    host = parsed.hostname.encode("idna").decode("ascii")
    if "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
        raise ValueError("Use the retailer's public domain name.")
    return host


async def download_feed(integration: RetailerIntegration) -> str:
    """Only fetch owner-enabled feeds. Pin the validated public address through TLS."""
    host = feed_hostname(integration.feed_url)
    records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ip_address(record[4][0]) for record in records]
    if not addresses or any(not addr.is_global or addr.is_multicast for addr in addresses):
        raise ValueError("Feed must resolve to public addresses only.")
    address = min(addresses, key=lambda addr: addr.version)
    url = httpx.URL(integration.feed_url).copy_with(host=str(address))
    headers = {"Host": host, "Accept-Encoding": "identity"}
    if integration.encrypted_credentials:
        credentials = json.loads(decrypt_secret(integration.encrypted_credentials))
        if credentials.get("api_key"):
            headers["X-API-Key"] = credentials["api_key"]
        elif credentials.get("bearer_token"):
            headers["Authorization"] = f"Bearer {credentials['bearer_token']}"
        else:
            raise ValueError("Unsupported retailer credential type.")
    async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
        async with client.stream("GET", url, headers=headers, extensions={"sni_hostname": host}) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Compressed feeds are unsupported.")
            body = bytearray()
            async for chunk in response.aiter_raw(chunk_size=32_768):
                body.extend(chunk)
                if len(body) > 500_000:
                    raise ValueError("Feed exceeds the size limit.")
            return body.decode("utf-8-sig")


async def run_due_retailer_sync_pass(db: AsyncSession, batch_size: int = 3) -> int:
    """Claim each due integration once. Never publish a new offer without review."""
    now = datetime.now(timezone.utc)
    candidates = (await db.execute(
        select(RetailerIntegration.id, RetailerIntegration.last_attempt_at,
               RetailerIntegration.sync_interval_minutes, RetailerIntegration.updated_at)
        .join(Retailer)
        .where(RetailerIntegration.auto_refresh.is_(True), RetailerIntegration.is_enabled.is_(True),
               RetailerIntegration.adapter_type != "manual", Retailer.is_active.is_(True))
        .order_by(RetailerIntegration.last_attempt_at.asc().nulls_first())
    )).all()
    processed = 0
    for integration_id, attempted, interval, version in candidates:
        if processed >= batch_size:
            break
        if attempted and attempted.replace(tzinfo=timezone.utc) + timedelta(minutes=interval) > now:
            continue
        claim = await db.execute(
            update(RetailerIntegration)
            .where(RetailerIntegration.id == integration_id, RetailerIntegration.updated_at == version)
            .values(last_attempt_at=now, last_sync_status="processing", last_sync_error="")
        )
        await db.commit()
        if claim.rowcount != 1:
            continue
        processed += 1
        integration = await db.get(RetailerIntegration, integration_id, populate_existing=True)
        if not integration:
            continue
        version = integration.updated_at
        await db.commit()  # release the pool connection during the network request
        items = None
        try:
            content = await asyncio.wait_for(download_feed(integration), timeout=15)
            items = parse_feed_payload(adapter_type=integration.adapter_type, raw_content=content,
                                       field_mapping=integration.field_mapping_json)
        except (OSError, ValueError, OverflowError, httpx.HTTPError, ET.ParseError, csv.Error, RecursionError):
            pass  # Never retain provider responses, URLs or decrypted credentials in errors.

        integration = await db.get(RetailerIntegration, integration_id, populate_existing=True, with_for_update=True)
        if not integration or version != integration.updated_at:
            await db.commit()
            continue  # owner replaced or disabled this integration during the request
        retailer = await db.get(Retailer, integration.retailer_id, populate_existing=True)
        if not retailer or not retailer.is_active:
            integration.last_sync_status = "paused"
            await db.commit()
            continue
        await db.execute(
            update(RetailerOffer)
            .where(RetailerOffer.retailer_id == retailer.id, RetailerOffer.source_type.startswith("remote_"))
            .values(feed_unavailable=True)
        )
        if items:
            try:
                async with db.begin_nested():
                    await import_retailer_feed_items(
                        db, retailer=retailer, integration=integration, items=items, remote=True,
                        adapter_type=integration.adapter_type, is_test_data=retailer.is_test_data,
                    )
            except (DataError, IntegrityError, ValueError):
                await db.refresh(integration)
                items = None
        if not items:
            integration.last_sync_status = "error"
            integration.last_sync_error = "Refresh failed. Check feed access, format, mapping and product IDs."
            db.add(RetailerImportJob(
                retailer_id=retailer.id, adapter_type=integration.adapter_type, status="error",
                error_message=integration.last_sync_error, completed_at=datetime.now(timezone.utc),
            ))
        await db.commit()
    return processed
