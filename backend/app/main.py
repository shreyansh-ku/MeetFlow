import asyncio
import logging
import os
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, AsyncIterator

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.meetings import router as meetings_router
from app.api.tasks import router as tasks_router
from app.api.trello import router as trello_router
from app.api.users import router as users_router
from app.api.workspaces import router as workspaces_router
from app.db.database import SQLiteDatabase, database_path_from_env
from app.security import (
    BodySizeLimitMiddleware,
    InMemoryRateLimiter,
    SecurityHeadersMiddleware,
    parse_allowed_origins,
    validate_production_deployment_config,
)
from app.services.auth_service import (
    bootstrap_first_admin,
    require_admin,
    require_user,
    validate_auth_startup_config,
)
from app.services.google_oauth_service import (
    log_google_oauth_startup_status,
    validate_google_startup_config,
)
from app.services.task_service import backfill_proposed_tasks
from app.services.reminder_service import backfill_task_reminders, reconcile_reminders
from app.api.reminders import router as reminders_router
from app.api.digests import router as digests_router
from app.api.decisions import router as decisions_router
from app.api.conflicts import router as conflicts_router
from app.api.people import router as people_router
from app.api.slack import router as slack_router
from app.services.decision_memory_service import backfill_decisions
from app.services.people_service import migrate_trello_member_ids_to_roster
from app.services.task_service import backfill_task_decision_links

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env")


class FrontendFallbackMiddleware:
    def __init__(self, app: Any, frontend_dist: Path, index_file: Path) -> None:
        self.app = app
        self.frontend_dist = frontend_dist.resolve()
        self.index_file = index_file.resolve()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_path = scope.get("path", "")
        if request_path == "/health" or request_path == "/api" or request_path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        fallback_to_spa = False

        async def capture_not_found(message: dict) -> None:
            nonlocal fallback_to_spa
            if message["type"] == "http.response.start":
                fallback_to_spa = message["status"] == 404
            if not fallback_to_spa:
                await send(message)

        await self.app(scope, receive, capture_not_found)
        if not fallback_to_spa:
            return

        candidate = (self.frontend_dist / request_path.lstrip("/")).resolve()
        try:
            candidate.relative_to(self.frontend_dist)
        except ValueError:
            candidate = self.index_file
        response = FileResponse(candidate if candidate.is_file() else self.index_file)
        await response(scope, receive, send)


def create_app(
    database_path: Path | None = None,
    frontend_dist_path: Path | None = None,
) -> FastAPI:
    session_secret = validate_auth_startup_config()
    validate_google_startup_config()
    validate_production_deployment_config()
    database = SQLiteDatabase(database_path or database_path_from_env(BACKEND_DIR))
    frontend_dist = frontend_dist_path or BACKEND_DIR.parent / "frontend" / "dist"
    index_file = frontend_dist / "index.html"
    serve_built_frontend = frontend_dist.is_dir() and index_file.is_file()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        log_google_oauth_startup_status()
        database.initialize()
        with closing(database.connect()) as conn:
            bootstrap_first_admin(conn)
            migrate_trello_member_ids_to_roster(conn)
            conn.commit()
            has_meetings = conn.execute(
                "SELECT EXISTS(SELECT 1 FROM meetings)"
            ).fetchone()[0]
        if (
            not has_meetings
            and (os.getenv("DEMO_SEED") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        ):
            from scripts.seed_demo import seed_demo_database

            seed_demo_database(database.path, allow_existing=True)
        backfill_proposed_tasks(database)
        backfill_decisions(database, application.state.decision_embedder)
        backfill_task_decision_links(database)
        backfill_task_reminders(database)
        reconcile_reminders(database, slack_service=application.state.slack_service)

        async def reminder_poller() -> None:
            while True:
                await asyncio.sleep(60)
                await asyncio.to_thread(
                    reconcile_reminders,
                    database,
                    None,
                    application.state.slack_service,
                )

        poller = asyncio.create_task(reminder_poller())
        try:
            yield
        finally:
            poller.cancel()
            try:
                await poller
            except asyncio.CancelledError:
                pass

    application = FastAPI(
        title="MeetFlow API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if serve_built_frontend else "/docs",
        redoc_url=None if serve_built_frontend else "/redoc",
        openapi_url=None if serve_built_frontend else "/openapi.json",
    )
    application.state.database = database
    application.state.analysis_service = None
    application.state.comparison_service = None
    application.state.trello_service = None
    application.state.trello_discovery_service = None
    application.state.decision_embedder = None
    application.state.conflict_classifier_factory = None
    application.state.slack_service = None
    application.state.google_oauth_client = None
    application.state.google_jwks_provider = None
    application.state.session_secret = session_secret
    application.state.rate_limiter = InMemoryRateLimiter.from_environment()

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger(__name__).error(
            "Unhandled server error on %s %s (%s)",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal error occurred."},
        )

    allowed_origins = parse_allowed_origins()
    # Starlette wraps middlewares in reverse order: security headers -> CORS -> SPA fallback -> body limit.
    application.add_middleware(BodySizeLimitMiddleware)
    if serve_built_frontend:
        application.add_middleware(
            FrontendFallbackMiddleware,
            frontend_dist=frontend_dist,
            index_file=index_file,
        )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=bool(allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Admin-Secret", "X-CSRF-Token", "X-Workspace-Id"],
    )
    application.add_middleware(SecurityHeadersMiddleware)
    user_guard = [Depends(require_user)]
    admin_guard = [Depends(require_admin)]
    application.include_router(auth_router, prefix="/api")
    application.include_router(workspaces_router, prefix="/api", dependencies=user_guard)
    application.include_router(users_router, prefix="/api", dependencies=admin_guard)
    application.include_router(admin_router, prefix="/api", dependencies=admin_guard)
    application.include_router(meetings_router, prefix="/api", dependencies=user_guard)
    application.include_router(tasks_router, prefix="/api", dependencies=user_guard)
    application.include_router(trello_router, prefix="/api", dependencies=user_guard)
    application.include_router(reminders_router, prefix="/api", dependencies=user_guard)
    application.include_router(digests_router, prefix="/api", dependencies=user_guard)
    application.include_router(decisions_router, prefix="/api", dependencies=user_guard)
    application.include_router(conflicts_router, prefix="/api", dependencies=user_guard)
    application.include_router(people_router, dependencies=user_guard)
    application.include_router(slack_router, prefix="/api", dependencies=user_guard)

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()
