from httpx import AsyncClient


async def test_healthz(client: AsyncClient) -> None:
    response = await client.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_checks_database(client: AsyncClient) -> None:
    response = await client.get("/api/readyz")
    assert response.status_code == 200
