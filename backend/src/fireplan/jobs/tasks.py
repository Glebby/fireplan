"""Background tasks. Implementations are plain async functions taking `JobServices`, so tests
(and the inline queue) can run them without a worker; the Procrastinate wrappers are thin."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import procrastinate
from sqlalchemy import select

from fireplan.jobs.ibkr_sync import sync_provider
from fireplan.jobs.services import JobServices, recorded_run
from fireplan.models import Household, ProviderIntegration
from fireplan.portfolio.flex import FlexError
from fireplan.portfolio.market_data import update_fx, update_prices
from fireplan.portfolio.service import recompute_daily_valuations
from fireplan.repositories.portfolio import ProvidersRepository

# --- implementations ----------------------------------------------------------------------


async def run_fx(services: JobServices) -> None:
    async with recorded_run(services, "fx", None) as run, services.sessionmaker() as db:
        run.stats = await update_fx(db, services.http, services.today())
        await db.commit()


async def run_prices(services: JobServices, household_id: uuid.UUID) -> None:
    key = services.settings.eodhd_api_key
    async with recorded_run(services, "prices", household_id) as run:
        async with services.sessionmaker() as db:
            result = await update_prices(
                db,
                services.http,
                household_id,
                services.today(),
                eodhd_api_key=key.get_secret_value() if key else None,
            )
            await db.commit()
        run.stats = result.stats()
        if result.errors:
            extra = f" (+{len(result.errors) - 1} more)" if len(result.errors) > 1 else ""
            run.fail(result.errors[0] + extra)


async def run_revalue(services: JobServices, household_id: uuid.UUID) -> None:
    async with recorded_run(services, "revalue", household_id) as run:
        async with services.sessionmaker() as db:
            run.stats = await recompute_daily_valuations(db, household_id, services.today())
            await db.commit()


async def run_refresh(services: JobServices, household_id: uuid.UUID) -> None:
    """FX + prices + revaluation for one household (the "Refresh now" button). Failures are
    recorded in job_runs; revaluation still runs with whatever data there is."""
    try:
        await run_fx(services)
    except Exception:  # noqa: S110
        pass
    try:
        await run_prices(services, household_id)
    except Exception:  # noqa: S110
        pass
    await run_revalue(services, household_id)


async def run_daily(services: JobServices) -> None:
    async with services.sessionmaker() as db:
        households = list(await db.scalars(select(Household.id)))
    try:
        await run_fx(services)
    except Exception:  # noqa: S110 - recorded in job_runs
        pass
    for household_id in households:
        # Before prices and revaluation, so they include what the sync committed.
        async with services.sessionmaker() as db:
            providers = await ProvidersRepository(db, household_id).with_credentials(
                ProviderIntegration.IBKR
            )
        for provider_id in providers:
            try:
                await run_ibkr_sync(services, household_id, provider_id)
            except Exception:  # noqa: S110 - recorded in job_runs
                pass
        try:
            await run_prices(services, household_id)
        except Exception:  # noqa: S110 - recorded in job_runs
            pass
        await run_revalue(services, household_id)


async def run_ibkr_sync(
    services: JobServices, household_id: uuid.UUID, provider_id: uuid.UUID
) -> bool:
    """Syncs one IBKR provider's Flex Query. True when it added transactions."""
    async with recorded_run(services, "ibkr_sync", household_id) as run:
        try:
            result = await sync_provider(services, household_id, provider_id)
        except FlexError as exc:
            run.fail(str(exc))
            return False
        run.stats = result.stats
        if result.errors:
            extra = f" (+{len(result.errors) - 1} more)" if len(result.errors) > 1 else ""
            run.fail(result.errors[0] + extra)
    return result.stats["transactions"] > 0


async def run_sync_now(
    services: JobServices, household_id: uuid.UUID, provider_id: uuid.UUID
) -> None:
    """ "Sync now": the sync, then (if it added transactions) FX, prices and revaluation."""
    if await run_ibkr_sync(services, household_id, provider_id):
        await run_refresh(services, household_id)


HOUSEHOLD_TASKS: dict[str, Callable[[JobServices, uuid.UUID], Awaitable[None]]] = {
    "prices": run_prices,
    "revalue": run_revalue,
    "refresh": run_refresh,
}
GLOBAL_TASKS: dict[str, Callable[[JobServices], Awaitable[None]]] = {
    "fx": run_fx,
    "daily": run_daily,
}


async def run_task(services: JobServices, task: str, **kwargs: Any) -> None:
    if task == "ibkr_sync":
        await run_sync_now(
            services, uuid.UUID(kwargs["household_id"]), uuid.UUID(kwargs["provider_id"])
        )
    elif task in HOUSEHOLD_TASKS:
        await HOUSEHOLD_TASKS[task](services, uuid.UUID(kwargs["household_id"]))
    else:
        await GLOBAL_TASKS[task](services)


# --- Procrastinate wrappers ---------------------------------------------------------------

blueprint = procrastinate.Blueprint()


def _services(context: procrastinate.JobContext) -> JobServices:
    services: JobServices = context.additional_context["services"]
    return services


@blueprint.task(name="revalue", pass_context=True)
async def revalue(context: procrastinate.JobContext, household_id: str) -> None:
    await run_revalue(_services(context), uuid.UUID(household_id))


@blueprint.task(name="prices", pass_context=True)
async def prices(context: procrastinate.JobContext, household_id: str) -> None:
    await run_prices(_services(context), uuid.UUID(household_id))


@blueprint.task(name="refresh", pass_context=True)
async def refresh(context: procrastinate.JobContext, household_id: str) -> None:
    await run_refresh(_services(context), uuid.UUID(household_id))


@blueprint.task(name="fx", pass_context=True)
async def fx(context: procrastinate.JobContext) -> None:
    await run_fx(_services(context))


@blueprint.task(name="ibkr_sync", pass_context=True)
async def ibkr_sync(context: procrastinate.JobContext, household_id: str, provider_id: str) -> None:
    await run_sync_now(_services(context), uuid.UUID(household_id), uuid.UUID(provider_id))


@blueprint.task(name="daily", pass_context=True)
async def daily(context: procrastinate.JobContext, timestamp: int | None = None) -> None:
    await run_daily(_services(context))
