"""Production without a database, as on Render until the Oracle deploy (AC35, R29, R46)."""

from support.api import api_client, csrf_headers
from support.settings import make_settings
from supportops.main import create_app


# AC35
async def test_the_app_runs_and_login_routes_are_unavailable() -> None:
    app = create_app(make_settings(app_env="production", database_url=None, app_database_url=None))
    credentials = {"tenant": "veloura", "email": "a@b.example", "password": "x"}
    async with app.router.lifespan_context(app), api_client(app) as client:
        health = await client.get("/health")
        headers = await csrf_headers(client)
        responses = {
            path: await client.post(path, headers=headers, json=body)
            for path, body in {
                "/demo/customer": None,
                "/demo/admin": None,
                "/auth/login": credentials,
            }.items()
        }

    assert (health.status_code, health.json()) == (200, {"status": "ok", "db": "not_configured"})
    for path, response in responses.items():
        assert response.status_code == 503, path
        assert response.json() == {"detail": "Service unavailable"}, path
