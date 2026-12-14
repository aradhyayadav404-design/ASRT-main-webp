from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.email_system import DualEmailSubscribeRequest, subscribe_email_updates
from app.core.access_policy import (
    AccessContext,
    evaluate_access_context,
    get_access_context,
    get_discord_membership_verification,
    is_steam_identity_verified,
    provider_time_utc,
    require_pit_shop_access,
    require_directory_access,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_optional_current_user
from app.models.cms import MediaAsset, BrandSettings, NavigationItem, SitePage
from app.models.content import (
    ContactEnquiry,
    NewsArticle,
    PitStopDeal,
)
from app.models.directory import Collaborator, Partner, Sponsor
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.marketplace import CanonicalProduct, Retailer, RetailerOffer
from app.models.racing import EventEntry, RaceResult, RacingEvent
from app.models.social import DriverBlock, Friendship
from app.models.users import User
from app.services.editorial import active_member_count
from app.services.marketplace import STALE_OFFER_DAYS, catalogue_categories, hidden_categories
from app.services.sim_sync import (
    SUPPORTED_SIMULATOR_CATALOG,
    iracing_adapter,
    is_eligible_for_directory,
)
from app.schemas.cms import BrandSettingsOut, NavigationItemOut, SitePageOut
from app.schemas.platform import (
    ContactEnquiryCreate,
    DirectoryCardOut,
    DriverCardOut,
    DriverSimulatorOut,
    HomePagePayload,
    NewsCardOut,
    NewsletterSubscribeRequest,
    PitStopDealCardOut,
    RacingEventCardOut,
    RecentResultHighlightOut,
    VerifiedPlatformStatsOut,
)

router = APIRouter(prefix="/public", tags=["Public Website"])

PIT_STOP_STALE_DAYS = 14


def _safe_public_url(url: str | None) -> str | None:
    if not url:
        return None
    trimmed = url.strip()
    if trimmed.startswith(("https://", "http://", "/")):
        return trimmed
    return None


def _profile_visible():
    # An owner-curated listing without a connected account may be published directly.
    return and_(
        DriverProfile.is_public.is_(True),
        or_(
            DriverProfile.user_id.is_(None),
            and_(
                DriverProfile.profile_display_consent.is_(True),
                DriverProfile.approval_status == "approved",
                select(User.id).where(User.id == DriverProfile.user_id, User.is_active.is_(True)).exists(),
            ),
        ),
    )


def _public_results_visible():
    return and_(
        _profile_visible(),
        or_(
            DriverProfile.user_id.is_(None),
            and_(DriverProfile.show_stats_publicly.is_(True), DriverProfile.stats_display_consent.is_(True)),
        ),
    )


def _member_directory_visible(ctx: AccessContext):
    if not ctx.driver:
        return _profile_visible()
    blocked = select(DriverBlock.id).where(or_(
        and_(DriverBlock.blocker_driver_id == ctx.driver.id, DriverBlock.blocked_driver_id == DriverProfile.id),
        and_(DriverBlock.blocked_driver_id == ctx.driver.id, DriverBlock.blocker_driver_id == DriverProfile.id),
    )).exists()
    return and_(_profile_visible(), ~blocked)


def _membership_current(driver: DriverProfile) -> bool:
    return get_discord_membership_verification(
        driver, get_settings().discord_membership_verification_ttl_hours
    ).status == "verified"


def _driver_to_card(driver: DriverProfile, *, include_member_stats: bool = False) -> DriverCardOut:
    approved_image = driver.approved_portrait_url or driver.avatar_url or ""
    share_discord = include_member_stats and driver.share_discord_with_members
    share_stats = include_member_stats and driver.show_stats_publicly and driver.stats_display_consent
    sims_out = []
    for s in driver.simulators:
        if not is_eligible_for_directory(s, s.simulator):
            continue
        sim_card = DriverSimulatorOut.model_validate(s)
        # Internal provider errors and unstructured member notes never belong on cards.
        sim_card.stats_json = {}
        sim_card.current_playing = None
        sim_card.last_sync_error = ""
        if not share_stats or s.sync_status in ("error", "not_configured", "private_or_unavailable"):
            sim_card.lifetime_minutes = None
            sim_card.recent_2w_minutes = None
            sim_card.last_played_at = None
        if not include_member_stats:
            sim_card.last_synced_at = None
            sim_card.sync_status = "unavailable"
            sim_card.in_game_name = None
            sim_card.primary_class = None
            sim_card.activity_tags_json = []
        sims_out.append(sim_card)
    return DriverCardOut(
        id=driver.id,
        slug=driver.slug,
        racing_name=driver.racing_name,
        country_code=driver.country_code if driver.show_country_publicly else "",
        car_number=driver.car_number,
        bio=driver.bio,
        approved_image_url=approved_image,
        is_featured=driver.is_featured,
        featured_order=driver.featured_order,
        is_sim_shepherd=driver.is_sim_shepherd,
        sim_shepherd_role=driver.sim_shepherd_role if driver.is_sim_shepherd else None,
        steam_verified=is_steam_identity_verified(driver),
        discord_linked=include_member_stats and bool(driver.discord_user_id and driver.discord_linked_at),
        discord_user_id=driver.discord_user_id if share_discord else None,
        discord_username=driver.discord_username if share_discord else None,
        discord_server_member_verified=include_member_stats and _membership_current(driver),
        simulators=sims_out,
    )


def _deal_to_card(deal: PitStopDeal) -> PitStopDealCardOut:
    now = datetime.now(timezone.utc)
    checked = deal.last_checked_at
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    is_stale = (now - checked) > timedelta(days=PIT_STOP_STALE_DAYS)
    return PitStopDealCardOut(
        id=deal.id,
        slug=deal.slug,
        title=deal.title,
        category=deal.category,
        brand=deal.brand,
        retailer_name=deal.retailer_name,
        price_inr=deal.price_inr,
        mrp_inr=deal.mrp_inr,
        availability_status=deal.availability_status,
        product_url=_safe_public_url(deal.product_url) or "#",
        image_url=deal.image_url or "",
        source_type=deal.source_type,
        last_checked_at=deal.last_checked_at,
        is_stale=is_stale,
    )


@router.get("/home", response_model=HomePagePayload)
async def get_homepage_payload(
    viewer_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    brand_res = await db.execute(
        select(BrandSettings).where(BrandSettings.singleton_key == "primary")
    )
    brand = brand_res.scalar_one_or_none()
    if brand is None:
        raise HTTPException(status_code=500, detail="Brand settings missing.")

    is_admin_viewer = bool(viewer_user is not None and viewer_user.role in ("owner", "admin"))
    pit_shop_visible_to_viewer = bool(brand.pit_shop_public_enabled or is_admin_viewer)

    nav_res = await db.execute(
        select(NavigationItem)
        .where(NavigationItem.is_visible.is_(True))
        .order_by(NavigationItem.sort_order.asc())
    )
    nav_rows = [
        n
        for n in nav_res.scalars().all()
        if pit_shop_visible_to_viewer or n.href not in ("/pit-stop", "/pit-shop")
    ]
    page_res = await db.execute(
        select(SitePage)
        .options(selectinload(SitePage.sections))
        .where(SitePage.slug == "home", SitePage.status == "published")
    )
    page = page_res.scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="Home page not published.")

    # Featured drivers (admin-ordered, strictly public only)
    featured_drivers_res = await db.execute(
        select(DriverProfile)
        .options(selectinload(DriverProfile.simulators))
        .where(_profile_visible(), DriverProfile.is_featured.is_(True))
        .order_by(DriverProfile.featured_order.asc(), DriverProfile.racing_name.asc())
        .limit(6)
    )

    # Featured Sim Shepherds team drivers (strictly public & approved team members)
    sim_shepherds_res = await db.execute(
        select(DriverProfile)
        .options(selectinload(DriverProfile.simulators))
        .where(_profile_visible(), DriverProfile.is_sim_shepherd.is_(True))
        .order_by(DriverProfile.featured_order.asc(), DriverProfile.racing_name.asc())
        .limit(6)
    )

    # Independent Directories (Partners, Collaborators, Sponsors)
    partners_res = await db.execute(
        select(Partner)
        .where(Partner.is_published.is_(True), Partner.is_featured.is_(True))
        .order_by(Partner.sort_order.asc(), Partner.name.asc())
        .limit(6)
    )
    collaborators_res = await db.execute(
        select(Collaborator)
        .where(Collaborator.is_published.is_(True), Collaborator.is_featured.is_(True))
        .order_by(Collaborator.sort_order.asc(), Collaborator.name.asc())
        .limit(6)
    )
    sponsors_res = await db.execute(
        select(Sponsor)
        .where(Sponsor.is_published.is_(True), Sponsor.is_featured.is_(True))
        .order_by(Sponsor.sort_order.asc(), Sponsor.name.asc())
        .limit(6)
    )

    # Published News (featured first, then newest)
    news_res = await db.execute(
        select(NewsArticle)
        .where(NewsArticle.status == "published")
        .order_by(
            NewsArticle.is_featured.desc(),
            NewsArticle.featured_order.asc(),
            NewsArticle.published_at.desc(),
        )
        .limit(4)
    )

    # Upcoming & Active Racing Events
    now = datetime.now(timezone.utc)
    events_res = await db.execute(
        select(RacingEvent)
        .where(RacingEvent.active_at(now))
        .order_by(RacingEvent.is_featured.desc(), RacingEvent.starts_at.asc())
        .limit(4)
    )

    # Recent Verified Race Results Highlights (completed events with P1 verified result)
    results_res = await db.execute(
        select(RaceResult, RacingEvent, DriverProfile)
        .join(RacingEvent, RaceResult.event_id == RacingEvent.id)
        .join(DriverProfile, RaceResult.driver_id == DriverProfile.id)
        .where(
            RacingEvent.completed_by(now),
            RaceResult.position == 1,
            RaceResult.verified_by_user_id.is_not(None),
            _public_results_visible(),
        )
        .order_by(RacingEvent.starts_at.desc())
        .limit(3)
    )
    recent_results = [
        RecentResultHighlightOut(
            event_id=evt.id,
            event_slug=evt.slug,
            event_title=evt.title,
            simulator=evt.simulator,
            winner_racing_name=drv.racing_name,
            position=res_row.position,
            points_awarded=res_row.points_awarded,
            completed_at=evt.ends_at or evt.starts_at,
        )
        for res_row, evt, drv in results_res.all()
    ]

    # Featured Approved Pit Stop Deals (strictly suppressed when Pit Shop is globally Hidden!)
    if pit_shop_visible_to_viewer:
        deals_res = await db.execute(
            select(PitStopDeal)
            .where(PitStopDeal.is_published.is_(True), PitStopDeal.is_featured.is_(True))
            .order_by(PitStopDeal.last_checked_at.desc())
            .limit(4)
        )
        pit_stop_deals_list = deals_res.scalars().all()
    else:
        pit_stop_deals_list = []

    # Real Verified Database Counts (NEVER fabricated)
    verified_active_members_count = await active_member_count(db)
    pub_drivers_count = (
        await db.execute(
            select(func.count(DriverProfile.id)).where(_profile_visible())
        )
    ).scalar_one() or 0
    sim_shepherds_count = (
        await db.execute(
            select(func.count(DriverProfile.id)).where(
                _profile_visible(), DriverProfile.is_sim_shepherd.is_(True)
            )
        )
    ).scalar_one() or 0
    active_events_count = (
        await db.execute(
            select(func.count(RacingEvent.id)).where(
                RacingEvent.active_at(now)
            )
        )
    ).scalar_one() or 0
    pub_partners_count = (
        await db.execute(select(func.count(Partner.id)).where(Partner.is_published.is_(True)))
    ).scalar_one() or 0
    pub_collaborators_count = (
        await db.execute(
            select(func.count(Collaborator.id)).where(Collaborator.is_published.is_(True))
        )
    ).scalar_one() or 0
    pub_sponsors_count = (
        await db.execute(select(func.count(Sponsor.id)).where(Sponsor.is_published.is_(True)))
    ).scalar_one() or 0
    pub_news_count = (
        await db.execute(
            select(func.count(NewsArticle.id)).where(NewsArticle.status == "published")
        )
    ).scalar_one() or 0
    if pit_shop_visible_to_viewer:
        pub_deals_count = (
            await db.execute(
                select(func.count(PitStopDeal.id)).where(PitStopDeal.is_published.is_(True))
            )
        ).scalar_one() or 0
        disabled_categories = hidden_categories(await catalogue_categories(db))
        pub_canonical_count = (
            await db.execute(
                select(func.count(CanonicalProduct.id.distinct())).join(RetailerOffer).join(Retailer).where(
                    CanonicalProduct.is_published.is_(True),
                    CanonicalProduct.is_test_data.is_(False),
                    CanonicalProduct.category.notin_(disabled_categories),
                    RetailerOffer.is_test_data.is_(False),
                    RetailerOffer.offer_status == "published",
                    Retailer.is_active.is_(True),
                    Retailer.is_test_data.is_(False),
                )
            )
        ).scalar_one() or 0
        pub_deals_count += pub_canonical_count
    else:
        pub_deals_count = 0

    pit_shop_has_current_offers = False
    if brand.pit_shop_public_enabled:
        current_offers = (
            select(RetailerOffer.id)
            .join(CanonicalProduct, RetailerOffer.canonical_product_id == CanonicalProduct.id)
            .join(Retailer, RetailerOffer.retailer_id == Retailer.id)
            .where(
                CanonicalProduct.is_published.is_(True),
                CanonicalProduct.is_test_data.is_(False),
                Retailer.is_active.is_(True),
                Retailer.is_test_data.is_(False),
                Retailer.affiliate_status == "approved",
                CanonicalProduct.category.notin_(disabled_categories),
                RetailerOffer.feed_unavailable.is_(False),
                RetailerOffer.offer_status == "published",
                RetailerOffer.is_test_data.is_(False),
                RetailerOffer.currency == "INR",
                RetailerOffer.price_inr > 0,
                RetailerOffer.availability_status.in_(("in_stock", "low_stock", "preorder")),
                RetailerOffer.last_synced_at >= now - timedelta(days=STALE_OFFER_DAYS),
            )
        )
        pit_shop_has_current_offers = bool(await db.scalar(select(current_offers.exists())))

    page_out = SitePageOut.from_public_page(page)
    if not pit_shop_visible_to_viewer:
        page_out.sections = [s for s in page_out.sections if s.section_type != "pit_stop_preview"]
    return HomePagePayload(
        brand=BrandSettingsOut.model_validate(brand),
        navigation=[NavigationItemOut.model_validate(n) for n in nav_rows],
        page=page_out,
        featured_drivers=[_driver_to_card(d) for d in featured_drivers_res.scalars().all()],
        featured_sim_shepherds=[_driver_to_card(d) for d in sim_shepherds_res.scalars().all()],
        sim_shepherds_count=sim_shepherds_count,
        featured_partners=[
            DirectoryCardOut(
                id=p.id,
                slug=p.slug,
                name=p.name,
                tagline=p.tagline,
                logo_url=p.logo_url or "",
                website_url=_safe_public_url(p.website_url),
                is_featured=p.is_featured,
                category_label=p.partner_category,
            )
            for p in partners_res.scalars().all()
        ],
        featured_collaborators=[
            DirectoryCardOut(
                id=c.id,
                slug=c.slug,
                name=c.name,
                tagline=c.tagline,
                logo_url=c.logo_url or "",
                website_url=_safe_public_url(c.website_url),
                is_featured=c.is_featured,
                category_label=c.collaborator_type,
            )
            for c in collaborators_res.scalars().all()
        ],
        featured_sponsors=[
            DirectoryCardOut(
                id=s.id,
                slug=s.slug,
                name=s.name,
                tagline=s.tagline,
                logo_url=s.logo_url or "",
                website_url=_safe_public_url(s.website_url),
                is_featured=s.is_featured,
                category_label=s.tier,
            )
            for s in sponsors_res.scalars().all()
        ],
        latest_news=[NewsCardOut.model_validate(n) for n in news_res.scalars().all()],
        upcoming_events=[RacingEventCardOut.from_event(e, now) for e in events_res.scalars().all()],
        recent_verified_results=recent_results,
        featured_pit_stop_deals=[_deal_to_card(d) for d in pit_stop_deals_list],
        verified_stats=VerifiedPlatformStatsOut(
            verified_active_members=verified_active_members_count,
            published_drivers=pub_drivers_count,
            published_sim_shepherds=sim_shepherds_count,
            active_events=active_events_count,
            published_partners=pub_partners_count,
            published_collaborators=pub_collaborators_count,
            published_sponsors=pub_sponsors_count,
            published_news=pub_news_count,
            published_pit_stop_deals=pub_deals_count,
            pit_shop_has_current_offers=pit_shop_has_current_offers,
        ),
    )


@router.get("/sim-shepherds", response_model=list[DriverCardOut])
async def list_sim_shepherds(
    simulator: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(DriverProfile)
        .options(selectinload(DriverProfile.simulators))
        .where(_profile_visible(), DriverProfile.is_sim_shepherd.is_(True))
    )
    if simulator:
        query = query.join(DriverSimulatorProfile).where(
            DriverSimulatorProfile.simulator == simulator.lower(), _verified_simulator()
        )
    res = await db.execute(query.offset(offset).limit(limit))
    return [_driver_to_card(d) for d in res.scalars().unique().all()]


@router.get("/drivers/directories")
async def get_driver_simulator_directories(
    _ctx: AccessContext = Depends(require_directory_access),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns ASRT's supported simulator directories with exact deduplicated counts
    of eligible public drivers (never counting self-declared unverified entries
    or duplicating a driver within a directory).
    """
    visible = _member_directory_visible(_ctx)
    rows = await db.execute(
        select(DriverSimulatorProfile.driver_id, DriverSimulatorProfile.simulator,
               DriverSimulatorProfile.activity_tags_json)
        .join(DriverProfile, DriverSimulatorProfile.driver_id == DriverProfile.id)
        .where(visible, _verified_simulator())
    )
    drivers_by_sim = {item["key"]: set() for item in SUPPORTED_SIMULATOR_CATALOG}
    for driver_id, simulator, tags in rows:
        key = simulator.lower()
        if key in drivers_by_sim and key != "no_hesi":
            drivers_by_sim[key].add(driver_id)
            if key == "ac" and "no_hesi" in (tags or []):
                drivers_by_sim["no_hesi"].add(driver_id)
    return {
        "total_public_drivers": await db.scalar(select(func.count(DriverProfile.id)).where(visible)),
        "iracing_provider_status": iracing_adapter.get_status(),
        "directories": [
            {**item, "eligible_driver_count": len(drivers_by_sim[item["key"]])}
            for item in SUPPORTED_SIMULATOR_CATALOG
        ],
    }


def _verified_simulator():
    return and_(
        or_(
            DriverSimulatorProfile.ownership_detected.is_(True),
            DriverSimulatorProfile.verification_status.in_(("provider_verified", "verified", "admin_verified")),
        ),
        or_(
            DriverSimulatorProfile.verification_source.is_(None),
            DriverSimulatorProfile.verification_source != "Steam Web API",
            func.coalesce(DriverSimulatorProfile.last_synced_at, DriverSimulatorProfile.created_at)
            > datetime.now(timezone.utc) - timedelta(hours=24),
        ),
    )


@router.get("/drivers", response_model=list[DriverCardOut])
async def list_drivers(
    q: str | None = Query(default=None, max_length=80),
    simulator: str | None = Query(default=None, max_length=32),
    sim_shepherds: bool = Query(default=False),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: AccessContext = Depends(require_directory_access),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(DriverProfile)
        .options(selectinload(DriverProfile.simulators))
        .where(_member_directory_visible(ctx))
        .order_by(DriverProfile.featured_order.asc(), DriverProfile.racing_name.asc(), DriverProfile.id)
    )
    if q:
        query = query.where(DriverProfile.racing_name.icontains(q.strip(), autoescape=True))
    if sim_shepherds:
        query = query.where(DriverProfile.is_sim_shepherd.is_(True))
    if simulator:
        key = simulator.lower().strip()
        if key not in {item["key"] for item in SUPPORTED_SIMULATOR_CATALOG}:
            return []
        # The former verified_only=false query parameter must not reveal self-declared entries.
        matches = select(DriverSimulatorProfile.id).where(
            DriverSimulatorProfile.driver_id == DriverProfile.id,
            DriverSimulatorProfile.simulator == ("ac" if key == "no_hesi" else key),
            _verified_simulator(),
        )
        if key == "no_hesi":
            matches = matches.where(cast(DriverSimulatorProfile.activity_tags_json, String).contains('"no_hesi"', autoescape=True))
        query = query.where(matches.exists())
    rows = await db.scalars(query.offset(offset).limit(limit))
    return [_driver_to_card(d, include_member_stats=ctx.state == "verified_member") for d in rows]


@router.get("/drivers/{slug}")
async def get_public_driver_profile(
    slug: str,
    ctx: AccessContext = Depends(get_access_context),
    db: AsyncSession = Depends(get_db),
):
    """
    Member-only driver profile showing independent per-simulator playtime/status,
    clearly separated from ASRT membership date & actual ASRT race participation.
    Enforces Three-State Access Policy:
    - STATE A (Guest) -> HTTP 401
    - STATE B (Steam-only / Discord unverified) -> allowed ONLY for own profile, HTTP 403 for all others
    - STATE C (Verified ASRT Discord Member / Staff) -> allowed for eligible public profiles
    """
    is_own_profile = bool(ctx.driver is not None and ctx.driver.slug == slug)
    if ctx.state == "guest":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "member_access_required",
                "access_state": "guest",
                "message": "Sign in with Steam and verify ASRT Discord server membership to view driver profiles.",
            },
        )
    if ctx.state != "verified_member" and not ctx.is_staff and not is_own_profile:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "discord_membership_required",
                "access_state": "steam_only",
                "discord_linked": bool(ctx.driver and ctx.driver.discord_linked_at is not None),
                "discord_server_member_verified": False,
                "message": "Verified ASRT Discord server membership is required to view other drivers' profiles and statistics.",
            },
        )
    viewer_user = ctx.user
    driver = (
        await db.execute(
            select(DriverProfile)
            .options(selectinload(DriverProfile.simulators))
            .where(DriverProfile.slug == slug, True if is_own_profile else _member_directory_visible(ctx))
        )
    ).scalar_one_or_none()
    if driver is None:
        raise HTTPException(status_code=404, detail="Public driver profile not found.")

    # Actual ASRT event participation & verified results (strictly separate from Steam game hours)
    entries_count = (
        await db.execute(
            select(func.count(EventEntry.id)).join(RacingEvent, RacingEvent.id == EventEntry.event_id).where(
                RacingEvent.status != "draft",
                EventEntry.driver_id == driver.id,
                EventEntry.status != "withdrawn",
            )
        )
    ).scalar_one() or 0
    results_rows = (
        await db.execute(
            select(RaceResult, RacingEvent, func.count(RaceResult.id).over())
            .join(RacingEvent, RaceResult.event_id == RacingEvent.id)
            .where(RaceResult.driver_id == driver.id, RaceResult.verified_by_user_id.is_not(None),
                   RacingEvent.status != "draft")
            .order_by(RacingEvent.starts_at.desc())
            .limit(10)
        )
    ).all()

    # Determine signed-in viewer's relationship with this driver
    relationship_state = {
        "viewer_authenticated": False,
        "status": "anonymous",
        "friendship_id": None,
        "can_message": False,
    }
    viewer_driver = ctx.driver
    if viewer_driver is not None:
        social_access = evaluate_access_context(viewer_user, viewer_driver, allow_staff_preview=False)
        if is_own_profile or social_access.state == "verified_member":
            relationship_state["viewer_authenticated"] = True
            if viewer_driver.id == driver.id:
                relationship_state["status"] = "self"
            else:
                lo, hi = sorted([viewer_driver.id, driver.id])
                fr = (
                    await db.execute(
                        select(Friendship).where(Friendship.pair_key == f"{lo}:{hi}")
                    )
                ).scalar_one_or_none()
                if fr is None or fr.status in ("declined", "cancelled"):
                    available = driver.user_id and is_steam_identity_verified(driver) and _membership_current(driver)
                    relationship_state["status"] = "none" if available else "unavailable"
                elif fr.status == "accepted":
                    relationship_state["status"] = "friends"
                    relationship_state["friendship_id"] = fr.id
                    relationship_state["can_message"] = True
                elif fr.status == "pending":
                    relationship_state["friendship_id"] = fr.id
                    relationship_state["status"] = (
                        "pending_outgoing"
                        if fr.requester_driver_id == viewer_driver.id
                        else "pending_incoming"
                    )

    member = ctx.state == "verified_member"
    share_discord = is_own_profile or (member and driver.share_discord_with_members)
    share_steam = is_own_profile or (member and driver.share_steam_with_members)
    share_stats = is_own_profile or (member and driver.show_stats_publicly and driver.stats_display_consent)
    if not share_stats:
        entries_count, results_rows = 0, []
    simulators_out = []
    for s in driver.simulators:
        # Respect driver's public stats privacy setting while still showing simulator membership
        if not is_eligible_for_directory(s, s.simulator):
            continue
        show_hours = share_stats and s.sync_status not in ("error", "not_configured", "private_or_unavailable")
        simulators_out.append(
            {
                "simulator": s.simulator,
                "in_game_name": s.in_game_name if share_stats else None,
                "primary_class": s.primary_class,
                "verification_status": s.verification_status,
                "verification_source": s.verification_source,
                "ownership_detected": s.ownership_detected,
                "eligible_for_directory": is_eligible_for_directory(s, s.simulator),
                "lifetime_minutes": s.lifetime_minutes if show_hours else None,
                "current_playing": s.current_playing if show_hours else None,
                "recent_2w_minutes": s.recent_2w_minutes if show_hours else None,
                "last_played_at": (
                    provider_time_utc(s.last_played_at) if (show_hours and s.last_played_at) else None
                ),
                "last_synced_at": provider_time_utc(s.last_synced_at) if s.last_synced_at else None,
                "activity_tags": s.activity_tags_json or [],
                "sync_status": s.sync_status,
                "hours_hidden_by_privacy": not share_stats,
            }
        )

    expires_at = None
    if member and viewer_driver and not is_own_profile:
        expires_at = get_discord_membership_verification(
            viewer_driver, get_settings().discord_membership_verification_ttl_hours
        ).expires_at
    return {
        "access_expires_at": expires_at,
        "driver": {
            "id": driver.id,
            "slug": driver.slug,
            "racing_name": driver.racing_name,
            "real_name": driver.real_name if is_own_profile or (member and driver.show_real_name_publicly) else None,
            "country_code": driver.country_code if driver.show_country_publicly else "",
            "car_number": driver.car_number,
            "bio": driver.bio,
            "experience_level": driver.experience_level,
            "preferred_classes": driver.preferred_classes_json or [],
            "approved_image_url": driver.approved_portrait_url or driver.avatar_url or "",
            "is_sim_shepherd": driver.is_sim_shepherd,
            "sim_shepherd_role": driver.sim_shepherd_role if driver.is_sim_shepherd else None,
            "steam_verified": is_steam_identity_verified(driver),
            "steam_profile_url": _safe_public_url(driver.steam_profile_url) if share_steam else None,
            "discord_linked": bool(driver.discord_user_id and driver.discord_linked_at),
            "discord_user_id": driver.discord_user_id if share_discord else None,
            "discord_username": driver.discord_username if share_discord else None,
            "discord_server_member_verified": _membership_current(driver),
            "discord_profile_url": (
                f"https://discord.com/users/{driver.discord_user_id}"
                if (
                    share_discord and driver.discord_linked_at and driver.discord_user_id
                    and driver.discord_user_id.isdigit()
                    and 17 <= len(driver.discord_user_id) <= 20
                )
                else None
            ),
            "social_links": {
                k: v
                for k, v in (driver.social_links_json or {}).items()
                if k in ("instagram", "youtube") and isinstance(v, str) and v.startswith("https://")
            },
            "achievements": (driver.achievements_json or []) if share_stats else [],
            "asrt_member_since": driver.created_at.isoformat(),
            "asrt_participation": {
                "hidden": not share_stats,
                "registered_events_count": int(entries_count),
                "verified_results_count": int(results_rows[0][2]) if results_rows else 0,
                "recent_results": [
                    {
                        "event_title": evt.title,
                        "simulator": evt.simulator,
                        "track_name": evt.track_name,
                        "position": r.position,
                        "points_awarded": r.points_awarded,
                        "date": evt.starts_at.isoformat() if evt.starts_at else None,
                    }
                    for r, evt, _count in results_rows
                ],
            },
            "simulators": simulators_out,
        },
        "relationship": relationship_state,
    }


@router.get("/partners", response_model=list[DirectoryCardOut])
async def list_partners(
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Partner)
        .where(Partner.is_published.is_(True))
        .order_by(Partner.sort_order.asc())
        .offset(offset)
        .limit(limit)
    )
    return [
        DirectoryCardOut(
            id=p.id,
            slug=p.slug,
            name=p.name,
            tagline=p.tagline,
            logo_url=p.logo_url or "",
            website_url=_safe_public_url(p.website_url),
            is_featured=p.is_featured,
            category_label=p.partner_category,
        )
        for p in res.scalars().all()
    ]


@router.get("/collaborators", response_model=list[DirectoryCardOut])
async def list_collaborators(
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Collaborator)
        .where(Collaborator.is_published.is_(True))
        .order_by(Collaborator.sort_order.asc())
        .offset(offset)
        .limit(limit)
    )
    return [
        DirectoryCardOut(
            id=c.id,
            slug=c.slug,
            name=c.name,
            tagline=c.tagline,
            logo_url=c.logo_url or "",
            website_url=_safe_public_url(c.website_url),
            is_featured=c.is_featured,
            category_label=c.collaborator_type,
        )
        for c in res.scalars().all()
    ]


@router.get("/sponsors", response_model=list[DirectoryCardOut])
async def list_sponsors(
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Sponsor)
        .where(Sponsor.is_published.is_(True))
        .order_by(Sponsor.sort_order.asc())
        .offset(offset)
        .limit(limit)
    )
    return [
        DirectoryCardOut(
            id=s.id,
            slug=s.slug,
            name=s.name,
            tagline=s.tagline,
            logo_url=s.logo_url or "",
            website_url=_safe_public_url(s.website_url),
            is_featured=s.is_featured,
            category_label=s.tier,
        )
        for s in res.scalars().all()
    ]


@router.get("/racing/events", response_model=list[RacingEventCardOut])
async def list_racing_events(
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(RacingEvent)
        .where(RacingEvent.status != "draft")
        .order_by(RacingEvent.starts_at.desc())
        .offset(offset)
        .limit(limit)
    )
    now = datetime.now(timezone.utc)
    return [RacingEventCardOut.from_event(e, now) for e in res.scalars().all()]


@router.get("/news", response_model=list[NewsCardOut])
async def list_news(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(NewsArticle)
        .where(NewsArticle.status == "published")
        .order_by(NewsArticle.published_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return [NewsCardOut.model_validate(n) for n in res.scalars().all()]


@router.get("/pit-stop", response_model=list[PitStopDealCardOut])
async def list_pit_stop_deals(
    category: str | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _preview: bool = Depends(require_pit_shop_access),
    db: AsyncSession = Depends(get_db),
):
    query = select(PitStopDeal).where(PitStopDeal.is_published.is_(True))
    if category:
        query = query.where(PitStopDeal.category == category)
    res = await db.execute(
        query.order_by(PitStopDeal.last_checked_at.desc()).offset(offset).limit(limit)
    )
    return [_deal_to_card(d) for d in res.scalars().all()]


@router.get("/partners/{slug}")
async def get_partner_detail(slug: str, db: AsyncSession = Depends(get_db)):
    p = (
        await db.execute(select(Partner).where(Partner.slug == slug, Partner.is_published.is_(True)))
    ).scalar_one_or_none()
    if p is None:
        raise HTTPException(status_code=404, detail="Partner not found.")
    return {
        "id": p.id,
        "slug": p.slug,
        "name": p.name,
        "tagline": p.tagline,
        "description": p.description,
        "products_services": p.products_services,
        "logo_url": p.logo_url,
        "website_url": _safe_public_url(p.website_url),
        "instagram_url": _safe_public_url(p.instagram_url),
        "youtube_url": _safe_public_url(p.youtube_url),
        "discord_url": _safe_public_url(p.discord_url),
        "category_label": p.partner_category,
    }


@router.get("/collaborators/{slug}")
async def get_collaborator_detail(slug: str, db: AsyncSession = Depends(get_db)):
    c = (
        await db.execute(
            select(Collaborator).where(Collaborator.slug == slug, Collaborator.is_published.is_(True))
        )
    ).scalar_one_or_none()
    if c is None:
        raise HTTPException(status_code=404, detail="Collaborator not found.")
    return {
        "id": c.id,
        "slug": c.slug,
        "name": c.name,
        "tagline": c.tagline,
        "description": c.description,
        "products_services": c.products_services,
        "logo_url": c.logo_url,
        "website_url": _safe_public_url(c.website_url),
        "instagram_url": _safe_public_url(c.instagram_url),
        "youtube_url": _safe_public_url(c.youtube_url),
        "discord_url": _safe_public_url(c.discord_url),
        "category_label": c.collaborator_type,
    }


@router.get("/sponsors/{slug}")
async def get_sponsor_detail(slug: str, db: AsyncSession = Depends(get_db)):
    s = (
        await db.execute(select(Sponsor).where(Sponsor.slug == slug, Sponsor.is_published.is_(True)))
    ).scalar_one_or_none()
    if s is None:
        raise HTTPException(status_code=404, detail="Sponsor not found.")
    return {
        "id": s.id,
        "slug": s.slug,
        "name": s.name,
        "tagline": s.tagline,
        "description": s.description,
        "products_services": s.products_services,
        "logo_url": s.logo_url,
        "website_url": _safe_public_url(s.website_url),
        "instagram_url": _safe_public_url(s.instagram_url),
        "youtube_url": _safe_public_url(s.youtube_url),
        "discord_url": _safe_public_url(s.discord_url),
        "category_label": s.tier,
        "campaign_title": s.campaign_title,
        "campaign_description": s.campaign_description,
    }


@router.get("/racing/events/{slug}")
async def get_racing_event_detail(slug: str, db: AsyncSession = Depends(get_db)):
    evt = (
        await db.execute(
            select(RacingEvent)
            .options(selectinload(RacingEvent.entries), selectinload(RacingEvent.results))
            .where(RacingEvent.slug == slug, RacingEvent.status != "draft")
        )
    ).scalar_one_or_none()
    if evt is None:
        raise HTTPException(status_code=404, detail="Racing event not found.")

    active_entries = [entry for entry in evt.entries if entry.status != "withdrawn"]
    verified_results = [result for result in evt.results if result.verified_by_user_id is not None]
    driver_ids = {entry.driver_id for entry in active_entries} | {result.driver_id for result in verified_results}
    drivers = await db.scalars(
        select(DriverProfile).where(DriverProfile.id.in_(driver_ids), _profile_visible())
    )
    public_drivers = {driver.id: driver for driver in drivers}
    results_names = {
        driver.id: driver.racing_name for driver in public_drivers.values()
        if not driver.user_id or (driver.show_stats_publicly and driver.stats_display_consent)
    }

    entries = []
    for entry in active_entries:
        driver = public_drivers.get(entry.driver_id)
        entries.append({
            "driver_name": driver.racing_name if driver else "Private driver",
            "driver_slug": driver.slug if driver else None,
            "car_number": entry.car_number if driver else None,
            "car_model": entry.car_model if driver else None,
            "team_name": entry.team_name if driver else None,
            "status": entry.status,
        })

    return {
        **RacingEventCardOut.from_event(evt, datetime.now(timezone.utc)).model_dump(exclude={"is_featured"}),
        "max_entries": evt.max_entries,
        "briefing_markdown": evt.briefing_markdown,
        "entries": entries,
        "results": [
            {
                "position": r.position,
                "driver_name": results_names.get(r.driver_id, "Private driver"),
                "laps_completed": r.laps_completed,
                "points_awarded": r.points_awarded,
                "status_flag": r.status_flag,
                "verified": True,
            }
            for r in sorted(verified_results, key=lambda result: result.position)
        ],
    }


@router.get("/news/{slug}")
async def get_news_article_detail(slug: str, db: AsyncSession = Depends(get_db)):
    art = (
        await db.execute(
            select(NewsArticle).where(NewsArticle.slug == slug, NewsArticle.status == "published")
        )
    ).scalar_one_or_none()
    if art is None:
        raise HTTPException(status_code=404, detail="News article not found.")
    return {
        "id": art.id,
        "slug": art.slug,
        "title": art.title,
        "excerpt": art.excerpt,
        "body_markdown": art.body_markdown,
        "category": art.category,
        "cover_image_url": art.cover_image_url,
        "video_url": _safe_public_url(art.video_url),
        "published_at": art.published_at.isoformat() if art.published_at else None,
    }


@router.get("/media/{folder}/{filename}")
async def serve_public_cms_media(folder: str, filename: str, db: AsyncSession = Depends(get_db)):
    if folder == "drivers" or not re.match(r"^[a-z0-9_-]{1,32}$", folder) or not re.match(
        r"^[a-f0-9]{32}\.(jpg|png|webp|mp4|webm)$", filename
    ):
        raise HTTPException(status_code=404, detail="Media file not found.")
    from app.core.config import get_settings

    target = Path(get_settings().media_local_root) / folder / filename
    if not target.is_file():
        saved = (await db.execute(select(MediaAsset.payload, MediaAsset.mime_type).where(
            MediaAsset.public_url == f"/api/v1/public/media/{folder}/{filename}",
            MediaAsset.payload.is_not(None),
        ))).first()
        if saved:
            return Response(saved.payload, media_type=saved.mime_type)
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(target)


@router.post("/enquiries", status_code=status.HTTP_201_CREATED)
async def submit_contact_enquiry(
    payload: ContactEnquiryCreate,
    db: AsyncSession = Depends(get_db),
):
    enquiry = ContactEnquiry(
        enquiry_type=payload.enquiry_type,
        sender_name=payload.sender_name,
        sender_email=payload.sender_email,
        organization=payload.organization,
        discord_handle=payload.discord_handle,
        subject=payload.subject,
        message=payload.message,
        status="new",
    )
    db.add(enquiry)
    await db.commit()
    return {
        "id": enquiry.id,
        "status": "received",
        "message": "Your enquiry has been logged safely for the ASRT team.",
    }


@router.post("/newsletter/subscribe", status_code=status.HTTP_201_CREATED)
async def subscribe_newsletter(
    payload: NewsletterSubscribeRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await subscribe_email_updates(
        DualEmailSubscribeRequest(email=payload.email, explicit_consent=payload.explicit_consent),
        db=db,
    )
    return {**result, "unsubscribe_token_issued": True}
