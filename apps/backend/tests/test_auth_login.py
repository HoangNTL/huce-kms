from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from api.core.exceptions import UnauthorizedException
from api.main import app
from api.v1.routes.auth import get_auth_service


@pytest.fixture(autouse=True)
def clear_dependency_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_invalid_login_returns_401_and_audits_error_code(monkeypatch) -> None:
    service = AsyncMock()
    service.login.side_effect = UnauthorizedException("Invalid credentials.")
    app.dependency_overrides[get_auth_service] = lambda: service
    audit_log = AsyncMock()
    monkeypatch.setattr("api.v1.routes.auth.write_audit_log", audit_log)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={"username": "testuser", "password": "wrong-password"},
        )

    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"
    assert audit_log.await_args.kwargs["extra"] == {"reason": "UNAUTHORIZED"}
