from __future__ import annotations

from fastapi import APIRouter

from app.api import auth, calls, dashboard, deadletters, interfaces, records, runs, sources, tasks

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(dashboard.router)
api_router.include_router(sources.router)
api_router.include_router(interfaces.router)
api_router.include_router(tasks.router)
api_router.include_router(runs.router)
api_router.include_router(deadletters.router)
api_router.include_router(calls.router)
api_router.include_router(records.router)
