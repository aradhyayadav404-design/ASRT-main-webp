from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.cms import SitePage


class BrandSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organization_name: str
    full_name: str
    tagline: str
    background_color: str
    surface_color: str
    surface_elevated_color: str
    accent_color: str
    accent_hover_color: str
    text_color: str
    muted_text_color: str
    heading_font: str
    body_font: str
    mono_font: str
    logo_url: str = ""
    discord_invite_url: str
    pit_shop_public_enabled: bool = True
    copyright_text: str = ""
    social_links_json: list[dict[str, Any]]
    public_contact_json: dict[str, Any]
    updated_at: datetime


class BrandSettingsUpdate(BaseModel):
    organization_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    tagline: Optional[str] = Field(default=None, max_length=255)
    background_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    surface_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    surface_elevated_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    accent_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    accent_hover_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    text_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    muted_text_color: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    heading_font: Optional[str] = Field(default=None, max_length=100)
    body_font: Optional[str] = Field(default=None, max_length=100)
    mono_font: Optional[str] = Field(default=None, max_length=100)
    logo_url: Optional[str] = Field(default=None, max_length=512)
    discord_invite_url: Optional[str] = Field(default=None, max_length=512)
    pit_shop_public_enabled: Optional[bool] = None
    copyright_text: Optional[str] = Field(default=None, max_length=255)
    social_links_json: Optional[list[dict[str, Any]]] = None
    public_contact_json: Optional[dict[str, Any]] = None


class NavigationItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    location: str
    label: str
    href: str
    sort_order: int
    is_visible: bool
    open_in_new_tab: bool


class NavigationItemInput(BaseModel):
    location: str = Field(default="header", pattern=r"^(header|footer_primary|footer_community)$")
    label: str = Field(min_length=1, max_length=80)
    href: str = Field(min_length=1, max_length=255)
    sort_order: int = Field(default=0, ge=0)
    is_visible: bool = True
    open_in_new_tab: bool = False


class PageSectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    section_key: str
    section_type: str
    title: str
    sort_order: int
    is_visible: bool
    content_json: dict[str, Any]
    style_json: dict[str, Any]
    animation_json: dict[str, Any]
    responsive_json: dict[str, Any]


class PageSectionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    sort_order: Optional[int] = Field(default=None, ge=0)
    is_visible: Optional[bool] = None
    content_json: Optional[dict[str, Any]] = None
    style_json: Optional[dict[str, Any]] = None
    animation_json: Optional[dict[str, Any]] = None
    responsive_json: Optional[dict[str, Any]] = None


class SectionOrderItem(BaseModel):
    section_id: str
    sort_order: int = Field(ge=0)


class PageSectionReorderRequest(BaseModel):
    items: list[SectionOrderItem] = Field(min_length=1)


class SitePageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    title: str
    meta_description: str
    status: str
    published_at: Optional[datetime]
    sections: list[PageSectionOut]

    @classmethod
    def from_public_page(cls, page: SitePage) -> "SitePageOut":
        public_page = cls.model_validate(page)
        for section in public_page.sections:
            if section.section_type == "cinematic_hero":
                section.content_json = {
                    key: value for key, value in section.content_json.items()
                    if key not in {"banner_draft", "banner_previous_published"}
                }
        return public_page


class SiteConfigOut(BaseModel):
    brand: BrandSettingsOut
    navigation: list[NavigationItemOut]
