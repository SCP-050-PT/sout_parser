# bot/handlers.py
"""
Обработчики команд Telegram-бота парсера СОУТ.
Версия: Автоматический режим (без ручного ввода дат и сумм)
"""
import sys
from pathlib import Path
from datetime import datetime, timedelta
from loguru import logger
from telegram import Update
from telegram.ext import ContextTypes, CommandHandler, MessageHandler, filters

# Добавляем корень проекта в путь
current_file = Path(__file__).resolve()
project_root = current_file.parent.parent
sys.path.insert(0, str(project_root))

from config import settings, user_db, get_user_settings
from bot.keyboards import get_main_menu, Buttons, get_open_file_inline

# Константа для автоматического периода (14 дней для СОУТ)
AUTO_DAYS_BACK = 14

# ============================================================================
# ОСНОВНЫЕ КОМАНДЫ
# ============================================================================


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка команды /start"""
    # ОТЛАДКА
    logger.info(
        f"=== START CALLED === chat_id={update.effective_chat.id if update.effective_chat else 'None'}"
    )
    print(
        f"=== START CALLED === chat_id={update.effective_chat.id if update.effective_chat else 'None'}"
    )

    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        logger.error("Не удалось получить chat_id")
        return

    user = user_db.get_user(chat_id)

    # Получаем данные пользователя с проверкой на None
    effective_user = update.effective_user
    username = effective_user.username if effective_user else None
    first_name = effective_user.first_name if effective_user else ""
    last_name = effective_user.last_name if effective_user else ""

    # === НОВЫЙ ПОЛЬЗОВАТЕЛЬ ===
    if user is None:
        user_db.add_request(
            chat_id,
            username or "",
            first_name,
            last_name,
        )

        message = update.effective_message
        if message:
            await message.reply_text(
                "👋 <b>Добро пожаловать!</b>\n\n"
                "⏳ Ваша заявка отправлена администратору.\n"
                f"Ваш ID: <code>{chat_id}</code>\n\n"
                "Ожидайте подтверждения.",
                parse_mode="HTML",
                reply_markup=get_main_menu(is_admin=False),
            )

        # Уведомление админу
        try:
            from bot.notifications import send_admin_notification

            await send_admin_notification(
                context.bot,
                {
                    "chat_id": chat_id,
                    "username": username,
                    "first_name": first_name,
                    "last_name": last_name,
                },
            )
            logger.info(f"Новая заявка от {chat_id}")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления админу: {e}")
        return

    # === ЗАБЛОКИРОВАН / ОЖИДАЕТ ===
    if user.get("status") == "blocked":
        message = update.effective_message
        if message:
            await message.reply_text("❌ Доступ заблокирован.")
        return
    if user.get("status") == "pending":
        message = update.effective_message
        if message:
            await message.reply_text("⏳ Заявка на рассмотрении.")
        return

    # === АКТИВНЫЙ ПОЛЬЗОВАТЕЛЬ ===
    is_admin = str(chat_id) == str(settings.admin_chat_id).strip()

    welcome_text = (
        f"👋 <b>Привет!</b>\n\n"
        f"Парсер СОУТ работает автоматически.\n"
        f"Период поиска: последние {AUTO_DAYS_BACK} дней.\n"
        f"ОКПД2: 71.20.19.130"
    )

    message = update.effective_message
    if message:
        await message.reply_text(
            welcome_text,
            parse_mode="HTML",
            reply_markup=get_main_menu(is_admin=is_admin),
        )


def _is_admin(chat_id: int) -> bool:
    """Проверка является ли пользователь админом"""
    return str(chat_id) == str(settings.admin_chat_id).strip()


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка кнопок меню"""
    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        return

    message = update.effective_message
    if not message or not message.text:
        return

    text = message.text

    if not user_db.is_approved(chat_id):
        await message.reply_text("❌ У вас нет доступа. Отправьте /start")
        return

    is_admin = _is_admin(chat_id)

    if text == Buttons.SETTINGS:
        await show_settings(update, context)
    elif text == Buttons.FILE:
        await show_file_link(update, context)
    elif text == Buttons.NOTIFICATIONS:
        await toggle_notifications(update, context)
    elif text == Buttons.ADMIN_PANEL and is_admin:
        # Перенаправление на встроенную админ-панель
        await message.reply_text(
            "Открываю админ-панель...", reply_markup=get_main_menu(is_admin=True)
        )
        await admin_panel_redirect(update, context)
    elif text == Buttons.BACK:
        # Возврат в главное меню
        await message.reply_text(
            "Главное меню:", reply_markup=get_main_menu(is_admin=is_admin)
        )
    else:
        # Неизвестная команда
        await message.reply_text(
            "❓ Неизвестная команда. Используйте меню ниже.",
            reply_markup=get_main_menu(is_admin=is_admin),
        )


# ============================================================================
# ФУНКЦИИ МЕНЮ
# ============================================================================


async def show_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает АВТОМАТИЧЕСКИ рассчитанные настройки"""
    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        return

    message = update.effective_message
    if not message:
        return

    user_settings = get_user_settings(chat_id)
    data = user_settings.get()

    # Автоматический расчет дат
    today = datetime.now()
    date_from = (today - timedelta(days=AUTO_DAYS_BACK)).strftime("%d.%m.%Y")
    date_to = today.strftime("%d.%m.%Y")

    # Статус уведомлений
    notif_status = (
        "🟢 Включены" if data.get("notifications_enabled", True) else "🔴 Выключены"
    )

    text = (
        f"⚙️ <b>Текущие настройки (СОУТ)</b>\n\n"
        f"📅 <b>Период поиска:</b>\n"
        f"{date_from} — {date_to} (автоматически)\n\n"
        f"🔍 <b>ОКПД2:</b> 71.20.19.130\n"
        f"📋 <b>Закон:</b> 44-ФЗ (Реестр контрактов)\n\n"
        f"🔔 <b>Уведомления:</b> {notif_status}\n\n"
        f"<i>Парсинг работает автоматически каждые 5 минут.</i>"
    )

    is_admin = _is_admin(chat_id)
    await message.reply_text(
        text, parse_mode="HTML", reply_markup=get_main_menu(is_admin=is_admin)
    )


async def toggle_notifications(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Переключение уведомлений"""
    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        return

    message = update.effective_message
    if not message:
        return

    user_settings = get_user_settings(chat_id)
    data = user_settings.get()

    current = data.get("notifications_enabled", True)
    new_state = not current
    user_settings.set(notifications_enabled=new_state)

    status_icon = "🟢" if new_state else "🔴"
    status_text = "Включены" if new_state else "Выключены"
    text = f"🔔 Уведомления: {status_icon} {status_text}"

    is_admin = _is_admin(chat_id)
    await message.reply_text(text, reply_markup=get_main_menu(is_admin=is_admin))


async def show_file_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает ссылку на Яндекс.Диск — публичную ссылку на Excel файл отчёта СОУТ"""
    chat_id = update.effective_chat.id if update.effective_chat else None
    if not chat_id:
        return

    message = update.effective_message
    if not message:
        return

    # Получаем публичную ссылку на текущий файл отчёта СОУТ
    yandex_url = None
    try:
        from services.yandex_disk import get_yandex_service
        import asyncio

        yandex = get_yandex_service()
        admin_id = int(settings.admin_chat_id)
        current_date = datetime.now().strftime("%d.%m.%Y")
        filename = f"sout_winners_{current_date}.xlsx"

        # Путь к файлу отчёта (всегда в папке админа для общего доступа)
        remote_path = f"{yandex.BASE_FOLDER}/{admin_id}/{filename}"

        # Проверяем существование файла и получаем публичную ссылку
        if await yandex.exists(remote_path):
            try:
                loop = asyncio.get_event_loop()

                def get_public_link_sync():
                    try:
                        file_meta = yandex.client.get_meta(remote_path)
                        if hasattr(file_meta, "public_url") and file_meta.public_url:
                            return file_meta.public_url

                        yandex.client.publish(remote_path)
                        file_meta = yandex.client.get_meta(remote_path)
                        return getattr(file_meta, "public_url", None)
                    except Exception as e:
                        logger.error(f"Ошибка в синхронном получении ссылки: {e}")
                        return None

                yandex_url = await loop.run_in_executor(None, get_public_link_sync)

                if yandex_url:
                    logger.info(f"Получена публичная ссылка: {yandex_url}")

            except Exception as e:
                logger.error(f"Ошибка получения публичной ссылки: {e}")

        # Если не получилось — fallback на клиентскую ссылку
        if not yandex_url:
            yandex_url = (
                f"https://disk.yandex.ru/client/disk/parser_users/{admin_id}/{filename}"
            )

    except Exception as e:
        logger.error(f"Ошибка получения ссылки на файл: {e}")
        yandex_url = None

    is_admin = _is_admin(chat_id)

    if yandex_url and "yadi.sk" in yandex_url:
        # Публичная ссылка получена — показываем красиво с кнопкой
        await message.reply_text(
            f"📁 <b>Ваш файл отчёта СОУТ:</b>\n\n"
            f"<i>Файл обновляется автоматически после каждого запуска парсинга.</i>\n"
            f"<i>Ссылка действует для всех пользователей.</i>",
            parse_mode="HTML",
            reply_markup=get_open_file_inline(yandex_url),
        )
    elif yandex_url:
        # Ссылка на папку или клиентская ссылка (fallback)
        await message.reply_text(
            f"📁 <b>Отчёт СОУТ на Яндекс.Диске:</b>\n\n"
            f"🔗 {yandex_url}\n\n"
            f"<i>Файл обновляется автоматически после каждого запуска парсинга.</i>",
            parse_mode="HTML",
            reply_markup=get_main_menu(is_admin=is_admin),
        )
    else:
        # Нет ссылки вообще — файл ещё не создан
        await message.reply_text(
            "❌ Файл ещё не создан.\n"
            "Дождитесь первого автоматического запуска парсинга.",
            reply_markup=get_main_menu(is_admin=is_admin),
        )


async def admin_panel_redirect(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Вызывает логику админ-панели (команда /admin)"""
    try:
        from bot.admin_handlers import admin_command

        message = update.effective_message
        if not message:
            logger.error("Нет доступного message в update")
            return

        # Эмулируем сообщение с командой /admin
        fake_update = Update(update_id=update.update_id, message=message)
        await admin_command(fake_update, context)
    except Exception as e:
        logger.error(f"Ошибка вызова админ-панели: {e}")
        message = update.effective_message
        if message:
            await message.reply_text(
                "❌ Ошибка открытия админ-панели. Попробуйте команду /admin"
            )


# ============================================================================
# ОБРАБОТЧИК ОШИБОК
# ============================================================================


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Глобальный обработчик ошибок"""
    logger.error(f"Update {update} caused error {context.error}", exc_info=True)
    if update and isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(
            "❌ Произошла ошибка. Попробуйте позже."
        )


# ============================================================================
# РЕГИСТРАЦИЯ ХЕНДЛЕРОВ
# ============================================================================


def get_all_handlers():
    """Возвращает список всех хендлеров"""
    return [
        CommandHandler("start", start),
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text),
    ]
