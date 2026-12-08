from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.tests.auth_helpers import authenticated_client


@pytest.fixture(autouse=True)
def _isolate_auth_env(monkeypatch):
    for var in (
        "ENVIRONMENT",
        "APP_ENV",
        "AUTH_DISABLED",
        "SESSION_SECRET",
        "BOOTSTRAP_ADMIN_EMAIL",
        "BOOTSTRAP_ADMIN_PASSWORD",
        "BOOTSTRAP_ADMIN_NAME",
        "ALLOW_PASSWORD_LOGIN",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "GOOGLE_ALLOWED_DOMAIN",
        "ALLOWED_EMAILS",
        "ADMIN_SECRET",
        "FRONTEND_URL",
        "MEETFLOW_PUBLIC_URL",
        "ALLOWED_ORIGINS",
        "DATABASE_PATH",
        "DATABASE_URL",
        "BACKUP_PATH",
        "DEMO_SEED",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def make_authenticated_client():
    return authenticated_client


@pytest.fixture
def app_factory(tmp_path: Path):
    def _factory(name: str = "test.db"):
        return create_app(tmp_path / name)

    return _factory


@pytest.fixture
def admin_client(app_factory):
    app = app_factory()
    with authenticated_client(app, role="admin") as client:
        yield client


@pytest.fixture
def member_client(app_factory):
    app = app_factory()
    with authenticated_client(app, role="member") as client:
        yield client


@pytest.fixture
def unauthenticated_client(app_factory):
    app = app_factory()
    with TestClient(app) as client:
        yield client
