import os
from pathlib import Path
import pytest

TEST_DB = Path(__file__).parent / f"test_asrt_{os.getpid()}.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB.as_posix()}"
os.environ["DATABASE_URL_SYNC"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["ASRT_ENV"] = "test"

from app.core.database import AsyncSessionLocal, engine  # noqa: E402
from app.core.middleware import rate_limiter  # noqa: E402
from app.models import Base  # noqa: E402
from app.services.seed import ensure_structural_seed  # noqa: E402


@pytest.fixture(autouse=True)
def reset_rate_limiter_per_test():
    rate_limiter.clear()
    yield
    rate_limiter.clear()


@pytest.fixture(scope="session", autouse=True)
async def setup_test_database():
    if TEST_DB.exists():
        TEST_DB.unlink()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as session:
        await ensure_structural_seed(session)
    yield
    await engine.dispose()
    if TEST_DB.exists():
        TEST_DB.unlink()
