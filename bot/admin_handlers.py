# bot/admin_handlers.py
"""
Админ-панель для управления пользователями.
Версия: с просмотром всех пользователей и удалением
"""

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ContextTypes,
    CommandHandler,
    CallbackQueryHandler,
)
from loguru import logger

from config import settings, user_db 


# ============================================================================
# КОМАНДЫ АДМИН-ПАНЕЛИ
# ============================================================================


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Главная команда /admin"""
    try:
        if update.effective_chat is None:
            return
        chat_id = update.effective_chat.id
        admin_id = str(settings.admin_chat_id).strip()

        if str(chat_id) != admin_id:
            logger.warning(f"❌ Неавторизованный доступ к /admin от {chat_id}")
            await update.message.reply_text("❌ У вас нет доступа.")
            return

        # Статистика
        all_users = user_db.get_all_users() or []
        pending = [u for u in all_users if u.get("status") == "pending"]
        active = [u for u in all_users if u.get("status") == "active"]
        blocked = [u for u in all_users if u.get("status") == "blocked"]

        text = (
            f"🔐 <b>Админ-панель</b>\n\n"
            f"📊 <b>Статистика:</b>\n"
            f"⏳ Ожидают: <b>{len(pending)}</b>\n"
            f"✅ Активны: <b>{len(active)}</b>\n"
            f"❌ Заблокированы: <b>{len(blocked)}</b>\n"
            f"📊 <b>Всего: {len(all_users)}</b>\n\n"
            f"Выберите действие:"
        )

        keyboard = [
            [InlineKeyboardButton("⏳ Заявки", callback_data="admin_pending")],
            [InlineKeyboardButton("✅ Активные", callback_data="admin_active")],
            [
                InlineKeyboardButton(
                    "👥 Все пользователи", callback_data="admin_all_users"
                )
            ],
            [InlineKeyboardButton("🔍 Найти", callback_data="admin_find")],
            [InlineKeyboardButton("🔙 Назад", callback_data="admin_back")],
        ]

        await update.message.reply_text(
            text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard)
        )

    except Exception as e:
        logger.error(f"💥 Ошибка в /admin: {e}", exc_info=True)
        await update.message.reply_text(
            f"❌ Ошибка: <code>{str(e)[:100]}</code>", parse_mode="HTML"
        )


async def admin_pending_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает заявки на рассмотрении"""
    try:
        query = update.callback_query
        await query.answer()

        pending = user_db.get_pending_users() or []

        if not pending:
            await query.edit_message_text(
                "⏳ Нет заявок на рассмотрении.\n\n/admin — вернуться",
                parse_mode="HTML",
            )
            return

        # Ограничиваем количество заявок для показа (защита от флуда)
        max_show = 10
        show_pending = pending[:max_show]

        for user in show_pending:
            try:
                text = (
                    f"👤 <b>Новая заявка</b>\n\n"
                    f"Имя: {user.get('first_name','')} {user.get('last_name','')}\n"
                    f"Username: @{user.get('username','нет')}\n"
                    f"🆔 ID: <code>{user.get('chat_id','N/A')}</code>\n"
                    f"📅 Дата: {user.get('created_at','неизвестно')}\n"
                )
                keyboard = [
                    [
                        InlineKeyboardButton(
                            "✅ Одобрить", callback_data=f"approve_{user['chat_id']}"
                        ),
                        InlineKeyboardButton(
                            "❌ Отклонить", callback_data=f"reject_{user['chat_id']}"
                        ),
                    ]
                ]
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(keyboard),
                )
            except Exception as e:
                logger.error(f"Ошибка отправки заявки: {e}")
                continue

        extra_msg = (
            f"\n(и ещё {len(pending) - max_show})" if len(pending) > max_show else ""
        )
        await query.edit_message_text(
            f"Показано {len(show_pending)} из {len(pending)} заявок.{extra_msg}\n\n/admin — вернуться",
            parse_mode="HTML",
        )

    except Exception as e:
        logger.error(f"💥 Ошибка в admin_pending: {e}", exc_info=True)
        await update.callback_query.answer("❌ Ошибка", show_alert=True)


async def admin_all_users_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает ВСЕХ пользователей с возможностью удаления"""
    try:
        query = update.callback_query
        await query.answer()

        all_users = user_db.get_all_users() or []

        if not all_users:
            await query.edit_message_text(
                "👥 Нет пользователей в базе.\n\n/admin — вернуться", parse_mode="HTML"
            )
            return

        # Показываем по 10 пользователей за раз
        page = 1
        users_per_page = 10
        total_pages = (len(all_users) + users_per_page - 1) // users_per_page

        await show_users_page(query, all_users, page, users_per_page, total_pages)

    except Exception as e:
        logger.error(f"💥 Ошибка в admin_all_users: {e}", exc_info=True)
        await update.callback_query.answer("❌ Ошибка", show_alert=True)


async def show_users_page(query, users, page, users_per_page, total_pages):
    """Показывает страницу пользователей"""
    start_idx = (page - 1) * users_per_page
    end_idx = min(start_idx + users_per_page, len(users))
    page_users = users[start_idx:end_idx]

    text = f"👥 <b>Все пользователи</b> (стр. {page}/{total_pages})\n\n"

    keyboard = []

    for user in page_users:
        status_icon = {"active": "✅", "pending": "⏳", "blocked": "❌"}.get(
            user.get("status", "unknown"), "❓"
        )

        username = user.get("username", "нет")
        if username and username != "нет":
            username = f"@{username}"

        text += f"{status_icon} <b>{user.get('first_name', '')} {user.get('last_name', '')}</b>\n"
        text += f"   ID: <code>{user.get('chat_id', 'N/A')}</code> | {username}\n"
        text += f"   Статус: {user.get('status', 'unknown')}\n\n"

        # Кнопка удаления для каждого пользователя
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"🗑 {user.get('chat_id')}",
                    callback_data=f"delete_confirm_{user['chat_id']}",
                )
            ]
        )

    # Кнопки навигации
    nav_buttons = []
    if page > 1:
        nav_buttons.append(
            InlineKeyboardButton("⬅️ Назад", callback_data=f"admin_users_page_{page-1}")
        )
    if page < total_pages:
        nav_buttons.append(
            InlineKeyboardButton("Вперёд ➡️", callback_data=f"admin_users_page_{page+1}")
        )

    if nav_buttons:
        keyboard.append(nav_buttons)

    keyboard.append([InlineKeyboardButton("🔙 В админку", callback_data="admin_back")])

    await query.edit_message_text(
        text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def admin_users_page_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка навигации по страницам пользователей"""
    try:
        query = update.callback_query
        await query.answer()

        # Извлекаем номер страницы из callback_data
        page = int(query.data.split("_")[-1])

        all_users = user_db.get_all_users() or []
        users_per_page = 10
        total_pages = (len(all_users) + users_per_page - 1) // users_per_page

        await show_users_page(query, all_users, page, users_per_page, total_pages)

    except Exception as e:
        logger.error(f"💥 Ошибка навигации: {e}", exc_info=True)
        await update.callback_query.answer("❌ Ошибка", show_alert=True)


async def admin_find_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка кнопки 'Найти' - заглушка для будущей функциональности"""
    try:
        query = update.callback_query
        await query.answer()

        await query.edit_message_text(
            "🔍 <b>Поиск пользователя</b>\n\n"
            "Введите ID пользователя или @username:\n"
            "<i>(функция в разработке)</i>\n\n"
            "/admin — вернуться",
            parse_mode="HTML",
        )

    except Exception as e:
        logger.error(f"💥 Ошибка в admin_find: {e}", exc_info=True)
        await update.callback_query.answer("❌ Ошибка", show_alert=True)


async def admin_delete_confirm_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Подтверждение удаления пользователя"""
    try:
        query = update.callback_query
        await query.answer()

        # Извлекаем ID пользователя из callback_data
        user_id = int(query.data.split("_")[-1])

        # Проверка: админ не может удалить самого себя
        admin_id = str(settings.admin_chat_id).strip()
        if str(user_id) == admin_id:
            await query.edit_message_text(
                "❌ <b>Нельзя удалить самого себя!</b>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "🔙 Назад", callback_data="admin_all_users"
                            )
                        ]
                    ]
                ),
            )
            return

        user = user_db.get_user(user_id)

        if not user:
            await query.edit_message_text("❌ Пользователь не найден!")
            return

        username = user.get("username", "нет")
        if username and username != "нет":
            username = f"@{username}"

        text = (
            f"⚠️ <b>Подтвердите удаление</b>\n\n"
            f"👤 {user.get('first_name', '')} {user.get('last_name', '')}\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"Username: {username}\n"
            f"Статус: {user.get('status', 'unknown')}\n\n"
            f"❗️ Это действие нельзя отменить!\n"
            f"Будут удалены:\n"
            f"• Данные из базы\n"
            f"• Локальные файлы\n"
            f"• Кэш и настройки"
        )

        keyboard = [
            [
                InlineKeyboardButton(
                    "🗑 Да, удалить", callback_data=f"delete_execute_{user_id}"
                ),
                InlineKeyboardButton("❌ Отмена", callback_data="admin_all_users"),
            ]
        ]

        await query.edit_message_text(
            text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard)
        )

    except Exception as e:
        logger.error(f"💥 Ошибка подтверждения удаления: {e}", exc_info=True)
        await update.callback_query.answer("❌ Ошибка", show_alert=True)


async def admin_delete_execute_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Выполнение удаления пользователя"""
    try:
        query = update.callback_query
        await query.answer()

        user_id = int(query.data.split("_")[-1])

        # Удаляем пользователя
        success = user_db.delete_user(user_id)

        if success:
            await query.edit_message_text(
                f"🗑 <b>Пользователь {user_id} удалён!</b>\n\n"
                f"Удалены:\n"
                f"• Запись из базы данных\n"
                f"• Локальные файлы\n"
                f"• Настройки и кэш",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "🔙 К пользователям", callback_data="admin_all_users"
                            )
                        ]
                    ]
                ),
            )
            logger.info(f"✅ Админ удалил пользователя {user_id}")
        else:
            await query.edit_message_text(
                f"❌ Ошибка при удалении пользователя {user_id}",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "🔙 Назад", callback_data="admin_all_users"
                            )
                        ]
                    ]
                ),
            )

    except Exception as e:
        logger.error(f"💥 Ошибка удаления: {e}", exc_info=True)
        await query.edit_message_text(
            f"❌ Ошибка: <code>{str(e)[:200]}</code>", parse_mode="HTML"
        )


async def admin_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка одобрения/отклонения/удаления"""
    try:
        query = update.callback_query
        await query.answer()

        data = query.data
        if "_" not in data:
            return

        action, target_id_str = data.split("_", 1)
        target_id = int(target_id_str)

        if action == "approve":
            success = user_db.approve_user(target_id)

            # ← НОВОЕ: Автонастройка нового пользователя после одобрения
            if success:
                await _configure_new_user(target_id, context)

            msg = (
                f"✅ Пользователь <code>{target_id}</code> одобрен!\nНастройки скопированы от админа."
                if success
                else "❌ Ошибка!"
            )

        elif action == "reject":
            success = user_db.reject_user(target_id)
            msg = (
                f"❌ Пользователь <code>{target_id}</code> отклонен!"
                if success
                else "❌ Ошибка!"
            )
        elif action == "delete":
            # Перенаправляем на подтверждение для консистентности
            await admin_delete_confirm_callback(update, context)
            return
        else:
            msg = "❓ Неизвестное действие"

        await query.edit_message_text(msg, parse_mode="HTML")
        logger.info(f"Админ-действие: {action} пользователя {target_id}")

    except Exception as e:
        logger.error(f"💥 Ошибка в admin_action: {e}", exc_info=True)
        await query.answer("❌ Ошибка обработки", show_alert=True)


# ← НОВАЯ ФУНКЦИЯ: Автонастройка нового пользователя
async def _configure_new_user(chat_id: int, context: ContextTypes.DEFAULT_TYPE = None):
    """Копирует настройки админа новому пользователю"""
    try:
        from datetime import datetime, timedelta

        # Получаем настройки админа
        admin_settings = user_db.get_settings(int(settings.admin_chat_id))

        # Устанавливаем автоматические даты (последние 30 дней)
        today = datetime.now()
        date_from = (today - timedelta(days=30)).strftime("%d.%m.%Y")

        # Новые настройки на основе админа
        new_settings = {
            "date_from": date_from,
            "date_to": today.strftime("%d.%m.%Y"),
            "price_from": admin_settings.get("price_from", 0),
            "price_to": admin_settings.get("price_to", 1_000_000_000),
            "notifications_enabled": True,  # Всегда включаем уведомления
            "search_mode": "updates",  # Только режим обновлений
        }

        # Сохраняем настройки новому пользователю
        user_db.update_settings(chat_id, new_settings)

        logger.info(
            f"✅ Пользователь {chat_id} настроен автоматически (настройки от админа)"
        )

        # Уведомляем нового пользователя
        if context:
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        "✅ <b>Ваша заявка одобрена!</b>\n\n"
                        f"📅 Период поиска: {date_from} — {today.strftime('%d.%m.%Y')}\n"
                        f"💰 Суммы: {new_settings['price_from']} — {new_settings['price_to']} ₽\n"
                        f"🔔 Уведомления: включены\n\n"
                        "Парсинг работает автоматически. "
                        "Вы будете получать уведомления о новых победителях СОУТ."
                    ),
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.error(f"❌ Не удалось уведомить пользователя {chat_id}: {e}")

    except Exception as e:
        logger.error(f"❌ Ошибка автонастройки пользователя {chat_id}: {e}")


async def admin_back_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Возврат в главное меню админа"""
    try:
        query = update.callback_query
        await query.answer()
        await query.edit_message_text("🔙 Возврат в меню")
    except Exception as e:
        logger.error(f"💥 Ошибка в admin_back: {e}", exc_info=True)


# ============================================================================
# РЕГИСТРАЦИЯ ХЕНДЛЕРОВ
# ============================================================================


def get_admin_handlers():
    """Возвращает список обработчиков для админ-панели"""
    return [
        CommandHandler("admin", admin_command),
        CallbackQueryHandler(admin_pending_callback, pattern="^admin_pending$"),
        CallbackQueryHandler(admin_all_users_callback, pattern="^admin_all_users$"),
        CallbackQueryHandler(admin_users_page_callback, pattern="^admin_users_page_"),
        CallbackQueryHandler(admin_find_callback, pattern="^admin_find$"),
        CallbackQueryHandler(admin_delete_confirm_callback, pattern="^delete_confirm_"),
        CallbackQueryHandler(admin_delete_execute_callback, pattern="^delete_execute_"),
        CallbackQueryHandler(
            admin_action_callback, pattern="^(approve|reject|delete)_"
        ),
        CallbackQueryHandler(admin_back_callback, pattern="^admin_back$"),
    ]
