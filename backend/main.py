from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.architecture import router as architecture_router
from backend.api.chat import router as chat_router
from backend.api.evaluation import router as evaluation_router
from backend.api.history import router as history_router
from backend.api.impact import router as impact_router
from backend.api.repositories import router as repositories_router
from backend.api.runtime import router as runtime_router
from backend.api.search import router as search_router
from backend.api.workspace import router as workspace_router
from backend.core.config import get_settings
from backend.core.http import ApiOperationsMiddleware, install_error_handlers


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="CodeAtlas API",
        version="0.1.0",
        description="Temporal Codebase Intelligence Platform",
    )
    install_error_handlers(app)
    app.add_middleware(ApiOperationsMiddleware, limit=settings.api_requests_per_minute,
                       max_clients=settings.api_rate_limit_clients)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    app.include_router(repositories_router)
    app.include_router(impact_router)
    app.include_router(search_router)
    app.include_router(chat_router)
    app.include_router(history_router)
    app.include_router(architecture_router)
    app.include_router(runtime_router)
    app.include_router(workspace_router)
    app.include_router(evaluation_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
