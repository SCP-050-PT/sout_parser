# bot/main.py
"""
Точка входа для Telegram бота парсера СОУТ (победителей по ОКПД2 71.20.19.130).
Версия: Гибкий автопарсинг — 4 минуты пауза после завершения парсинга.
Прокси для Telegram через туннель на Timeweb.
"""

import asyncio
import signal
import sys
from pathlib import Path
from datetime import datetime, timedelta
from loguru import logger
from typing import Optional, Any

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)
from telegram.request import HTTPXRequest

# Добавляем корень проекта в путь
current_file = Path(__file__).resolve()
project_root = current_file.parent.parent
sys.path.insert(0, str(project_root))

from config import settings, user_db
from bot.handlers import start, handle_text, error_handler
from bot.keyboards import get_main_menu


# ============================================================================
# НАСТРОЙКА ЛОГИРОВАНИЯ
# ============================================================================


def setup_logging():
    """Настраивает логирование с ротацией"""
    Path("logs").mkdir(exist_ok=True)
    logger.remove()

    logger.add(
        sys.stdout,
        level="INFO",
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <level>{message}</level>",
    )

    logger.add(
        "logs/bot.log",
        rotation="10 MB",
        retention="7 days",
        compression="zip",
        level=settings.log_level,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {module}:{function}:{line} | {message}",
        backtrace=True,
        diagnose=True,
    )
    logger.info("Логирование настроено")


# ============================================================================
# ГЛОБАЛЬНЫЕ НАСТРОЙКИ
# ============================================================================

PAUSE_AFTER_PARSING = 240
CHECK_INTERVAL = 30

# ============================================================================
# ГЛОБАЛЬНОЕ СОСТОЯНИЕ
# ============================================================================

_parse_task: Optional[asyncio.Task] = None
_last_successful_run: Optional[datetime] = None
_parse_start_time: Optional[datetime] = None
_parse_lock = asyncio.Lock()


# ============================================================================
# ХУКИ ЖИЗНЕННОГО ЦИКЛА
# ============================================================================


async def post_init(application: Application):
    """После инициализации бота"""
    logger.info("Бот инициализирован")

    # 1. Инициализация Яндекс.Диска
    yandex = None
    try:
        from services.yandex_disk import get_yandex_service

        yandex = get_yandex_service()
        space = await yandex.get_free_space()
        if "free_gb" in space:
            logger.info(f"Яндекс.Диск: {space['free_gb']:.2f} ГБ свободно")
    except Exception as e:
        logger.warning(f"Яндекс.Диск: {e}")

    # 2. Инициализация UserManager
    try:
        from src.sout_parser import SoutParser
        from bot.user_manager import init_user_manager, get_user_manager

        init_user_manager(SoutParser, yandex)
        logger.info("UserManager инициализирован")

        # Запускаем процессор моментальных уведомлений о победителях
        manager = get_user_manager()
        if manager:
            await manager.start_notification_processor(application.bot)
            logger.info("Процессор уведомлений СОУТ запущен")

    except Exception as e:
        logger.error(f"Ошибка инициализации UserManager: {e}", exc_info=True)

    # 3. Уведомление админа
    try:
        await application.bot.send_message(
            chat_id=int(settings.admin_chat_id),
            text=(
                "🤖 <b>Бот парсера СОУТ запущен</b>\n\n"
                f"✅ Режим: Гибкий автопарсинг\n"
                f"⏱ Пауза после парсинга: {PAUSE_AFTER_PARSING // 60} мин\n"
                f"🔍 Проверка каждые: {CHECK_INTERVAL} сек\n"
                f"🌐 Прокси Telegram: {settings.telegram_proxy_url}\n"
                f"👥 Активных: {len(user_db.get_active_users() or [])}\n"
                f"⏳ Ожидают: {len(user_db.get_pending_users() or [])}"
            ),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.error(f"Не удалось уведомить админа: {e}")

    # 4. Запуск автоматического парсинга
    if application.job_queue:
        application.job_queue.run_repeating(
            auto_parse_job_with_flexible_interval, interval=CHECK_INTERVAL, first=10
        )
        logger.info(
            f"Автопарсинг: {PAUSE_AFTER_PARSING//60} мин паузы, "
            f"проверка каждые {CHECK_INTERVAL}с"
        )
    else:
        logger.error("JobQueue не доступен!")


async def auto_parse_job_with_flexible_interval(context: ContextTypes.DEFAULT_TYPE):
    """
    Гибкий автопарсинг: запуск → парсинг → 4 минуты пауза → следующий.
    """
    global _parse_task, _last_successful_run, _parse_start_time

    from bot.user_manager import get_user_manager

    manager = get_user_manager()
    if not manager:
        logger.error("[AUTO] UserManager не инициализирован!")
        return

    if _parse_lock.locked():
        logger.debug("[AUTO] Парсинг уже выполняется, пропускаем")
        return

    if _last_successful_run:
        elapsed = (datetime.now() - _last_successful_run).total_seconds()
        if elapsed < PAUSE_AFTER_PARSING:
            remaining = PAUSE_AFTER_PARSING - elapsed
            logger.debug(
                f"[AUTO] Пауза после парсинга: {int(remaining)//60}м {int(remaining)%60:02d}с осталось"
            )
            return

    async with _parse_lock:
        if _parse_task and not _parse_task.done():
            logger.info("[AUTO] Парсинг уже выполняется, ждём...")
            return

        _parse_start_time = datetime.now()
        logger.info("[AUTO] Запуск парсинга СОУТ...")

        async def run_parsing():
            try:
                return await manager.run_for_all_active(context.bot)
            except asyncio.CancelledError:
                logger.warning("[AUTO] Парсинг был отменён")
                raise
            except Exception as e:
                logger.error(f"[AUTO] Ошибка в run_parsing: {e}")
                raise

        _parse_task = asyncio.create_task(run_parsing())

        try:
            result = await _parse_task

            _last_successful_run = datetime.now()

            duration = (_last_successful_run - _parse_start_time).total_seconds()
            duration_min = duration / 60

            total_found = result.get("total_found", 0)
            processed = result.get("processed", 0)
            today_count = result.get("today_count", 0)

            logger.info(
                f"[AUTO] Парсинг СОУТ завершён за {duration_min:.1f} мин. "
                f"Обработано: {processed}, найдено: {total_found}, сегодня: {today_count}. "
                f"Следующий через {PAUSE_AFTER_PARSING//60} мин"
            )

            if total_found > 0:
                await _send_results_notification(context, result, duration)

        except asyncio.CancelledError:
            logger.warning("[AUTO] Задача парсинга была отменена")

        except Exception as e:
            logger.error(f"[AUTO] Критическая ошибка: {e}", exc_info=True)
            _last_successful_run = datetime.now()

        finally:
            _parse_task = None


async def _send_results_notification(
    context: ContextTypes.DEFAULT_TYPE, result: dict, duration: float
):
    """Отправляет итоговое уведомление всем активным пользователям"""
    try:
        total_found = result.get("total_found", 0)
        today_count = result.get("today_count", 0)
        processed = result.get("processed", 0)
        yandex_url = result.get("public_url")

        message_text = (
            f"🏆 <b>Автонайдено победителей СОУТ:</b> {total_found}\n"
            f"📊 Обработано контрактов: {processed}\n"
            f"⏱ Длительность: {int(duration)}с ({int(duration//60)} мин)"
        )

        if yandex_url:
            message_text += f"\n\n📁 <b>Отчёт на Яндекс.Диске:</b>\n🔗 {yandex_url}"

        users = user_db.get_active_users()
        admin_id = int(settings.admin_chat_id)

        sent_count = 0

        try:
            await context.bot.send_message(
                chat_id=admin_id,
                text=message_text,
                parse_mode="HTML",
                disable_web_page_preview=False,
            )
            sent_count += 1
            logger.info(f"Итоговое уведомление отправлено админу {admin_id}")
        except Exception as e:
            logger.error(f"Ошибка отправки админу: {e}")

        for user in users:
            chat_id = user.get("chat_id")
            if not chat_id or chat_id == admin_id:
                continue

            try:
                user_data = user_db.get_user(chat_id)
                if not user_data:
                    continue

                import json

                settings_json = user_data.get("settings_json", "{}")
                user_settings = json.loads(settings_json) if settings_json else {}

                if not user_settings.get("notifications_enabled", True):
                    logger.debug(f"Уведомления отключены для {chat_id}")
                    continue

                await context.bot.send_message(
                    chat_id=chat_id,
                    text=message_text,
                    parse_mode="HTML",
                    disable_web_page_preview=False,
                )
                sent_count += 1
                logger.info(f"Итоговое уведомление отправлено {chat_id}")
            except Exception as e:
                logger.error(f"Ошибка отправки пользователю {chat_id}: {e}")

        logger.info(f"Итоговое уведомление разослано: {sent_count} получателей")

    except Exception as e:
        logger.error(f"Ошибка отправки отчёта: {e}")


async def post_shutdown(application: Application):
    """При остановке бота"""
    logger.info("Бот остановлен")

    # Останавливаем процессор уведомлений
    try:
        from bot.user_manager import get_user_manager

        manager = get_user_manager()
        if manager:
            manager.stop_notification_processor()
            logger.info("Процессор уведомлений остановлен")
    except Exception as e:
        logger.warning(f"Ошибка остановки процессора: {e}")

    global _parse_task
    if _parse_task and not _parse_task.done():
        _parse_task.cancel()
        try:
            await _parse_task
        except asyncio.CancelledError:
            pass

    try:
        await application.bot.send_message(
            chat_id=int(settings.admin_chat_id),
            text="🛑 <b>Бот парсера СОУТ остановлен</b>",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.error(f"Не удалось уведомить об остановке: {e}")


# ============================================================================
# ГЛОБАЛЬНОЕ УПРАВЛЕНИЕ
# ============================================================================

_app: Optional[Application] = None
_shutdown_event = asyncio.Event()


async def stop_bot():
    """Корректная остановка"""
    global _app
    if _app:
        logger.info("Остановка polling...")
        await _app.stop()
        logger.info("Polling остановлен")
    _shutdown_event.set()


def signal_handler(signum: int, frame: Any):
    """Обработчик сигналов"""
    logger.info(f"Получен сигнал {signum}, завершаю работу...")

    try:
        loop = asyncio.get_running_loop()
        if loop.is_running():
            asyncio.create_task(stop_bot())
        else:
            loop = asyncio.get_event_loop()
            asyncio.run_coroutine_threadsafe(stop_bot(), loop)
    except RuntimeError:
        logger.warning("Нет running event loop, принудительный выход")
        sys.exit(0)


# ============================================================================
# ТОЧКА ВХОДА
# ============================================================================


def main():
    """Точка входа"""
    global _app

    setup_logging()
    logger.info("Запуск Telegram бота парсера СОУТ...")
    logger.info(f"Admin chat_id: {settings.admin_chat_id}")
    logger.info(f"Telegram прокси: {settings.telegram_proxy_url}")

    proxy = settings.telegram_proxy_url.strip() if settings.telegram_proxy_url else None
    if proxy:
        request = HTTPXRequest(proxy=proxy, connect_timeout=30, read_timeout=30)
        logger.info(f"Telegram прокси: {proxy}")
    else:
        request = HTTPXRequest(connect_timeout=30, read_timeout=30)
        logger.info("Telegram прокси: не используется")

    application = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(request)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    _app = application

    logger.debug("Регистрация хендлеров...")

    from bot.admin_handlers import get_admin_handlers

    admin_handlers = get_admin_handlers()
    for handler in admin_handlers:
        application.add_handler(handler)
    logger.debug(f"  Админ-хендлеров: {len(admin_handlers)}")

    application.add_handler(CommandHandler("start", start))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text)
    )
    application.add_error_handler(error_handler)

    handler_count = sum(len(handlers) for handlers in application.handlers.values())
    logger.info(f"Зарегистрировано хендлеров: {handler_count}")

    logger.info("Запуск polling...")
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        main()
    except KeyboardInterrupt:
        logger.info("Прервано пользователем")
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}", exc_info=True)
    finally:
        logger.info("Завершение работы")
