import smtplib
import json
import os
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from config.settings import settings

# Путь к базе отправленных писем
SENT_DB = "data/sent_emails.json"

# Шаблон письма от заказчицы
EMAIL_SUBJECT = "Заключили контракт по СОУТ? Мы готовы выезжать 🔥"

EMAIL_TEMPLATE = """Здравствуйте! Поздравляем с началом оказания услуг по специальной оценке условий труда.

Поможем выполнить выезд на объект и на любые объемы по РФ. Работаем 26 лет — надежный подрядчик крупнейших лабораторий страны.

Быстро, качественно, без нареканий к вам.

Обсудим детали:
📞 89221225564 (Max, ТГ, WhatsApp, звонки)
📧 acesafety@mail.ru"""


def load_sent_db():
    """Загрузить базу отправленных писем"""
    if os.path.exists(SENT_DB):
        with open(SENT_DB, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_sent_db(db):
    """Сохранить базу отправленных писем"""
    os.makedirs(os.path.dirname(SENT_DB), exist_ok=True)
    with open(SENT_DB, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def can_send(email):
    """Проверить, можно ли отправить письмо"""
    if not email or "@" not in email:
        return False, "Невалидный email"

    if not settings.email_send_enabled:
        return False, "Отправка писем отключена в настройках"

    db = load_sent_db()

    if email not in db:
        return True, "OK"

    last_sent_str = db[email].get("date") if isinstance(db[email], dict) else db[email]
    last_sent = datetime.fromisoformat(last_sent_str)
    days_passed = (datetime.now() - last_sent).days

    if days_passed < settings.email_resend_days:
        return (
            False,
            f"Уже отправляли {days_passed} дней назад (минимум {settings.email_resend_days} дней)",
        )

    return True, "OK"


def send_email(to_email, org_name=""):
    """
    Отправить письмо победителю тендера

    Args:
        to_email: Email получателя
        org_name: Название организации

    Returns:
        (success: bool, status: str)
    """
    # Проверка: можно ли отправлять
    can_send_result, reason = can_send(to_email)
    if not can_send_result:
        return False, reason

    try:
        # Формируем письмо
        msg = MIMEMultipart("alternative")
        msg["Subject"] = EMAIL_SUBJECT
        msg["From"] = settings.smtp_login
        msg["To"] = to_email

        text_part = MIMEText(EMAIL_TEMPLATE, "plain", "utf-8")
        msg.attach(text_part)

        # Отправка через SMTP с STARTTLS (порт 2525)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
            server.starttls()
            server.login(settings.smtp_login, settings.smtp_password)
            server.send_message(msg)

        # Сохраняем в базу
        db = load_sent_db()
        db[to_email] = {
            "date": datetime.now().isoformat(),
            "org_name": org_name,
            "subject": EMAIL_SUBJECT,
        }
        save_sent_db(db)

        # Задержка между отправками
        time.sleep(settings.email_send_delay)

        return True, "Успешно отправлено"

    except smtplib.SMTPAuthenticationError:
        return False, "Ошибка авторизации SMTP (проверьте пароль)"
    except smtplib.SMTPRecipientsRefused:
        return False, "Email получателя отклонён сервером"
    except smtplib.SMTPSenderRefused:
        return False, "Email отправителя отклонён сервером"
    except Exception as e:
        return False, f"Ошибка отправки: {str(e)}"


def get_email_stats():
    """Получить статистику отправленных писем"""
    db = load_sent_db()
    total = len(db)
    today_str = datetime.now().strftime("%Y-%m-%d")
    sent_today = sum(
        1
        for v in db.values()
        if isinstance(v, dict) and v.get("date", "").startswith(today_str)
    )

    last_sent = None
    if db:
        dates = [v.get("date", "") for v in db.values() if isinstance(v, dict)]
        if dates:
            last_sent = max(dates)

    return {"total_sent": total, "sent_today": sent_today, "last_sent": last_sent}
