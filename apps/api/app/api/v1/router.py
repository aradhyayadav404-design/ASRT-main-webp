from fastapi import APIRouter

from app.api.v1 import (
    admin_content,
    admin_drivers,
    admin_platform,
    auth,
    cms,
    driver_delivery,
    driver_portal,
    email_system,
    health,
    integrations,
    marketplace,
    notifications,
    public,
    social,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(cms.router)
api_router.include_router(public.router)
api_router.include_router(marketplace.router)
api_router.include_router(email_system.router)
api_router.include_router(auth.router)
api_router.include_router(driver_portal.router)
api_router.include_router(social.router)
api_router.include_router(admin_drivers.router)
api_router.include_router(admin_platform.router)
api_router.include_router(admin_content.router)
api_router.include_router(integrations.router)
api_router.include_router(notifications.router)
api_router.include_router(driver_delivery.router)
