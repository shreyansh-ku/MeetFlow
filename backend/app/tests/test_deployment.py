from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.mark.parametrize(
    "missing_name",
    (
        "SESSION_SECRET",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "ALLOWED_ORIGINS",
        "FRONTEND_URL",
    ),
)
def test_production_startup_requires_deployment_configuration(
    tmp_path: Path,
    monkeypatch,
    missing_name: str,
) -> None:
    values = {
        "ENVIRONMENT": "production",
        "SESSION_SECRET": "production-session-secret-at-least-32-chars",
        "GOOGLE_CLIENT_ID": "google-client-id",
        "GOOGLE_CLIENT_SECRET": "google-client-secret",
        "GOOGLE_REDIRECT_URI": "https://meetflow.example/api/auth/google/callback",
        "ALLOWED_ORIGINS": "https://meetflow.example",
        "FRONTEND_URL": "https://meetflow.example",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing_name)

    with pytest.raises(RuntimeError, match=missing_name):
        create_app(tmp_path / f"missing-{missing_name}.db")


def test_database_path_environment_creates_parent_directory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    database_path = tmp_path / "persistent" / "data" / "meetflow.db"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))

    app = create_app()
    with TestClient(app):
        assert app.state.database.path == database_path.resolve()
        assert database_path.is_file()


def test_static_frontend_serving_spa_fallback_and_api_routes(
    tmp_path: Path,
) -> None:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    index = "<!doctype html><html><body>MeetFlow test app</body></html>"
    (dist / "index.html").write_text(index, encoding="utf-8")
    (assets / "app.js").write_text("window.meetflow = true;", encoding="utf-8")
    app = create_app(tmp_path / "static.db", frontend_dist_path=dist)

    with TestClient(app) as client:
        root = client.get("/")
        asset = client.get("/assets/app.js")
        spa_route = client.get("/meetings/meeting-123")
        docs_route = client.get("/docs")
        health = client.get("/health")
        protected_api = client.get("/api/meetings")
        missing_api = client.get("/api/not-a-route")

    assert root.status_code == 200 and "MeetFlow test app" in root.text
    assert asset.status_code == 200 and "window.meetflow" in asset.text
    assert spa_route.status_code == 200 and "MeetFlow test app" in spa_route.text
    assert docs_route.status_code == 200 and "MeetFlow test app" in docs_route.text
    assert root.headers["x-content-type-options"] == "nosniff"
    assert health.json() == {"status": "ok"}
    assert protected_api.status_code == 401
    assert missing_api.status_code == 404
    assert missing_api.json() == {"detail": "Not Found"}


def test_spa_fallback_is_disabled_without_dist_directory(tmp_path: Path) -> None:
    app = create_app(
        tmp_path / "no-static.db",
        frontend_dist_path=tmp_path / "missing-dist",
    )
    with TestClient(app) as client:
        response = client.get("/an-unknown-page")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
