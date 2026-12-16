# bot/user_manager.py
import asyncio
from pathlib import Path
from typing import Optional, Dict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from loguru import logger

from config import user_db, get_user_settings, settings
from src.sout_excel_manager import SoutExcelManager
from src.sout_cache import SoutCache
from src.sout_parser import DailyStats, create_sout_parser
from bot.notifications import (
    send_parsing_complete_notification,
    send_sout_winner_notification,
)

# Очередь для уведомлений
_notification_queue = asyncio.Queue()


class UserManager:
    """Управляет парсингом СОУТ для всех активных пользователей"""

    def __init__(self, parser_class, yandex_service):
        self.parser_class = parser_class
        self.yandex = yandex_service
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="sout_parser"
        )
        self._daily_stats = DailyStats()
        self._last_run_time: Optional[datetime] = None
        self._parsing_task: Optional[asyncio.Task] = None
        self._notification_task: Optional[asyncio.Task] = None

    def __del__(self):
        if hasattr(self, "_executor"):
            self._executor.shutdown(wait=False)

    def should_run(self, min_interval_seconds: int = 300) -> bool:
        """Проверяет, можно ли запускать парсинг"""
        if self._last_run_time is None:
            return True

        elapsed = (datetime.now() - self._last_run_time).total_seconds()

        if elapsed < 0:
            return True

        if elapsed < min_interval_seconds:
            remaining = min_interval_seconds - elapsed
            logger.info(f"⏳ [should_run] Осталось {remaining:.0f}с")
            return False

        return True

    def mark_run_start(self):
        """Отмечает начало запуска парсинга"""
        self._last_run_time = datetime.now()
        logger.info(f"📝 [mark_run_start] Время запуска: {self._last_run_time}")

    async def start_notification_processor(self, bot):
        """Запускает обработчик очереди уведомлений"""
        if self._notification_task is None or self._notification_task.done():
            self._notification_task = asyncio.create_task(
                self._process_notification_queue(bot)
            )
            logger.info("🔔 Процессор уведомлений СОУТ запущен")

    def stop_notification_processor(self):
        """Останавливает обработчик очереди"""
        if self._notification_task and not self._notification_task.done():
            self._notification_task.cancel()
            logger.info("⏹ Процессор уведомлений СОУТ остановлен")

    async def _process_notification_queue(self, bot):
        """Обрабатывает очередь уведомлений о новых победителях"""
        while True:
            try:
                notification = await asyncio.wait_for(
                    _notification_queue.get(), timeout=1.0
                )

                notification_type = notification.get("type", "sout_winner")

                if notification_type == "sout_winner":
                    contract_number = notification["contract_number"]
                    organization = notification["organization"]
                    email = notification["email"]
                    phone = notification.get("phone", "")
                    contract_url = notification["contract_url"]
                    admin_chat_id = notification["admin_chat_id"]

                    # Отправляем админу
                    try:
                        await send_sout_winner_notification(
                            bot=bot,
                            contract_number=contract_number,
                            organization=organization,
                            email=email,
                            phone=phone,
                            contract_url=contract_url,
                            chat_id=admin_chat_id,
                        )
                    except Exception as e:
                        logger.error(f"❌ Ошибка отправки админу: {e}")

                    # Отправляем пользователям
                    users = user_db.get_active_users()
                    for user in users:
                        chat_id = user.get("chat_id")
                        if not chat_id or str(chat_id) == str(admin_chat_id):
                            continue

                        try:
                            await send_sout_winner_notification(
                                bot=bot,
                                contract_number=contract_number,
                                organization=organization,
                                email=email,
                                phone=phone,
                                contract_url=contract_url,
                                chat_id=str(chat_id),
                            )
                        except Exception as e:
                            logger.error(f"❌ Ошибка отправки {chat_id}: {e}")

            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                logger.info("⏹ Процессор уведомлений СОУТ остановлен")
                break
            except Exception as e:
                logger.error(f"❌ Ошибка в процессоре уведомлений: {e}")
                await asyncio.sleep(1)

    async def run_for_all_active(self, bot=None) -> Dict:
        """
        Запускает парсинг СОУТ для всех активных пользователей.
        НЕ блокирует event loop бота.
        """
        users = user_db.get_active_users() or []
        if not users:
            logger.info("📭 Нет активных пользователей")
            return {
                "total_found": 0,
                "processed": 0,
                "errors": 0,
                "today_count": 0,
                "new_this_session": 0,
                "public_url": None,
            }

        logger.info(f"🚀 Парсинг СОУТ для {len(users)} пользователей")

        total_found, total_processed, total_errors = 0, 0, 0
        total_new_this_session = 0
        public_url = None

        admin_chat_id = int(settings.admin_chat_id)

        # 1. Запускаем парсинг для админа (создаём Excel)
        logger.info(f"🚀 Парсинг СОУТ для админа {admin_chat_id}")
        try:
            result = await self._parse_user_non_blocking(admin_chat_id, bot)
            total_found += result.get("found", 0)
            total_processed += result.get("processed", 0)
            total_errors += result.get("errors", 0)
            total_new_this_session += result.get("new_this_session", 0)

            if result.get("public_url"):
                public_url = result["public_url"]
        except Exception as e:
            logger.error(f"❌ Ошибка парсинга для админа: {e}")
            total_errors += 1

        # 2. Отправляем уведомления остальным пользователям
        for i, user in enumerate(users, 1):
            chat_id = user.get("chat_id")
            if not chat_id or int(chat_id) == admin_chat_id:
                continue

            logger.info(f"📨 [{i}/{len(users)}] Уведомление пользователю {chat_id}")

            try:
                if public_url:
                    await send_parsing_complete_notification(
                        bot=bot,
                        admin_chat_id=chat_id,
                        stats={
                            "processed": total_processed,
                            "total_found": total_new_this_session,
                            "new_today": total_new_this_session,
                            "errors": 0,
                            "total_time_sec": 0,
                        },
                        excel_url=public_url,
                    )
            except Exception as e:
                logger.error(f"❌ Ошибка уведомления пользователю {chat_id}: {e}")

            if i < len(users):
                await asyncio.sleep(5)

        daily = self._daily_stats.get_stats()

        logger.info(f"✅ Парсинг СОУТ завершён: {total_new_this_session} победителей")

        return {
            "total_found": total_found,
            "processed": total_processed,
            "errors": total_errors,
            "today_count": daily["today"],
            "new_this_session": total_new_this_session,
            "public_url": public_url,
        }

    async def _parse_user_non_blocking(self, chat_id: int, bot) -> Dict:
        """
        Выполняет парсинг СОУТ для пользователя в отдельном потоке.
        НЕ блокирует event loop бота.
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            self._executor, self._parse_user_sync, chat_id, bot
        )

    def _parse_user_sync(self, chat_id: int, bot) -> Dict:
        """
        Синхронная версия парсинга СОУТ (выполняется в отдельном потоке).
        """
        import asyncio

        thread_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(thread_loop)

        user_settings = get_user_settings(chat_id)
        if not user_settings.is_configured:
            logger.warning(f"⚠️ Пользователь {chat_id} не настроен")
            return {
                "found": 0,
                "processed": 0,
                "errors": 0,
                "new_this_session": 0,
                "public_url": None,
            }

        local_data_dir = Path(f"data/users/{chat_id}")
        local_temp_dir = Path(f"temp/{chat_id}")
        local_data_dir.mkdir(parents=True, exist_ok=True)
        local_temp_dir.mkdir(parents=True, exist_ok=True)

        cache_file = local_data_dir / "sout_cache.json"

        # Создаём кэш СОУТ
        sout_cache = SoutCache(cache_file)

        excel_manager = SoutExcelManager(
            yandex_service=self.yandex,
            chat_id=chat_id,
            local_temp_dir=local_temp_dir,
            bot=bot,
        )

        try:
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as init_executor:
                future = init_executor.submit(
                    lambda: asyncio.run(excel_manager.initialize())
                )
                future.result(timeout=10)
        except Exception as e:
            logger.error(f"❌ Ошибка инициализации SoutExcelManager: {e}")
            return {
                "found": 0,
                "processed": 0,
                "errors": 1,
                "new_this_session": 0,
                "public_url": None,
            }

        old_stats = excel_manager.get_stats()
        old_count = old_stats.get("total", 0)

        public_url = None

        try:
            # Создаем парсер СОУТ
            parser = create_sout_parser(
                excel_manager=excel_manager,
                sout_cache=sout_cache,
                bot=bot,
                admin_chat_id=settings.admin_chat_id,
            )

            # Запускаем парсинг
            result = parser.run_parallel(
                max_pages=settings.max_parse_pages_sout,
                max_workers=settings.max_workers_sout,
            )

            # Сохраняем данные и получаем публичную ссылку
            logger.info(f"💾 Сохраняем данные на Яндекс.Диск для {chat_id}...")

            try:
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=1
                ) as save_executor:
                    future = save_executor.submit(
                        lambda: asyncio.run(excel_manager.force_save())
                    )
                    public_url = future.result(timeout=30)

                if public_url:
                    logger.info(f"🔗 Получена публичная ссылка: {public_url}")
            except Exception as e:
                logger.error(f"❌ Ошибка сохранения: {e}")

            new_stats = excel_manager.get_stats()
            new_count = new_stats.get("total", 0)
            new_this_session = max(0, new_count - old_count)

            self._daily_stats.add_found(new_this_session)

            logger.info(
                f"✅ Парсинг СОУТ для {chat_id} завершён. Новых: {new_this_session}"
            )
            return {
                "found": result.get("total_found", 0),
                "processed": result.get("processed", 0),
                "errors": result.get("errors", 0),
                "new_this_session": new_this_session,
                "public_url": public_url,
            }

        except Exception as e:
            logger.error(f"❌ Ошибка парсинга СОУТ для {chat_id}: {e}", exc_info=True)
            return {
                "found": 0,
                "processed": 0,
                "errors": 1,
                "new_this_session": 0,
                "public_url": None,
            }
        finally:
            # Закрываем ExcelManager
            try:
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=1
                ) as close_executor:
                    future = close_executor.submit(
                        lambda: asyncio.run(excel_manager.close())
                    )
                    close_url = future.result(timeout=10)
                    if close_url and not public_url:
                        public_url = close_url
            except Exception as e:
                logger.error(f"❌ Ошибка при закрытии SoutExcelManager: {e}")
            finally:
                thread_loop.close()


# ============================================================================
# ГЛОБАЛЬНЫЙ МЕНЕДЖЕР
# ============================================================================

user_manager: Optional[UserManager] = None


def init_user_manager(parser_class, yandex_service) -> UserManager:
    """Инициализирует глобальный менеджер"""
    global user_manager
    user_manager = UserManager(parser_class, yandex_service)
    logger.info("🔧 UserManager для СОУТ инициализирован (неблокирующий)")
    return user_manager


def get_user_manager() -> Optional[UserManager]:
    """Возвращает глобальный экземпляр"""
    return user_manager
