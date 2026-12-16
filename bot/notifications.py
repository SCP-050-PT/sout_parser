"""
Модуль уведомлений для Telegram бота парсера СОУТ.
Версия: Только победители СОУТ (без артефактов отказов/уклонистов)
"""

import asyncio
from datetime import datetime
from typing import Optional

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger

from config import settings, user_db


async def send_sout_winner_notification(
    bot: Bot,
    contract_number: str,
    organization: str,
    email: str,
    phone: str,
    contract_url: str,
    chat_id: str,
):
    """
    Отправляет уведомление о новом победителе СОУТ.
    """
    try:
        message_lines = [
            "🏆 <b>НОВЫЙ ПОБЕДИТЕЛЬ СОУТ!</b>",
            "",
            f"📋 Контракт: {contract_number}",
            f"🏢 Поставщик: {organization}",
            f"📧 Email: {email or 'нет'}",
            f"📞 Телефон: {phone or 'нет'}",
            f"🔗 Ссылка: {contract_url}",
        ]

        message = "\n".join(message_lines)

        keyboard = None
        if contract_url:
            keyboard = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📄 Открыть контракт", url=contract_url)]]
            )

        await bot.send_message(
            chat_id=int(chat_id),
            text=message,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=False,
        )

        logger.info(
            f"✅ Уведомление о победителе отправлено {chat_id}: {organization[:50]}"
        )

    except Exception as e:
        logger.error(f"❌ Ошибка отправки уведомления о победителе: {e}")


async def send_parsing_complete_notification(
    bot: Bot,
    admin_chat_id: str,
    stats: dict,
    excel_url: Optional[str] = None,
):
    """
    Отправляет уведомление о завершении парсинга ВСЕМ пользователям.
    """

    users = user_db.get_active_users()
    current_time = datetime.now().strftime("%d.%m.%Y %H:%M")

    message_lines = [
        "✅ <b>Парсинг СОУТ завершён!</b>",
        "",
        f"⏰ Время: {current_time}",
        f"📊 Обработано контрактов: {stats.get('processed', 0)}",
        f"🏆 Найдено победителей: {stats.get('total_found', 0)}",
        f"📅 Новых сегодня: {stats.get('new_today', 0)}",
    ]

    if stats.get("errors", 0) > 0:
        message_lines.append(f"⚠️ Ошибок: {stats.get('errors', 0)}")

    message_lines.append(f"⏱ Время работы: {stats.get('total_time_sec', 0):.1f} сек")

    if excel_url:
        message_lines.append("")
        message_lines.append("📁 Отчёт доступен на Яндекс.Диске")

    message = "\n".join(message_lines)

    keyboard = None
    if excel_url and "yadi.sk/d/" in excel_url:
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📁 Файл на Яндекс.Диске", url=excel_url)]]
        )

    sent_count = 0

    try:
        await bot.send_message(
            chat_id=int(admin_chat_id),
            text=message,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=False,
        )
        sent_count += 1
        logger.info(f"✅ Уведомление о завершении отправлено админу {admin_chat_id}")
    except Exception as e:
        logger.error(f"❌ Ошибка отправки админу: {e}")

    for user in users:
        chat_id = user.get("chat_id")
        if not chat_id:
            continue

        if str(chat_id) == str(admin_chat_id):
            continue

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=message,
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=False,
            )
            sent_count += 1
            logger.info(f"✅ Уведомление о завершении отправлено {chat_id}")
        except Exception as e:
            logger.error(f"❌ Ошибка отправки пользователю {chat_id}: {e}")

    logger.info(f"📨 Рассылка о завершении парсинга: {sent_count} получателей")
    return sent_count


async def send_parsing_start_notification(bot: Bot, admin_chat_id: str):
    """
    Отправляет уведомление о запуске парсера всем активным пользователям + админу.
    """

    users = user_db.get_active_users()
    current_time = datetime.now().strftime("%d.%m.%Y %H:%M")

    message = (
        f"🚀 <b>Парсер СОУТ запущен!</b>\n\n"
        f"⏰ Время запуска: {current_time}\n"
        f"🔍 Начинаю поиск победителей по СОУТ...\n\n"
        f"Ожидайте уведомлений о найденных контрактах."
    )

    sent_count = 0

    try:
        await bot.send_message(
            chat_id=int(admin_chat_id),
            text=message,
            parse_mode="HTML",
        )
        sent_count += 1
        logger.info(f"✅ Уведомление о запуске отправлено админу {admin_chat_id}")
    except Exception as e:
        logger.error(f"❌ Ошибка отправки админу: {e}")

    for user in users:
        chat_id = user.get("chat_id")
        if not chat_id:
            continue

        if str(chat_id) == str(admin_chat_id):
            continue

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=message,
                parse_mode="HTML",
            )
            sent_count += 1
            logger.info(f"✅ Уведомление о запуске отправлено {chat_id}")
        except Exception as e:
            logger.error(f"❌ Ошибка отправки пользователю {chat_id}: {e}")

    logger.info(f"📨 Рассылка о запуске завершена: {sent_count} получателей")
    return sent_count


async def send_welcome_message(bot: Bot, chat_id: int, is_approved: bool = False):
    """Отправляет приветственное сообщение"""
    if is_approved:
        text = (
            "👋 <b>Добро пожаловать в ZakupkiParser!</b>\n\n"
            "✅ Ваша заявка одобрена.\n\n"
            "<b>Как это работает:</b>\n"
            "1. Нажмите 📅 Ввести даты\n"
            "2. Нажмите ▶️ Запустить парсинг\n"
            "3. Получите уведомление, если найдены победители\n\n"
            "Результаты сохраняются в Excel на Яндекс.Диске."
        )
    else:
        text = (
            "👋 <b>Добро пожаловать!</b>\n\n"
            "⏳ Ваша заявка отправлена администратору.\n"
            f"Ваш ID: <code>{chat_id}</code>\n\n"
            "Ожидайте подтверждения."
        )

    await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")


async def send_admin_notification(bot: Bot, user_data: dict):
    """Отправляет админу уведомление о новой заявке"""
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Одобрить", callback_data=f"approve_{user_data['chat_id']}"
                ),
                InlineKeyboardButton(
                    "❌ Отклонить", callback_data=f"reject_{user_data['chat_id']}"
                ),
            ]
        ]
    )

    text = (
        "🆕 <b>Новая заявка на доступ!</b>\n\n"
        f"ID: <code>{user_data['chat_id']}</code>\n"
        f"Username: @{user_data.get('username', 'нет')}\n"
        f"Имя: {user_data.get('first_name', '')} {user_data.get('last_name', '')}\n"
        f"Время: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    )

    await bot.send_message(
        chat_id=int(settings.admin_chat_id),
        text=text,
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def broadcast_message(bot: Bot, text: str, exclude_admin: bool = False):
    """Рассылка сообщения всем активным пользователям"""

    users = user_db.get_active_users()

    sent = 0
    failed = 0

    for user in users:
        chat_id = user["chat_id"]

        if exclude_admin and str(chat_id) == str(settings.admin_chat_id):
            continue

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=f"📢 <b>Сообщение от админа:</b>\n\n{text}",
                parse_mode="HTML",
            )
            sent += 1
        except Exception as e:
            logger.error(f"Не удалось отправить {chat_id}: {e}")
            failed += 1

    logger.info(f"Рассылка завершена: {sent} успешно, {failed} ошибок")
    return sent, failed
