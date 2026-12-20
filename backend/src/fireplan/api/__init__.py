from fastapi import APIRouter

from fireplan.api import auth, health, household, me, people

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(household.router)
api_router.include_router(people.router)
