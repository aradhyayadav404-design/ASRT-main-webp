from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from app.models.racing import RacingEvent, RacingEventEligibility, racing_time_utc

from app.schemas.cms import BrandSettingsOut, NavigationItemOut, SitePageOut


class DriverSimulatorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    simulator: str
    in_game_name: Optional[str] = None
    primary_class: Optional[str] = None
    verification_status: str
    verification_source: Optional[str] = None
    ownership_detected: bool = False
    lifetime_minutes: Optional[int] = None
    current_playing: Optional[bool] = None
    recent_2w_minutes: Optional[int] = None
    last_played_at: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None
    activity_tags_json: list[str] = Field(default_factory=list)
    sync_status: str = "not_synced"
    last_sync_error: str = ""
    stats_json: dict[str, Any] = Field(default_factory=dict)


class DriverCardOut(BaseModel):
    """Public driver card — never exposes private fields (real_name, email, steam_id_64, unapproved portraits)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    racing_name: str
    country_code: str = ""
    car_number: Optional[str] = None
    bio: str = ""
    approved_image_url: str = ""
    is_featured: bool
    featured_order: int = 0
    is_sim_shepherd: bool
    sim_shepherd_role: Optional[str] = None
    steam_verified: bool = False
    discord_linked: bool = False
    discord_user_id: Optional[str] = None
    discord_username: Optional[str] = None
    discord_server_member_verified: bool = False
    simulators: list[DriverSimulatorOut] = []


class DirectoryCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    tagline: str
    logo_url: str = ""
    website_url: Optional[str] = None
    is_featured: bool
    category_label: str = ""


class NewsCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    title: str
    excerpt: str
    category: str
    cover_image_url: str = ""
    is_featured: bool = False
    published_at: Optional[datetime] = None


class RacingEventCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    title: str
    championship_name: Optional[str] = None
    simulator: str
    track_name: str
    car_class: str
    status: str
    eligibility: RacingEventEligibility = "driver"
    is_featured: bool = False
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    registration_opens_at: Optional[datetime] = None
    registration_closes_at: Optional[datetime] = None

    @field_validator("starts_at", "ends_at", "registration_opens_at", "registration_closes_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime | None) -> datetime | None:
        return racing_time_utc(value)

    @classmethod
    def from_event(cls, event: RacingEvent, now: datetime) -> "RacingEventCardOut":
        card = cls.model_validate(event)
        card.status = event.effective_status_at(now)
        return card


class RecentResultHighlightOut(BaseModel):
    event_id: str
    event_slug: str
    event_title: str
    simulator: str
    winner_racing_name: str
    position: int
    points_awarded: int
    completed_at: Optional[datetime] = None


class PitStopDealCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    title: str
    category: str
    brand: str
    retailer_name: str
    price_inr: int
    mrp_inr: Optional[int] = None
    availability_status: str
    product_url: str
    image_url: str = ""
    source_type: str
    last_checked_at: datetime
    is_stale: bool = False


class VerifiedPlatformStatsOut(BaseModel):
    """Real database counts ONLY — never fabricated."""

    verified_active_members: int = 0
    published_drivers: int = 0
    published_sim_shepherds: int = 0
    active_events: int = 0
    published_partners: int = 0
    published_collaborators: int = 0
    published_sponsors: int = 0
    published_news: int = 0
    published_pit_stop_deals: int = 0
    pit_shop_has_current_offers: bool = False


class HomePagePayload(BaseModel):
    brand: BrandSettingsOut
    navigation: list[NavigationItemOut]
    page: SitePageOut
    featured_drivers: list[DriverCardOut]
    featured_sim_shepherds: list[DriverCardOut]
    sim_shepherds_count: int
    featured_partners: list[DirectoryCardOut]
    featured_collaborators: list[DirectoryCardOut]
    featured_sponsors: list[DirectoryCardOut]
    latest_news: list[NewsCardOut]
    upcoming_events: list[RacingEventCardOut]
    recent_verified_results: list[RecentResultHighlightOut]
    featured_pit_stop_deals: list[PitStopDealCardOut]
    verified_stats: VerifiedPlatformStatsOut


class ContactEnquiryCreate(BaseModel):
    enquiry_type: str = Field(pattern=r"^(general|partnership|collaboration|team)$")
    sender_name: str = Field(min_length=2, max_length=120)
    sender_email: EmailStr
    organization: Optional[str] = Field(default=None, max_length=160)
    discord_handle: Optional[str] = Field(default=None, max_length=120)
    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=10, max_length=5000)


class NewsletterSubscribeRequest(BaseModel):
    email: EmailStr
    explicit_consent: bool = Field(
        description="Must be explicitly true to record newsletter opt-in consent."
    )
