from collections.abc import AsyncGenerator
import hashlib
from pathlib import Path
import sys
import numpy as np
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sse_starlette.sse import AppStatus

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.core.database import Base, get_db, get_session_factory
from backend.api.chat import get_claim_reviewer
from backend.ingestion.service import IngestionService
from backend.main import create_app
from backend.retrieval.embedder import BaseEmbedder
from backend.retrieval.hybrid_index import tokenize_code
import backend.models  # noqa: F401


class TestTokenEmbedder(BaseEmbedder):
    def encode_documents(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), 2048), dtype=np.float32)
        for vector, text in zip(vectors, texts):
            for token in set(tokenize_code(text)):
                digest = hashlib.blake2s(token.encode(), digest_size=4).digest()
                vector[int.from_bytes(digest, "big") % len(vector)] = 1
        return vectors


@pytest.fixture
def offline_embedder() -> BaseEmbedder:
    return TestTokenEmbedder()


@pytest_asyncio.fixture
async def db_session_factory(tmp_path: Path) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    db_file = tmp_path / "test_codeatlas.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_session_factory: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession, None]:
    async with db_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def demo_repository(db_session):
    path = ROOT_DIR / "demo-repositories" / "sample-fastapi-app"
    return await IngestionService().ingest_local_repository(db_session, path)


@pytest_asyncio.fixture
async def api_client(db_session_factory: async_sessionmaker[AsyncSession], monkeypatch) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setattr(AppStatus, "should_exit_event", None)
    app = create_app()

    async def approve_test_claims(llm, question, claims, topic):
        return {claim["id"] for claim in claims}

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: db_session_factory
    app.dependency_overrides[get_claim_reviewer] = lambda: approve_test_claims

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
