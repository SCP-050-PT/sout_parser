"""
Клавиатуры для Telegram бота.
Версия: Автоматический режим (упрощенное меню)
"""

from telegram import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)


# ============================================================================
# КОНСТАНТЫ
# ============================================================================


class Buttons:
    """Тексты кнопок главного меню"""
    SETTINGS = "⚙️ Текущие настройки"
    NOTIFICATIONS = "🔔 Уведомления"
    FILE = "📁 Файл на Диске"
    ADMIN_PANEL = "👥 Админ-панель"
    BACK = "🔙 Назад"


# ============================================================================
# РЕПЛИ-КЛАВИАТУРЫ
# ============================================================================


def get_main_menu(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """
    Главное меню.
    
    Args:
        is_admin: Если True — показывает меню админа (2x2), иначе меню пользователя (1x3)
    """
    if is_admin:
        # Меню Админа: 2 колонки, 2 строки
        keyboard = [
            [Buttons.SETTINGS, Buttons.FILE],
            [Buttons.ADMIN_PANEL, Buttons.NOTIFICATIONS]
        ]
    else:
        # Меню Пользователя: 1 колонка, 3 строки
        keyboard = [
            [Buttons.SETTINGS],
            [Buttons.FILE],
            [Buttons.NOTIFICATIONS]
        ]

    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=False)


def get_back_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура только с кнопкой 'Назад'"""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(Buttons.BACK)]], resize_keyboard=True, one_time_keyboard=True
    )


def get_empty_keyboard() -> ReplyKeyboardMarkup:
    """Скрывает клавиатуру"""
    return ReplyKeyboardMarkup([[]], resize_keyboard=True)


# ============================================================================
# INLINE-КЛАВИАТУРЫ (для админ-панели и уведомлений)
# ============================================================================


def get_approval_inline(chat_id: int) -> InlineKeyboardMarkup:
    """Кнопки одобрения/отклонения заявки"""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{chat_id}"),
                InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{chat_id}"),
            ]
        ]
    )


def get_delete_confirm_inline(user_id: int) -> InlineKeyboardMarkup:
    """Подтверждение удаления пользователя"""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🗑 Да, удалить", callback_data=f"delete_{user_id}"
                ),
                InlineKeyboardButton("❌ Отмена", callback_data="admin_cancel"),
            ]
        ]
    )


def get_open_file_inline(file_url: str) -> InlineKeyboardMarkup:
    """Кнопка для открытия файла на Яндекс.Диске"""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("📄 Открыть файл", url=file_url)]]
    )


def get_admin_actions_inline(user_id: int) -> InlineKeyboardMarkup:
    """Полный набор действий админа над пользователем"""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{user_id}"),
                InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{user_id}"),
            ],
            [
                InlineKeyboardButton(
                    "🚫 Заблокировать", callback_data=f"block_{user_id}"
                ),
                InlineKeyboardButton("🗑 Удалить", callback_data=f"delete_{user_id}"),
            ],
        ]
    )


# ============================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================================


def create_inline_button(text: str, callback_data: str) -> InlineKeyboardButton:
    """Фабрика inline-кнопок"""
    return InlineKeyboardButton(text, callback_data=callback_data)


def create_url_button(text: str, url: str) -> InlineKeyboardButton:
    """Фабрика кнопок-ссылок"""
    return InlineKeyboardButton(text, url=url)