from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_healthz(client: AsyncClient) -> None:
    response = await client.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_checks_database(client: AsyncClient) -> None:
    response = await client.get("/api/readyz")
    assert response.status_code == 200


async def test_readyz_fails_when_the_schema_is_behind(
    client: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    async with db() as session:
        head = await session.scalar(text("SELECT version_num FROM alembic_version"))
        await session.execute(text("UPDATE alembic_version SET version_num = '0001'"))
        await session.commit()
    try:
        response = await client.get("/api/readyz")
        assert response.status_code == 503
        assert "schema is at 0001" in response.json()["detail"]
        assert "fireplan migrate" in response.json()["detail"]
    finally:
        async with db() as session:
            await session.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": head})
            await session.commit()
