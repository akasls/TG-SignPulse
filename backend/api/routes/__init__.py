from fastapi import APIRouter

from backend.api.routes import (
    accounts,
    agent,
    alpha,
    auth,
    config,
    events,
    hygiene,
    logs,
    loot,
    proxies,
    scripts,
    sign_tasks_v2,
    tasks,
    user,
    web_chat,
    workflows,
)

router = APIRouter()
router.include_router(auth.router, prefix="/auth", tags=["auth"])
router.include_router(user.router, prefix="/user", tags=["user"])
router.include_router(accounts.router, prefix="/accounts", tags=["accounts"])
router.include_router(tasks.router, prefix="/tasks", tags=["tasks"])
router.include_router(sign_tasks_v2.router, prefix="/sign-tasks", tags=["sign-tasks"])
router.include_router(workflows.router, prefix="/workflows", tags=["workflows"])
router.include_router(web_chat.router, prefix="/web-chat", tags=["web-chat"])
router.include_router(logs.router, prefix="/logs", tags=["logs"])
router.include_router(loot.router, prefix="/loot", tags=["loot"])
router.include_router(alpha.router, prefix="/alpha", tags=["alpha"])
router.include_router(hygiene.router, prefix="/hygiene", tags=["hygiene"])
router.include_router(proxies.router, prefix="/proxies", tags=["proxies"])
router.include_router(scripts.router, prefix="/scripts", tags=["scripts"])
router.include_router(config.router, prefix="/config", tags=["config"])
router.include_router(events.workflow_router, prefix="/events", tags=["events"])
router.include_router(agent.router, prefix="/agent", tags=["agent"])
