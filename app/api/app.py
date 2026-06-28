"""FastAPI application factory."""

from __future__ import annotations

from aiogram import Bot
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router
from app.config import Settings


def create_api_app(settings: Settings, *, bot: Bot, scheduler=None) -> FastAPI:
    app = FastAPI(title="AI TG Bot API", version="1.0.0")
    app.state.bot = bot
    app.state.scheduler = scheduler
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health():
        return {"ok": True}

    app.include_router(api_router, prefix="/api")
    return app
