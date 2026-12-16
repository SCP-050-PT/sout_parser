"""
Менеджер для работы с Excel-файлами СОУТ на Яндекс.Диске.
Версия: с гарантированным сохранением, сбросом при смене даты.
Колонки: № п/п, Ссылка на контракт, Дата размещения, Поставщик, Почта, Отправлено
"""

import pandas as pd
from pathlib import Path
from typing import Dict, Any, Optional, List
from datetime import datetime, date, timedelta
from loguru import logger
import asyncio
import threading
import pytz
import json
import re

from config.settings import settings


class SoutExcelManager:
    """Управление Excel-файлом СОУТ на Яндекс.Диске с автосбросом при смене даты"""

    # Колонки для СОУТ победителей
    COLUMNS = [
        "№ п/п",
        "Ссылка на контракт",
        "Дата размещения",
        "Поставщик",
        "Почта",
        "Отправлено",
    ]

    def __init__(self, yandex_service, chat_id: int, local_temp_dir: Path, bot=None):
        self.yandex = yandex_service
        self.chat_id = chat_id
        self.temp_dir = Path(local_temp_dir)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self._bot = bot  # Telegram bot для уведомлений

        self.timezone = pytz.timezone(settings.timezone)
        self.current_date = self._get_current_date()

        self._df: Optional[pd.DataFrame] = None
        self._local_file: Optional[Path] = None
        self._initialized = False
        self._lock = threading.Lock()
        self._pending_saves: int = 0

        # Путь к кэшу СОУТ для сброса
        self._sout_cache_file = Path(f"data/users/{chat_id}/sout_cache.json")

    def _get_current_date(self) -> date:
        """Возвращает актуальную дату с учётом часового пояса"""
        return datetime.now(self.timezone).date()

    def _get_filename(self, file_date: date) -> str:
        """Возвращает имя файла для даты"""
        return f"sout_winners_{file_date.strftime('%d.%m.%Y')}.xlsx"

    def _get_remote_path(self, file_date: date, subfolder: str = None) -> str:
        """Возвращает путь на Яндекс.Диске"""
        filename = self._get_filename(file_date)
        admin_chat_id = getattr(settings, "admin_chat_id", "789927117")
        base = f"{self.yandex.BASE_FOLDER}/{admin_chat_id}"
        if subfolder:
            return f"{base}/{subfolder}/{filename}"
        return f"{base}/{filename}"

    def _reset_sout_cache(self):
        """Сбрасывает кэш СОУТ при смене даты"""
        try:
            if self._sout_cache_file.exists():
                today = date.today().isoformat()
                empty_cache = {
                    "winners": {},
                    "stats": {
                        "total_found": 0,
                        "today_found": 0,
                        "last_updated": datetime.now().isoformat(),
                    },
                    "date": today,
                }
                self._sout_cache_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self._sout_cache_file, "w", encoding="utf-8") as f:
                    json.dump(empty_cache, f, indent=2, ensure_ascii=False)
                logger.info(
                    f"🗑️ Кэш СОУТ сброшен при смене даты: {self._sout_cache_file}"
                )
        except Exception as e:
            logger.error(f"❌ Ошибка сброса кэша СОУТ: {e}")

    def _check_date_change(self) -> bool:
        """Проверяет смену даты. При смене: создаёт новый Excel и сбрасывает кэш."""
        actual_date = self._get_current_date()
        if actual_date != self.current_date:
            logger.info(f"📅 Смена даты: {self.current_date} -> {actual_date}")

            self.current_date = actual_date
            self._df = pd.DataFrame(columns=self.COLUMNS)
            self._local_file = None

            self._reset_sout_cache()

            logger.info(f"✅ Создан новый Excel и сброшен кэш для {actual_date}")
            return True
        return False

    async def initialize(self):
        """Асинхронная инициализация. ВЫЗЫВАТЬ ЯВНО перед использованием!"""
        if self._initialized:
            return

        try:
            self._check_date_change()

            await self._archive_if_needed()
            await self._load_from_yandex()
            self._initialized = True
            logger.info(
                f"✅ SoutExcelManager инициализирован для {self.chat_id} (дата: {self.current_date})"
            )
        except Exception as e:
            logger.error(f"❌ Ошибка инициализации: {e}")
            self._df = pd.DataFrame(columns=self.COLUMNS)
            self._initialized = True

    async def _archive_if_needed(self):
        """Архивирует вчерашний файл"""
        try:
            yesterday = self.current_date - timedelta(days=1)
            old_remote = self._get_remote_path(yesterday)
            archive_remote = self._get_remote_path(yesterday, "archive")

            if await self.yandex.exists(old_remote):
                archive_folder = f"{self.yandex.BASE_FOLDER}/{self.chat_id}/archive"
                if not await self.yandex.exists(archive_folder):
                    await self.yandex.mkdir(archive_folder)

                await self.yandex.move(old_remote, archive_remote)
                logger.info(
                    f"📦 Архивирован вчерашний файл: {self._get_filename(yesterday)}"
                )

        except Exception as e:
            logger.error(f"❌ Ошибка архивации: {e}")

    async def _load_from_yandex(self):
        """Загружает существующий файл с Диска или создаёт новый"""
        remote_path = self._get_remote_path(self.current_date)
        self._local_file = self.temp_dir / self._get_filename(self.current_date)

        try:
            if await self.yandex.exists(remote_path):
                logger.info(
                    f"📥 Скачиваем с Диска: {self._get_filename(self.current_date)}"
                )

                success = await self.yandex.download(remote_path, str(self._local_file))

                if success and self._local_file.exists():
                    self._df = pd.read_excel(self._local_file, engine="openpyxl")

                    if self._validate_columns(self._df):
                        logger.info(f"📂 Загружено {len(self._df)} записей")
                        return
                    else:
                        logger.warning("⚠️ Некорректные колонки, создаём новый")

            self._df = pd.DataFrame(columns=self.COLUMNS)
            logger.info(f"✅ Создан новый Excel для {self.current_date}")

        except Exception as e:
            logger.error(f"❌ Ошибка загрузки с Диска: {e}")
            self._df = pd.DataFrame(columns=self.COLUMNS)

    def _validate_columns(self, df: pd.DataFrame) -> bool:
        """Проверяет наличие всех необходимых колонок"""
        missing = set(self.COLUMNS) - set(df.columns)
        if missing:
            logger.error(f"❌ Отсутствуют колонки: {missing}")
            return False
        return True

    def _renumber_rows(self):
        """Перенумеровывает строки"""
        if self._df is None or self._df.empty:
            return
        self._df["№ п/п"] = range(1, len(self._df) + 1)

    def _is_duplicate(self, contract_url: str) -> bool:
        """Проверяет дубликат по URL контракта"""
        if not contract_url or self._df is None or self._df.empty:
            return False

        if "Ссылка на контракт" in self._df.columns:
            return contract_url in self._df["Ссылка на контракт"].values
        return False

    async def save_to_yandex(self) -> Optional[str]:
        """Сохраняет DataFrame на Яндекс.Диск. Возвращает короткую публичную ссылку."""
        try:
            with self._lock:
                if self._df is None:
                    logger.warning("⚠️ Нет данных для сохранения")
                    return None

                date_changed = self._check_date_change()
                if date_changed:
                    await self._archive_if_needed()

                self._local_file = self.temp_dir / self._get_filename(self.current_date)

                self._renumber_rows()
                self._df.to_excel(self._local_file, index=False, engine="openpyxl")

                self._pending_saves += 1

            admin_chat_id = int(getattr(settings, "admin_chat_id", self.chat_id))

            public_url = await self.yandex.upload_for_user(
                admin_chat_id, self._local_file, remote_subfolder=None
            )

            with self._lock:
                self._pending_saves = max(0, self._pending_saves - 1)

            if public_url:
                short_url = self._convert_to_short_url(public_url)
                logger.info(
                    f"✅ Сохранено на Диск: {self._get_filename(self.current_date)} ({len(self._df)} записей)"
                )
                logger.info(f"🔗 Короткая ссылка: {short_url}")
                return short_url
            else:
                logger.error(f"❌ Не удалось получить ссылку на файл после загрузки")
                return None

        except Exception as e:
            with self._lock:
                self._pending_saves = max(0, self._pending_saves - 1)
            logger.error(f"❌ Ошибка сохранения на Диск: {e}")
            return None

    def _convert_to_short_url(self, long_url: str) -> str:
        """Преобразует длинную ссылку Яндекс.Диска в короткую yadi.sk/d/XXXX"""
        try:
            if "yadi.sk/d/" in long_url:
                return long_url

            match = re.search(r"/d/([a-zA-Z0-9_-]+)", long_url)
            if match:
                public_key = match.group(1)
                return f"https://yadi.sk/d/{public_key}"

            logger.warning(f"⚠️ Не удалось преобразовать ссылку: {long_url[:50]}...")
            return long_url

        except Exception as e:
            logger.error(f"❌ Ошибка преобразования ссылки: {e}")
            return long_url

    def add_record(self, record: Dict[str, Any]) -> bool:
        """Добавляет запись победителя и планирует сохранение"""
        try:
            if self._check_date_change():
                logger.info("📅 Новый день! Создан новый Excel и сброшен кэш.")

            contract_url = record.get("Ссылка на контракт", "")
            organization = record.get("Поставщик", "")
            email = record.get("Почта", "")

            if not all([contract_url, organization]):
                logger.warning(f"  ⚠️ Не все обязательные поля заполнены")
                return False

            # Проверка дубликата
            if self._is_duplicate(contract_url):
                logger.warning(f"  ⚠️ ДУБЛИКАТ найден: {contract_url[:40]}...")
                return False

            new_record = {
                "№ п/п": None,
                "Ссылка на контракт": contract_url,
                "Дата размещения": record.get("Дата размещения", ""),
                "Поставщик": organization,
                "Почта": email,
                "Отправлено": record.get("Отправлено", "нет"),
            }

            with self._lock:
                new_row = pd.DataFrame([new_record])
                self._df = pd.concat([self._df, new_row], ignore_index=True)
                assigned_number = len(self._df)

            logger.info(
                f"✅ Добавлен победитель №{assigned_number}: {organization[:50]}..."
            )

            # Планируем асинхронное сохранение
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._delayed_save())
            except RuntimeError:
                pass

            return True

        except Exception as e:
            logger.error(f"  ❌ Ошибка в add_record: {e}")
            import traceback

            logger.error(f"  ❌ Трейс: {traceback.format_exc()}")
            return False

    async def _delayed_save(self, delay: float = 2.0):
        """Отложенное сохранение для batch-обработки"""
        await asyncio.sleep(delay)

        with self._lock:
            if self._pending_saves > 0:
                return

        await self.save_to_yandex()

    async def force_save(self) -> Optional[str]:
        """Принудительное немедленное сохранение. Возвращает публичную ссылку."""
        return await self.save_to_yandex()

    def get_stats(self) -> Dict[str, Any]:
        """Возвращает статистику"""
        try:
            self._check_date_change()

            if self._df is None:
                return {"total": 0, "today": 0, "file": "unknown", "public_url": None}

            today_str = self.current_date.strftime("%d.%m.%Y")
            filename = self._get_filename(self.current_date)

            # Считаем записи за сегодня
            count_today = 0
            if "Дата размещения" in self._df.columns:
                mask = (
                    self._df["Дата размещения"]
                    .astype(str)
                    .str.contains(today_str, na=False)
                )
                count_today = self._df[mask].shape[0]

            return {
                "total": len(self._df),
                "today": count_today,
                "file": filename,
                "pending_saves": self._pending_saves,
                "admin_chat_id": int(getattr(settings, "admin_chat_id", self.chat_id)),
                "current_date": self.current_date.isoformat(),
            }
        except Exception as e:
            logger.error(f"❌ Ошибка статистики: {e}")
            return {"total": 0, "today": 0, "file": "unknown", "error": str(e)}

    def get_current_file(self) -> Path:
        """Возвращает путь к локальному временному файлу"""
        if self._local_file:
            return self._local_file
        return self.temp_dir / self._get_filename(self.current_date)

    def get_dataframe(self) -> pd.DataFrame:
        """Возвращает копию DataFrame"""
        if self._df is None:
            return pd.DataFrame(columns=self.COLUMNS)
        return self._df.copy()

    def mark_sent(self, contract_url: str) -> bool:
        """Отмечает запись как отправленную (для рассылки КП)"""
        try:
            with self._lock:
                if self._df is None or self._df.empty:
                    return False

                mask = self._df["Ссылка на контракт"] == contract_url
                if mask.any():
                    self._df.loc[mask, "Отправлено"] = "да"
                    return True
                return False
        except Exception as e:
            logger.error(f"❌ Ошибка mark_sent: {e}")
            return False

    async def close(self) -> Optional[str]:
        """Закрывает менеджер, принудительно сохраняя данные"""
        if self._pending_saves > 0 or (self._df is not None and len(self._df) > 0):
            logger.info("💾 Принудительное сохранение при закрытии...")
            return await self.force_save()
        return None
