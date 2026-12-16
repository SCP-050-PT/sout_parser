"""
Парсер победителей тендеров по СОУТ (ОКПД2 71.20.19.130) с zakupki.gov.ru
Версия 1.2 — Добавлена автоматическая отправка КП победителям по email
"""

import sys
import asyncio
import random
import html
import hashlib
import json
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from loguru import logger

# === ИМПОРТ CURL_CFFI ===
try:
    from curl_cffi import requests as curl_requests

    HAS_CURL_CFFI = True
except ImportError:
    import requests as curl_requests

    HAS_CURL_CFFI = False
    logger.warning("curl_cffi не найдена, используем обычный requests")

from bs4 import BeautifulSoup
import time
import re
import urllib3
from urllib.parse import urljoin, urlparse, parse_qs, urlencode
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any, Union
import json
import hashlib
from dataclasses import dataclass, asdict

from src.sout_excel_manager import SoutExcelManager
from src.sout_cache import SoutCache
from src.email_sender import send_email, get_email_stats
from config.settings import settings

urllib3.disable_warnings()


# === РОТАЦИЯ USER-AGENT ===
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Safari/605.1.15",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
]


def get_random_user_agent() -> str:
    """Возвращает случайный User-Agent"""
    return random.choice(USER_AGENTS)


def get_platform_from_ua(user_agent: str) -> str:
    """Определяет платформу из User-Agent для sec-ch-ua-platform"""
    if "Windows" in user_agent:
        return "Windows"
    elif "Macintosh" in user_agent:
        return "macOS"
    elif "Linux" in user_agent:
        return "Linux"
    return "Windows"


@dataclass
class ContractResult:
    """Результат поиска контрактов в реестре"""

    reestr_number: str
    contract_number: str
    url: str
    title: str = ""
    publish_date: str = ""


@dataclass
class WinnerInfo:
    """Информация о победителе (поставщике)"""

    organization: str = ""
    inn: str = ""
    kpp: str = ""
    country: str = ""
    address: str = ""
    postal_address: str = ""
    phone: str = ""
    email: str = ""
    status: str = ""  # субъект малого предпринимательства и т.д.


class DailyStats:
    """Статистика за текущий день (сброс в 00:00)"""

    def __init__(self):
        self._date = datetime.now().date()
        self._today_count = 0
        self._session_count = 0
        self._lock = Lock()

    def _check_reset(self):
        """Сбрасывает счётчики если наступил новый день"""
        current_date = datetime.now().date()
        with self._lock:
            if current_date != self._date:
                self._date = current_date
                self._today_count = 0
                logger.info("Новый день! Счётчик 'сегодня' сброшен")

    def add_found(self, count: int = 1):
        """Добавляет найденного победителя"""
        self._check_reset()
        with self._lock:
            self._today_count += count
            self._session_count += count

    def reset_session(self):
        """Сбрасывает счётчик за сессию"""
        with self._lock:
            self._session_count = 0

    def get_stats(self) -> Dict[str, int]:
        """Возвращает статистику"""
        self._check_reset()
        with self._lock:
            return {
                "today": self._today_count,
                "session": self._session_count,
            }


class SoutParser:
    """
    Парсер победителей СОУТ по ОКПД2 71.20.19.130 с zakupki.gov.ru
    Версия 1.2 — Реестр контрактов 44-ФЗ, парсинг common-info.html + автоотправка КП
    """

    # URL реестра контрактов с фильтрами
    BASE_REGISTRY_URL = "https://zakupki.gov.ru/epz/contract/search/results.html"

    # URL карточки контракта (общая информация)
    COMMON_INFO_URL = (
        "https://zakupki.gov.ru/epz/contract/contractCard/common-info.html"
    )

    # ОКПД2 для СОУТ
    OKPD2_CODE = "71.20.19.130"

    # Период поиска в днях
    SEARCH_DAYS = 14

    def __init__(
        self,
        excel_manager: SoutExcelManager,
        sout_cache: SoutCache,
        bot: Any = None,
        admin_chat_id: Optional[str] = None,
    ):
        self.excel_manager = excel_manager
        self.sout_cache = sout_cache
        self.bot = bot
        self.admin_chat_id = admin_chat_id
        self._lock = Lock()

        # Статистика
        self.daily_stats = DailyStats()
        self.session_processed = 0
        self.session_found = 0
        self.session_emails_sent = 0
        self.session_emails_failed = 0

        # Список найденных победителей за текущий запуск
        self.found_winners: List[Dict] = []

        # Счётчик 429 ошибок подряд для экспоненциального backoff
        self._consecutive_429 = 0
        self._base_delay = 5

        # Сессия
        self.session = self._create_session()

        logger.info("SoutParser initialized (v1.2 — СОУТ победители + email КП)")

    def _create_session(self):
        """Создает сессию с ротацией User-Agent и SOCKS5 прокси"""
        proxy = getattr(settings, "proxy_url", None)
        user_agent = get_random_user_agent()
        platform = get_platform_from_ua(user_agent)

        try:
            if HAS_CURL_CFFI:
                session = curl_requests.Session()
                if proxy:
                    session.proxies = {"http": str(proxy), "https": str(proxy)}
                logger.info(f"Сессия создана с прокси: {proxy}")
                logger.info(f"User-Agent: {user_agent[:50]}...")
            else:
                session = curl_requests.Session()
                if proxy:
                    session.proxies = {"http": str(proxy), "https": str(proxy)}
                logger.warning("curl_cffi не доступна, используем обычный requests")
        except Exception as e:
            logger.error(f"Ошибка создания сессии: {e}. Пробуем без прокси.")
            session = curl_requests.Session()

        self._update_session_headers(session, user_agent, platform)
        session.verify = False

        return session

    def _update_session_headers(self, session, user_agent: str, platform: str):
        """Обновляет заголовки сессии"""
        sec_ch_ua = '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"'
        if "Firefox" in user_agent:
            sec_ch_ua = '"Not/A)Brand";v="8", "Firefox";v="125"'
        elif "Safari" in user_agent and "Chrome" not in user_agent:
            sec_ch_ua = '"Safari";v="17.4"'

        session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept-Encoding": "gzip, deflate, br",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Cache-Control": "max-age=0",
                "Referer": "https://zakupki.gov.ru/",
                "sec-ch-ua": sec_ch_ua,
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": f'"{platform}"',
            }
        )

    def _rotate_user_agent(self):
        """Меняет User-Agent в существующей сессии"""
        user_agent = get_random_user_agent()
        platform = get_platform_from_ua(user_agent)
        self._update_session_headers(self.session, user_agent, platform)
        logger.debug(f"User-Agent изменён: {user_agent[:50]}...")

    def _calculate_delay(self) -> float:
        """Вычисляет задержку с экспоненциальным backoff при 429"""
        if self._consecutive_429 > 0:
            delay = self._base_delay * (2 ** (self._consecutive_429 - 1))
            delay = min(delay, 300)
            logger.warning(
                f"Экспоненциальный backoff: {delay}с (429 подряд: {self._consecutive_429})"
            )
            return delay
        return random.uniform(
            getattr(settings, "delay_between_pages_min", 1.0),
            getattr(settings, "delay_between_pages_max", 2.0),
        )

    def _handle_429(self):
        """Обрабатывает 429 ошибку - увеличивает счётчик и меняет User-Agent"""
        self._consecutive_429 += 1
        self._rotate_user_agent()
        delay = self._calculate_delay()
        logger.warning(f"Получен 429. Ждём {delay} секунд...")
        time.sleep(delay)

    def _reset_429_counter(self):
        """Сбрасывает счётчик 429 при успешном запросе"""
        if self._consecutive_429 > 0:
            logger.info(f"Сброс счётчика 429 (было: {self._consecutive_429})")
            self._consecutive_429 = 0

    def _build_registry_url(
        self, page: int, records_per_page: Optional[str] = None
    ) -> str:
        """Строит URL реестра контрактов с фильтром по ОКПД2 и дате"""
        today_str = datetime.now().strftime("%d.%m.%Y")

        if records_per_page is None:
            records_per_page = getattr(settings, "records_per_page", "10")
            if records_per_page is not None and not records_per_page.startswith("_"):
                records_per_page = f"_{records_per_page}"

        url = (
            f"{self.BASE_REGISTRY_URL}"
            f"?morphology=on"
            f"&search-filter=Дате+размещения"
            f"&fz44=on"
            f"&contractStageList_0=on"
            f"&contractStageList=0"
            f"&budgetLevelsIdNameHidden=%7B%7D"
            f"&okpd2IdsWithNested=on"
            f"&okpd2Ids=8890883"
            f"&okpd2IdsCodes={self.OKPD2_CODE}"
            f"&publishDateFrom={today_str}"
            f"&sortBy=UPDATE_DATE"
            f"&pageNumber={page}"
            f"&sortDirection=false"
            f"&recordsPerPage={records_per_page}"
            f"&showLotsInfoHidden=false"
        )
        logger.debug(f"[URL] Реестр стр.{page}: {url[:300]}...")
        return url

    def _make_request(
        self, url: str, timeout: int = 30, max_retries: int = 3
    ) -> Optional[Any]:
        """Выполняет запрос с обработкой 429 и retry"""
        logger.debug(f"[REQUEST] {url[:150]}")
        for attempt in range(max_retries):
            delay = self._calculate_delay()
            if attempt > 0:
                logger.info(
                    f"  Попытка {attempt + 1}, базовая задержка {delay:.1f}с..."
                )
            time.sleep(delay)

            try:
                response = self.session.get(url, timeout=timeout)
                # Проверяем Anubis
                if response.status_code == 200 and self._is_anubis_challenge(response.text):
                    logger.info("[Anubis] Обнаружен challenge, решаю...")
                    if self._solve_anubis(response.text, url):
                        # Повторяем запрос с новой кукой
                        response = self.session.get(url, timeout=timeout)
                    else:
                        logger.error("[Anubis] Не удалось пройти challenge")
                        continue
                if response.status_code == 429:
                    self._handle_429()
                    continue

                if response.status_code == 200:
                    self._reset_429_counter()
                    return response

                logger.warning(f"  Статус {response.status_code}")

            except Exception as e:
                logger.error(f"  Ошибка запроса: {e}")
                time.sleep(5)

        return None

    def search_contracts(self, max_pages: Optional[int] = None) -> List[ContractResult]:
        """Поиск контрактов в реестре по ОКПД2 71.20.19.130"""
        max_pages_val: int = max_pages or getattr(settings, "max_parse_pages_sout", 100)

        all_contracts: List[ContractResult] = []
        seen_reestr = set()
        empty_pages = 0

        page = 1
        consecutive_errors = 0
        max_consecutive_errors = 3

        while page <= max_pages_val:
            if consecutive_errors >= max_consecutive_errors:
                logger.error(f"{max_consecutive_errors} ошибок подряд, прерываю поиск")
                break

            url = self._build_registry_url(page)
            logger.info(f"Реестр СОУТ, страница {page}/{max_pages_val}")

            response = self._make_request(url)

            if response is None:
                consecutive_errors += 1
                page += 1
                continue

            try:
                if "captcha" in response.text.lower():
                    logger.error("CAPTCHA!")
                    return all_contracts

                soup = BeautifulSoup(response.text, "html.parser")
                contracts: List[ContractResult] = []

                contract_rows = soup.find_all(
                    "tr", class_=re.compile(r"tableBlock__row")
                )

                for row in contract_rows:
                    link = row.find(
                        "a",
                        href=re.compile(
                            r"contractCard/common-info\.html\?reestrNumber="
                        ),
                    )
                    if not link:
                        continue

                    href = link.get("href", "")
                    if not href or not isinstance(href, str):
                        continue

                    match = re.search(r"reestrNumber=(\d+)", href)
                    if not match:
                        continue

                    reestr_number = match.group(1)

                    contract_number = ""
                    link_text = link.get_text(strip=True)
                    if link_text and "№" in link_text:
                        contract_number = link_text.replace("№", "").strip()
                    if not contract_number:
                        cells = row.find_all("td")
                        for cell in cells:
                            cell_text = cell.get_text(strip=True)
                            if re.match(r"^\d{11,}$", cell_text):
                                contract_number = cell_text
                                break
                    if not contract_number:
                        contract_number = reestr_number

                    publish_date = ""
                    date_cell = row.find(
                        "td", string=re.compile(r"\d{2}\.\d{2}\.\d{4}")
                    )
                    if date_cell:
                        publish_date = date_cell.get_text(strip=True)

                    contracts.append(
                        ContractResult(
                            reestr_number=reestr_number,
                            contract_number=contract_number,
                            url=f"{self.COMMON_INFO_URL}?reestrNumber={reestr_number}",
                            publish_date=publish_date,
                        )
                    )

                if not contracts:
                    card_links = soup.find_all(
                        "a",
                        href=re.compile(
                            r"contractCard/common-info\.html\?reestrNumber="
                        ),
                    )
                    for link in card_links:
                        href = link.get("href", "")
                        if href and isinstance(href, str):
                            match = re.search(r"reestrNumber=(\d+)", href)
                            if match:
                                reestr_number = match.group(1)
                                contract_number = ""
                                link_text = link.get_text(strip=True)
                                if link_text and "№" in link_text:
                                    contract_number = link_text.replace("№", "").strip()
                                if not contract_number:
                                    contract_number = reestr_number

                                contracts.append(
                                    ContractResult(
                                        reestr_number=reestr_number,
                                        contract_number=contract_number,
                                        url=f"{self.COMMON_INFO_URL}?reestrNumber={reestr_number}",
                                    )
                                )

                new_contracts = [
                    c for c in contracts if c.reestr_number not in seen_reestr
                ]
                for c in new_contracts:
                    seen_reestr.add(c.reestr_number)

                if new_contracts:
                    all_contracts.extend(new_contracts)
                    logger.info(
                        f"  +{len(new_contracts)} новых, всего: {len(all_contracts)}"
                    )
                    consecutive_errors = 0
                    empty_pages = 0
                else:
                    empty_pages += 1
                    logger.info(f"  Пустая страница ({empty_pages}/3)")
                    if empty_pages >= 3:
                        logger.info(f"  3 пустые страницы, завершаем")
                        return all_contracts

                page_delay = random.uniform(
                    getattr(settings, "delay_between_pages_min", 1.0),
                    getattr(settings, "delay_between_pages_max", 2.0),
                )
                time.sleep(page_delay)
                page += 1

            except Exception as e:
                logger.error(f"  Ошибка парсинга: {e}")
                consecutive_errors += 1
                page += 1

        logger.info(f"Поиск завершён: {len(all_contracts)} контрактов")
        return all_contracts

    def _extract_winner_info(
        self, html_content: str, reestr_number: str
    ) -> Optional[WinnerInfo]:
        """Извлекает информацию о поставщике из common-info.html"""
        try:
            soup = BeautifulSoup(html_content, "html.parser")
            winner = WinnerInfo()

            supplier_block = None

            h2_blocks = soup.find_all("h2", class_="blockInfo__title")
            for h2 in h2_blocks:
                if "Информация о поставщиках" in h2.get_text():
                    supplier_block = h2.find_parent("div", class_="blockInfo")
                    break

            if not supplier_block:
                for div in soup.find_all("div", class_="blockInfo"):
                    h2 = div.find("h2", class_="blockInfo__title")
                    if h2 and "Информация о поставщиках" in h2.get_text():
                        supplier_block = div
                        break

            if not supplier_block:
                logger.debug(f"[{reestr_number}] Блок поставщиков не найден")
                return None

            table = supplier_block.find("table", class_="blockInfo__table")
            if not table:
                logger.debug(f"[{reestr_number}] Таблица поставщиков не найдена")
                return None

            tbody = table.find("tbody", class_="tableBlock__body")
            if not tbody:
                tbody = table.find("tbody")

            if not tbody:
                logger.debug(f"[{reestr_number}] tbody не найден")
                return None

            first_row = tbody.find("tr", class_="tableBlock__row")
            if not first_row:
                first_row = tbody.find("tr")

            if not first_row:
                logger.debug(f"[{reestr_number}] Строка поставщика не найдена")
                return None

            cells = first_row.find_all("td", class_="tableBlock__col")

            if len(cells) < 1:
                logger.debug(f"[{reestr_number}] Нет ячеек в строке")
                return None

            org_cell = cells[0]

            org_name = ""
            for content in org_cell.contents:
                if isinstance(content, str) and content.strip():
                    org_name = content.strip()
                    break

            if not org_name:
                full_text = org_cell.get_text(separator="\n", strip=True)
                lines = [line.strip() for line in full_text.split("\n") if line.strip()]
                if lines:
                    org_name = lines[0]

            org_name = re.sub(r"\s+", " ", org_name).strip()
            winner.organization = org_name

            inn_section = org_cell.find("section", string=re.compile(r"ИНН"))
            if inn_section:
                inn_span = inn_section.find("span")
                if inn_span:
                    winner.inn = inn_span.get_text(strip=True)
                else:
                    inn_match = re.search(r"ИНН:\s*(\d+)", org_cell.get_text())
                    if inn_match:
                        winner.inn = inn_match.group(1)

            kpp_section = org_cell.find("section", string=re.compile(r"КПП"))
            if kpp_section:
                kpp_span = kpp_section.find("span")
                if kpp_span:
                    winner.kpp = kpp_span.get_text(strip=True)
                else:
                    kpp_match = re.search(r"КПП:\s*(\d+)", org_cell.get_text())
                    if kpp_match:
                        winner.kpp = kpp_match.group(1)

            if len(cells) > 1:
                country_text = cells[1].get_text(strip=True)
                winner.country = country_text

            if len(cells) > 2:
                winner.address = cells[2].get_text(strip=True)

            if len(cells) > 3:
                winner.postal_address = cells[3].get_text(strip=True)

            if len(cells) > 4:
                contacts_cell = cells[4]
                contacts_text = contacts_cell.get_text(separator="\n", strip=True)

                phone_match = re.search(r"(\d[\d\s()-]{7,})", contacts_text)
                if phone_match:
                    winner.phone = phone_match.group(1).strip()

                email_match = re.search(
                    r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", contacts_text
                )
                if email_match:
                    winner.email = email_match.group(1).strip()

            if len(cells) > 5:
                winner.status = cells[5].get_text(strip=True)

            logger.info(
                f"[{reestr_number}] Поставщик: {winner.organization[:50]}..., ИНН: {winner.inn}, Email: {winner.email}"
            )
            return winner

        except Exception as e:
            logger.error(f"[{reestr_number}] Ошибка извлечения поставщика: {e}")
            return None

    def _extract_publish_date(self, html_content: str) -> str:
        """Извлекает дату размещения из common-info.html"""
        try:
            soup = BeautifulSoup(html_content, "html.parser")

            sections = soup.find_all("section", class_="section")
            for section in sections:
                title_span = section.find("span", class_="section__title")
                if title_span and "Дата размещения" in title_span.get_text():
                    info_span = section.find("span", class_="section__info")
                    if info_span:
                        date_text = info_span.get_text(strip=True)
                        match = re.search(r"(\d{2}\.\d{2}\.\d{4})", date_text)
                        if match:
                            return match.group(1)

            match = re.search(r"(\d{2}\.\d{2}\.\d{4})\s+\d{2}:\d{2}", html_content)
            if match:
                return match.group(1)

            return ""
        except Exception as e:
            logger.debug(f"Ошибка извлечения даты: {e}")
            return ""

    def _send_email_to_winner(
        self, winner: WinnerInfo, contract_number: str
    ) -> Tuple[bool, str]:
        """
        Отправляет КП победителю по email

        Returns:
            (success, status_message)
        """
        if not winner.email:
            return False, "Нет email у победителя"

        success, status = send_email(
            to_email=winner.email, org_name=winner.organization
        )

        if success:
            self.session_emails_sent += 1
            logger.info(f"[{contract_number}] 📧 КП отправлено: {winner.email}")
        else:
            self.session_emails_failed += 1
            logger.warning(f"[{contract_number}] ❌ Ошибка отправки КП: {status}")

        return success, status

    def process_contract(self, contract: ContractResult, force: bool = False) -> int:
        """Обработка контракта: извлечение победителя из common-info.html + отправка КП"""
        contract_number = contract.contract_number
        reestr_number = contract.reestr_number

        try:
            if self.sout_cache.is_processed(reestr_number) and not force:
                logger.debug(f"[{contract_number}] уже в кэше СОУТ")
                return 0

            common_info_url = f"{self.COMMON_INFO_URL}?reestrNumber={reestr_number}"
            logger.debug(f"[URL] Контракт {contract_number}: {common_info_url}")
            response = self._make_request(common_info_url)

            with self._lock:
                self.session_processed += 1

            if response is None:
                logger.info(f"[{contract_number}] Не удалось получить ответ")
                return 0

            if "captcha" in response.text.lower():
                logger.error(f"[{contract_number}] — CAPTCHA!")
                return 0

            winner = self._extract_winner_info(response.text, reestr_number)

            if not winner or not winner.organization:
                logger.info(f"[{contract_number}] — Поставщик не найден")
                return 0

            publish_date = contract.publish_date or self._extract_publish_date(
                response.text
            )

            if publish_date:
                try:
                    pub_date = datetime.strptime(publish_date, "%d.%m.%Y").date()
                    today = datetime.now().date()
                    days_diff = (today - pub_date).days

                    if days_diff > self.SEARCH_DAYS:
                        logger.info(
                            f"[{contract_number}] — Контракт от {publish_date}, старше {self.SEARCH_DAYS} дней. Пропускаем."
                        )
                        return 0
                except Exception as e:
                    logger.debug(f"[{contract_number}] — Не удалось сравнить дату: {e}")

            contract_url = f"{self.COMMON_INFO_URL}?reestrNumber={reestr_number}"

            found_date = datetime.now().strftime("%d.%m.%Y %H:%M")

            # === АВТОМАТИЧЕСКАЯ ОТПРАВКА КП ПО EMAIL ===
            email_sent = False
            email_status = "не отправлено"

            if winner.email:
                email_sent, email_status = self._send_email_to_winner(
                    winner, contract_number
                )
            else:
                logger.info(
                    f"[{contract_number}] — Email победителя отсутствует, КП не отправлено"
                )

            winner_data = {
                "reestr_number": reestr_number,
                "contract_number": contract_number,
                "contract_url": contract_url,
                "organization": winner.organization,
                "inn": winner.inn,
                "kpp": winner.kpp,
                "country": winner.country,
                "address": winner.address,
                "postal_address": winner.postal_address,
                "phone": winner.phone,
                "email": winner.email,
                "status": winner.status,
                "publish_date": publish_date,
                "found_date": found_date,
                "email_sent": "да" if email_sent else "нет",
                "email_status": email_status,
                "email_date": (
                    datetime.now().strftime("%d.%m.%Y %H:%M") if email_sent else ""
                ),
            }

            with self._lock:
                self.found_winners.append(winner_data)

            is_new = self.sout_cache.add(
                reestr_number=reestr_number,
                contract_number=contract_number,
                organization=winner.organization,
                email=winner.email,
                publish_date=publish_date,
            )

            with self._lock:
                self.session_found += 1

            logger.info(
                f"[{contract_number}] ПОБЕДИТЕЛЬ: {winner.organization[:50]}... Email: {winner.email} | КП: {'✅' if email_sent else '❌'}"
            )

            self._save_to_excel(winner_data)

            if is_new and self.bot and self.admin_chat_id:
                self._notify_new_winner(
                    contract_number, winner, contract_url, email_sent, email_status
                )

            return 1 if is_new else 0

        except Exception as e:
            logger.debug(f"[{contract_number}] — Ошибка: {e}")
            return 0

    def _notify_new_winner(
        self,
        contract_number: str,
        winner: WinnerInfo,
        contract_url: str,
        email_sent: bool = False,
        email_status: str = "",
    ):
        """Добавляет уведомление в очередь"""
        try:
            from bot.user_manager import _notification_queue

            _notification_queue.put_nowait(
                {
                    "type": "sout_winner",
                    "contract_number": contract_number,
                    "organization": winner.organization,
                    "email": winner.email,
                    "phone": winner.phone,
                    "contract_url": contract_url,
                    "email_sent": email_sent,
                    "email_status": email_status,
                    "admin_chat_id": self.admin_chat_id,
                }
            )

            logger.info(f"  Уведомление в очереди: {contract_number}")

        except Exception as e:
            logger.error(f"  Ошибка добавления в очередь: {e}")

    def _save_to_excel(self, winner_data: Dict[str, Any]):
        """Сохраняет победителя в Excel"""
        try:
            record = {
                "№ п/п": None,
                "Ссылка на контракт": winner_data["contract_url"],
                "Дата размещения": winner_data["publish_date"],
                "Поставщик": winner_data["organization"],
                "Почта": winner_data["email"],
                "Отправлено": winner_data.get("email_sent", "нет"),
                "Статус отправки": winner_data.get("email_status", ""),
                "Дата отправки": winner_data.get("email_date", ""),
            }

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(self.excel_manager.add_record, record)
                try:
                    future.result(timeout=10)
                except concurrent.futures.TimeoutError:
                    logger.error(f"  Таймаут Excel")

        except Exception as e:
            logger.error(f"  Excel ошибка: {e}")

    def run_parallel(
        self, max_pages: Optional[int] = None, max_workers: Optional[int] = None
    ) -> Dict[str, Any]:
        """Парсинг с настраиваемой производительностью"""
        max_pages_val: int = max_pages or getattr(settings, "max_parse_pages_sout", 100)
        max_workers_val: int = max_workers or getattr(settings, "max_workers_sout", 5)

        request_delay = getattr(settings, "request_delay_seconds", 6)

        contract_delay_min = getattr(settings, "delay_between_contracts_min", 3.0)
        contract_delay_max = getattr(settings, "delay_between_contracts_max", 5.0)

        page_delay_min = getattr(settings, "delay_between_pages_min", 1.0)
        page_delay_max = getattr(settings, "delay_between_pages_max", 2.0)

        logger.info("=== ПАРСИНГ СОУТ ПОБЕДИТЕЛЕЙ v1.2 ===")
        logger.info(f"   ОКПД2: {self.OKPD2_CODE}")
        logger.info(f"   Период: {self.SEARCH_DAYS} дней")
        logger.info(f"   Потоков: {max_workers_val}, Страниц: {max_pages_val}")
        logger.info(f"   Задержка запросов: {request_delay}с")
        logger.info(
            f"   Задержка контрактов: {contract_delay_min}-{contract_delay_max}с"
        )
        logger.info(f"   Задержка страниц: {page_delay_min}-{page_delay_max}с")
        logger.info(
            f"   Email КП: {'ВКЛЮЧЕНО' if settings.email_send_enabled else 'ОТКЛЮЧЕНО'}"
        )

        self.found_winners = []
        self.session_processed = 0
        self.session_found = 0
        self.session_emails_sent = 0
        self.session_emails_failed = 0

        start_time = time.time()
        contracts = self.search_contracts(max_pages=max_pages_val)
        search_time = time.time() - start_time

        if not contracts:
            logger.info("Контракты не найдены")
            return {
                "total_found": 0,
                "processed": 0,
                "errors": 0,
                "new_today": self.sout_cache.get_stats().get("new_today", 0),
                "excel_file": "unknown",
                "search_time_sec": search_time,
                "excel_url": None,
                "emails_sent": 0,
                "emails_failed": 0,
            }

        logger.info(f"Найдено {len(contracts)} контрактов за {search_time:.1f} сек")

        total_found = 0
        processed = 0
        errors = 0

        with concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers_val
        ) as executor:
            futures = {
                executor.submit(self.process_contract, contract): contract
                for contract in contracts
            }

            for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
                try:
                    result = future.result(timeout=60)
                    if result:
                        total_found += 1

                    if i % 10 == 0 or i == len(contracts):
                        elapsed = time.time() - start_time
                        speed = i / elapsed if elapsed > 0 else 0
                        logger.info(
                            f"   Прогресс: {i}/{len(contracts)} | "
                            f"Победителей: {total_found} | "
                            f"КП отправлено: {self.session_emails_sent} | "
                            f"Скорость: {speed:.2f} контр/сек | "
                            f"429 подряд: {self._consecutive_429}"
                        )

                except Exception as e:
                    errors += 1
                    failed_contract: ContractResult = futures[future]
                    logger.error(f"[{failed_contract.contract_number}] Ошибка: {e}")

        # Сохранение на Яндекс.Диск
        public_url = None
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            public_url = loop.run_until_complete(self.excel_manager.force_save())
            loop.close()
            if public_url:
                logger.info(f"Публичная ссылка: {public_url}")
        except Exception as e:
            logger.error(f"Ошибка сохранения на Яндекс.Диск: {e}")

        cache_stats = self.sout_cache.get_stats()
        total_time = time.time() - start_time
        email_stats = get_email_stats()

        logger.info(
            f"ЗАВЕРШЕНО: {self.session_processed} проверено, {total_found} победителей"
        )
        logger.info(
            f"   КП отправлено: {self.session_emails_sent}, ошибок: {self.session_emails_failed}"
        )
        logger.info(f"   Всего отправлено за всё время: {email_stats['total_sent']}")
        logger.info(f"   Время: {total_time:.1f}с, Ошибок 429: {self._consecutive_429}")

        return {
            "total_found": total_found,
            "processed": self.session_processed,
            "errors": errors,
            "new_today": cache_stats.get("new_today", 0),
            "excel_file": self.excel_manager.get_stats().get("file", "unknown"),
            "excel_url": public_url,
            "search_time_sec": search_time,
            "total_time_sec": total_time,
            "emails_sent": self.session_emails_sent,
            "emails_failed": self.session_emails_failed,
            "emails_total_all_time": email_stats["total_sent"],
        }
        
    def _is_anubis_challenge(self, html: str) -> bool:
        """Проверяет, является ли ответ challenge-страницей Anubis."""
        if not html:
            return False
        return (
            "anubis_challenge" in html
            or "Проверяем, что вы не робот" in html
            or "Не удалось подтвердить, что запрос выполнен пользователем" in html
        )

    def _solve_anubis(self, html: str, original_url: str) -> bool:
        """Решает Anubis challenge и получает auth-куку. Возвращает True при успехе."""
        try:
            soup = BeautifulSoup(html, "html.parser")
            
            challenge_tag = soup.find("script", id="anubis_challenge")
            if not challenge_tag or not challenge_tag.string:
                logger.warning("[Anubis] Нет anubis_challenge в HTML")
                return False
            
            data = json.loads(challenge_tag.string)
            rules = data.get("rules", {})
            ch = data.get("challenge", {})
            
            difficulty = int(rules.get("difficulty", 5))
            random_data = ch.get("randomData", "")
            challenge_id = ch.get("id", "")
            
            base_prefix_tag = soup.find("script", id="anubis_base_prefix")
            base_prefix = ""
            if base_prefix_tag and base_prefix_tag.string:
                try:
                    base_prefix = json.loads(base_prefix_tag.string)
                except Exception:
                    base_prefix = base_prefix_tag.string.strip('"')
            
            logger.info(f"[Anubis] Решаю PoW (difficulty={difficulty})...")
            
            target = "0" * difficulty
            prefix = random_data.encode("utf-8")
            nonce = 0
            started = time.time()
            
            while True:
                h = hashlib.sha256(prefix + str(nonce).encode("utf-8")).hexdigest()
                if h.startswith(target):
                    elapsed = time.time() - started
                    logger.info(f"[Anubis] PoW решён за {elapsed:.2f}с | nonce={nonce}")
                    break
                nonce += 1
                if nonce % 500_000 == 0:
                    logger.debug(f"[Anubis] ...{nonce:,} попыток")
            
            elapsed_ms = int(elapsed * 1000)
            
            pass_url = urljoin(
                "https://zakupki.gov.ru",
                f"{base_prefix.rstrip('/')}/.within.website/x/cmd/anubis/api/pass-challenge",
            )
            
            params = {
                "id": challenge_id,
                "response": h,
                "nonce": str(nonce),
                "redir": "/",
                "elapsedTime": str(elapsed_ms),
                "method": "fast",
            }
            
            headers = {
                "User-Agent": self.session.headers.get("User-Agent", ""),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": "https://zakupki.gov.ru/",  # Только ASCII
                "Origin": "https://zakupki.gov.ru",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-User": "?1",
            }
            
            r = self.session.get(pass_url, params=params, headers=headers, timeout=30, allow_redirects=False)
            
            if r.status_code in (301, 302, 303, 307, 308):
                logger.info("[Anubis] Challenge пройден, auth-кука получена")
                return True
            
            logger.warning(f"[Anubis] Не удалось пройти challenge: HTTP {r.status_code}")
            return False
            
        except Exception as e:
            logger.error(f"[Anubis] Ошибка при решении challenge: {e}")
            return False


def create_sout_parser(
    excel_manager: SoutExcelManager,
    sout_cache: SoutCache,
    bot: Any = None,
    admin_chat_id: Optional[str] = None,
):
    """Фабричная функция для создания парсера СОУТ"""
    return SoutParser(
        excel_manager=excel_manager,
        sout_cache=sout_cache,
        bot=bot,
        admin_chat_id=admin_chat_id,
    )
