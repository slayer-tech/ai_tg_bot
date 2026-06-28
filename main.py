import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from aiogram.types import MenuButtonWebApp, WebAppInfo

from app.admin_bot.bot import create_admin_bot
from app.api.app import create_api_app
from app.config import get_settings
from app.database import create_tables, get_session_factory, init_db
from app.scheduler import SchedulerService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


async def _set_webapp_menu_button(bot, mini_app_url: str) -> None:
    if not mini_app_url:
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Открыть", web_app=WebAppInfo(url=mini_app_url)),
        )
        logger.info("Menu WebApp button set: %s", mini_app_url)
    except Exception as exc:
        logger.warning("Could not set menu button: %s", exc)


async def main() -> None:
    settings = get_settings()
    Path("uploads").mkdir(exist_ok=True)

    init_db(settings)
    await create_tables()

    bot, dp = create_admin_bot(settings)
    scheduler = SchedulerService(get_session_factory(), bot, settings)
    scheduler.start()

    await _set_webapp_menu_button(bot, settings.mini_app_url)

    api_app = create_api_app(settings, bot=bot, scheduler=scheduler)
    config = uvicorn.Config(
        api_app,
        host=settings.api_host,
        port=settings.api_port,
        log_level="info",
        loop="asyncio",
    )
    server = uvicorn.Server(config)

    logger.info(
        "Starting admin bot + API on %s:%s (PostgreSQL: %s)",
        settings.api_host,
        settings.api_port,
        settings.database_url.split("@")[-1],
    )

    async def run_polling():
        try:
            await dp.start_polling(bot)
        finally:
            scheduler.shutdown()
            await bot.session.close()

    async def run_api():
        await server.serve()

    await asyncio.gather(run_polling(), run_api())


if __name__ == "__main__":
    asyncio.run(main())
