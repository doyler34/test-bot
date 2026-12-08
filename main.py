"""OYB Discord bot: match alerts, live boards, ranks, stats and the rest for the
OYB Reforger servers. Settings come from .env and servers.local.json; see
README.md and docs/NOTIFICATIONS.md."""

from __future__ import annotations

import asyncio
import logging

from bot.config import ConfigError, setup_logging

logger = logging.getLogger("reforger.main")


async def run() -> None:
    from dotenv import load_dotenv
    load_dotenv()
    from bot.config import check_settings
    check_settings(logger)
    from bot.notification_config import load_notification_config
    from bot.discord.server_notifications import run_notifications
    await run_notifications(load_notification_config())


def main() -> None:
    setup_logging()
    try:
        asyncio.run(run())
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        raise SystemExit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
