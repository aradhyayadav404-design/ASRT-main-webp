from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class AchievementItem(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    simulator: str = Field(default="", max_length=48)
    year: Optional[int] = Field(default=None, ge=1990, le=2100)
    notes: str = Field(default="", max_length=320)
    # Self-entered achievements are always labelled self_declared
    verification_status: str = Field(default="self_declared")


class SimulatorUpsertRequest(BaseModel):
    simulator: str = Field(min_length=2, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")
    in_game_name: Optional[str] = Field(default=None, max_length=120)
    primary_class: Optional[str] = Field(default=None, max_length=80)
    experience_notes: Optional[str] = Field(default=None, max_length=240)


class OnboardingSaveRequest(BaseModel):
    step: int = Field(default=1, ge=1, le=5)
    complete: bool = False
    racing_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    real_name: Optional[str] = Field(default=None, max_length=120)
    country_code: Optional[str] = Field(default=None, max_length=8)
    car_number: Optional[str] = Field(default=None, max_length=16)
    bio: Optional[str] = Field(default=None, max_length=2000)
    experience_level: Optional[str] = Field(default=None, max_length=64)
    preferred_classes: Optional[list[str]] = None
    simulators: Optional[list[SimulatorUpsertRequest]] = None
    discord_username: Optional[str] = Field(default=None, max_length=120)
    social_links: Optional[dict[str, str]] = None
    achievements: Optional[list[AchievementItem]] = None
    is_public: Optional[bool] = None
    show_country_publicly: Optional[bool] = None
    show_real_name_publicly: Optional[bool] = None
    show_stats_publicly: Optional[bool] = None
    profile_display_consent: Optional[bool] = None
    stats_display_consent: Optional[bool] = None


class DriverProfileUpdateRequest(BaseModel):
    racing_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    real_name: Optional[str] = Field(default=None, max_length=120)
    bio: Optional[str] = Field(default=None, max_length=2000)
    country_code: Optional[str] = Field(default=None, max_length=8)
    car_number: Optional[str] = Field(default=None, max_length=16)
    experience_level: Optional[str] = Field(default=None, max_length=64)
    preferred_classes: Optional[list[str]] = None
    social_links: Optional[dict[str, str]] = None
    achievements: Optional[list[AchievementItem]] = None
    discord_username: Optional[str] = Field(default=None, max_length=120)


class PrivacySettingsUpdateRequest(BaseModel):
    share_discord_with_members: Optional[bool] = None
    share_steam_with_members: Optional[bool] = None
    is_public: Optional[bool] = None
    show_country_publicly: Optional[bool] = None
    show_real_name_publicly: Optional[bool] = None
    show_stats_publicly: Optional[bool] = None
    profile_display_consent: Optional[bool] = None
    stats_display_consent: Optional[bool] = None


class TeamMembershipRequestCreate(BaseModel):
    team_name: str = Field(default="Sim Shepherds", min_length=2, max_length=120)
    requested_simulators: list[str] = Field(min_length=1, max_length=10)
    preferred_role: str = Field(default="Driver", min_length=2, max_length=80)
    motivation: str = Field(min_length=10, max_length=2000)


class EventRegistrationRequest(BaseModel):
    car_number: Optional[str] = Field(default=None, max_length=16)
    car_model: Optional[str] = Field(default=None, max_length=120)
    team_name: Optional[str] = Field(default=None, max_length=120)


class AccountDeleteRequest(BaseModel):
    confirm_phrase: str = Field(description="Must exactly match 'DELETE MY ACCOUNT'")


class AdminDriverReviewRequest(BaseModel):
    approval_status: Optional[str] = Field(
        default=None, pattern=r"^(pending|approved|changes_requested|rejected)$"
    )
    approval_notes: Optional[str] = Field(default=None, max_length=1000)
    is_public: Optional[bool] = None
    is_featured: Optional[bool] = None
    featured_order: Optional[int] = Field(default=None, ge=0)
    is_sim_shepherd: Optional[bool] = None
    sim_shepherd_role: Optional[str] = Field(default=None, max_length=80)


class AdminTeamRequestDecision(BaseModel):
    status: str = Field(pattern=r"^(approved|rejected)$")
    review_notes: str = Field(default="", max_length=1000)
    sim_shepherd_role: Optional[str] = Field(default=None, max_length=80)


class TeamMembershipRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    driver_id: str
    team_name: str
    requested_simulators_json: list[str]
    preferred_role: str
    motivation: str
    status: str
    review_notes: str
    reviewed_at: Optional[datetime]
    created_at: datetime


class DriverNotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    category: str
    title: str
    message: str
    link_href: str
    is_read: bool
    read_at: Optional[datetime]
    created_at: datetime


class DriverProfileSelfOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    racing_name: str
    real_name: Optional[str]
    show_real_name_publicly: bool
    bio: str
    country_code: str
    show_country_publicly: bool
    car_number: Optional[str]
    onboarding_status: str
    onboarding_step: int
    experience_level: str
    preferred_classes_json: list[str]
    social_links_json: dict[str, str]
    achievements_json: list[dict[str, Any]]
    is_public: bool
    show_stats_publicly: bool
    profile_display_consent: bool
    stats_display_consent: bool
    consent_recorded_at: Optional[datetime]
    approval_status: str
    approval_notes: str
    approved_at: Optional[datetime]
    is_featured: bool
    is_sim_shepherd: bool
    sim_shepherd_role: Optional[str]
    steam_id_64: Optional[str]
    steam_verified_at: Optional[datetime]
    steam_profile_url: Optional[str]
    steam_display_name: str
    steam_avatar_url: str
    steam_profile_imported_at: Optional[datetime]
    steam_import_source: str
    discord_user_id: Optional[str]
    discord_username: Optional[str]
    discord_linked_at: Optional[datetime]
    share_discord_with_members: bool
    share_steam_with_members: bool
    avatar_url: str
    approved_portrait_url: str
    created_at: datetime
    updated_at: datetime
