"""Production without a database, as on Render until the Oracle deploy (AC35, R29, R46)."""

import time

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


# AC19 (R16): without a database the worker is never built, and /health answers at once
async def test_without_a_database_the_worker_is_never_built() -> None:
    built: list[object] = []

    def factory(engine: object) -> object:
        built.append(engine)
        raise AssertionError("the worker factory ran without a database")

    settings = make_settings(
        app_env="production", database_url=None, app_database_url=None, worker_in_process=True
    )
    app = create_app(settings, worker_factory=factory)  # type: ignore[arg-type]
    started = time.perf_counter()
    async with app.router.lifespan_context(app), api_client(app) as client:
        health = await client.get("/health")

    assert health.status_code == 200
    assert time.perf_counter() - started < 5
    assert built == []
    assert app.state.worker is None
