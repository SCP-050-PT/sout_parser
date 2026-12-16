"""
Кэширование найденных победителей СОУТ для избежания дубликатов.
"""

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional, List, Any
from dataclasses import dataclass, asdict
from loguru import logger


@dataclass
class WinnerState:
    """Состояние победителя для кэширования"""

    reestr_number: str
    contract_number: str
    organization: str
    email: str
    publish_date: str  # Дата размещения контракта
    first_found_date: str  # Когда впервые найден
    last_check: str  # ISO формат
    email_sent: bool = False  # Было ли отправлено КП

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WinnerState":
        return cls(**data)


class SoutCache:
    """
    Потокобезопасный кэш победителей СОУТ.
    """

    DEFAULT_TTL_DAYS = 90
    SAVE_DELAY_SECONDS = 5

    def __init__(self, cache_file: Path, ttl_days: int = DEFAULT_TTL_DAYS):
        self.cache_file = Path(cache_file)
        self.ttl_days = ttl_days

        self._data: Dict[str, WinnerState] = {}  # reestr_number -> state
        self._lock = threading.RLock()
        self._pending_save = False
        self._last_save_time = 0
        self._today_count = 0
        self._session_count = 0

        self._load()
        self._check_and_reset_if_new_day()

    def _get_today_str(self) -> str:
        return datetime.now().strftime("%d.%m.%Y")

    def _check_and_reset_if_new_day(self):
        """Сбрасывает счётчик 'сегодня' при смене даты"""
        current_date = self._get_today_str()
        if hasattr(self, "_cache_date") and self._cache_date != current_date:
            self._today_count = 0
            logger.info(f"📅 Новый день! Счётчик 'сегодня' сброшен")
        self._cache_date = current_date

    def _load(self):
        """Загружает кэш из файла"""
        if not self.cache_file.exists():
            logger.info(f"📂 Новый кэш СОУТ: {self.cache_file}")
            self._data = {}
            return

        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if "winners" in data:
                self._data = {
                    k: WinnerState.from_dict(v) for k, v in data["winners"].items()
                }
                self._today_count = data.get("stats", {}).get("today_found", 0)
            else:
                self._data = {}

            self._check_and_reset_if_new_day()

            logger.info(f"📂 Кэш СОУТ загружен: {len(self._data)} записей")

        except Exception as e:
            logger.error(f"❌ Ошибка загрузки кэша СОУТ: {e}")
            # Удаляем битый файл и создаём новый кэш
            try:
                self.cache_file.unlink()  # Удаляем битый файл
                logger.warning(f"🗑 Битый кэш удалён: {self.cache_file}")
            except Exception as del_e:
                logger.error(f"❌ Не удалось удалить битый кэш: {del_e}")
            
            self._data = {}
            logger.info("📂 Создан новый пустой кэш СОУТ")

    def _save(self):
        """Сохраняет кэш в файл"""
        with self._lock:
            try:
                self.cache_file.parent.mkdir(parents=True, exist_ok=True)

                data = {
                    "winners": {k: v.to_dict() for k, v in self._data.items()},
                    "stats": {
                        "total_found": len(self._data),
                        "today_found": self._today_count,
                        "last_updated": datetime.now().isoformat(),
                    },
                    "date": self._get_today_str(),
                }

                temp_file = self.cache_file.with_suffix(".tmp")
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)

                temp_file.replace(self.cache_file)
                self._last_save_time = time.time()
                self._pending_save = False

                logger.debug(f"💾 Кэш СОУТ сохранён: {len(self._data)} записей")

            except Exception as e:
                logger.error(f"❌ Ошибка сохранения кэша: {e}")

    def _schedule_save(self):
        """Планирует отложенное сохранение"""
        if not self._pending_save:
            self._pending_save = True
            threading.Timer(self.SAVE_DELAY_SECONDS, self._save).start()

    def is_processed(self, reestr_number: str) -> bool:
        """Проверяет, обрабатывался ли уже этот контракт"""
        with self._lock:
            self._check_and_reset_if_new_day()
            return reestr_number in self._data

    def add(
        self,
        reestr_number: str,
        contract_number: str,
        organization: str,
        email: str,
        publish_date: str,
    ) -> bool:
        """
        Добавляет победителя в кэш.
        Возвращает True если это новый, False если уже был.
        """
        with self._lock:
            self._check_and_reset_if_new_day()

            is_new = reestr_number not in self._data
            now_iso = datetime.now().isoformat()

            if is_new:
                self._data[reestr_number] = WinnerState(
                    reestr_number=reestr_number,
                    contract_number=contract_number,
                    organization=organization,
                    email=email,
                    publish_date=publish_date,
                    first_found_date=self._get_today_str(),
                    last_check=now_iso,
                    email_sent=False,
                )
                self._today_count += 1
                self._session_count += 1
                logger.info(f"🆕 Новый победитель в кэше: {organization[:50]}...")
            else:
                self._data[reestr_number].last_check = now_iso
                logger.debug(f"⏭ Победитель {organization[:50]}... уже в кэше")

            self._schedule_save()
            return is_new

    def mark_email_sent(self, reestr_number: str) -> bool:
        """Отмечает, что КП было отправлено"""
        with self._lock:
            if reestr_number in self._data:
                self._data[reestr_number].email_sent = True
                self._schedule_save()
                return True
            return False

    def get_unsent_emails(self) -> List[Dict[str, Any]]:
        """Возвращает список победителей, которым ещё не отправлено КП"""
        with self._lock:
            return [
                v.to_dict() for v in self._data.values() if not v.email_sent and v.email
            ]

    def get_stats(self) -> Dict[str, Any]:
        """Возвращает статистику"""
        with self._lock:
            self._check_and_reset_if_new_day()
            unsent_count = sum(1 for v in self._data.values() if not v.email_sent)
            return {
                "total_winners": len(self._data),
                "today": self._today_count,
                "session": self._session_count,
                "unsent": unsent_count,
            }

    def get_all_winners(self) -> List[Dict[str, Any]]:
        """Возвращает всех победителей как список dict"""
        with self._lock:
            return [v.to_dict() for v in self._data.values()]

    def clear(self):
        """Очищает кэш"""
        with self._lock:
            self._data.clear()
            self._today_count = 0
            self._save()
        logger.info("🗑 Кэш СОУТ очищен")
