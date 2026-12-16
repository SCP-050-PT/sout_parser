"""
Инициализация модуля src
"""

# Парсер СОУТ и связанные классы
from src.sout_parser import (
    SoutParser,
    DailyStats,
    WinnerInfo,
    ContractResult,
    create_sout_parser,
)

# Менеджеры
from src.sout_excel_manager import SoutExcelManager
from src.sout_cache import SoutCache

__all__ = [
    # Парсер СОУТ
    "SoutParser",
    "DailyStats",
    "WinnerInfo",
    "ContractResult",
    "create_sout_parser",
    # Менеджеры
    "SoutExcelManager",
    "SoutCache",
]
