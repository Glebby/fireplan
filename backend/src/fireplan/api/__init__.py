from fastapi import APIRouter

from fireplan.api import (
    accounts,
    auth,
    corporate_actions,
    health,
    household,
    imports,
    instruments,
    jobs,
    ledger,
    me,
    people,
    planner,
    providers,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(household.router)
api_router.include_router(people.router)
api_router.include_router(providers.router)
api_router.include_router(accounts.router)
api_router.include_router(instruments.router)
api_router.include_router(corporate_actions.router)
api_router.include_router(ledger.router)
api_router.include_router(imports.router)
api_router.include_router(jobs.router)
api_router.include_router(planner.router)
