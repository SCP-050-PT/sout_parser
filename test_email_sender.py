import os
from pathlib import Path

# === ПРОВЕРКА .env ===
base_dir = Path(__file__).parent
env_file = base_dir / ".env"

print("=" * 60)
print("🔍 ОТЛАДКА .env")
print("=" * 60)
print(f"Текущая папка: {os.getcwd()}")
print(f"BASE_DIR: {base_dir}")
print(f".env путь: {env_file}")
print(f".env существует: {env_file.exists()}")

if env_file.exists():
    print(f"\n📄 Содержимое .env (только SMTP/EMAIL):")
    with open(env_file, "r", encoding="utf-8") as f:
        for line in f:
            if "SMTP" in line or "EMAIL" in line:
                print(f"   {line.strip()}")

# === ПРОВЕРКА ЧТЕНИЯ ЧЕРЕЗ PYTHON-DOTENV ===
try:
    from dotenv import load_dotenv

    load_dotenv(env_file, override=True)
    print(f"\n✅ python-dotenv загружен")
    print(
        f"   EMAIL_SEND_ENABLED из os.environ: {os.environ.get('EMAIL_SEND_ENABLED', 'НЕТ')}"
    )
except ImportError:
    print(f"\n⚠️ python-dotenv не установлен")

print("=" * 60)
"""
Тестовый скрипт для проверки отправки КП победителям
Укажи свои тестовые email'ы в списке TEST_EMAILS ниже
"""

import sys
import os

# Добавляем корень проекта в путь
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.email_sender import send_email, get_email_stats, load_sent_db
from config.settings import settings
from loguru import logger

# === НАСТРОЙ ТЕСТОВЫЕ EMAIL'ы ЗДЕСЬ ===
TEST_EMAILS = [
    "Corp@acesafety.ru",
]

# Название тестовой организации (для логов)
TEST_ORG_NAME = "ООО Тестовый Поставщик СОУТ"


def test_single_email(email: str):
    """Отправить тестовое КП на один email"""
    print(f"\n{'='*60}")
    print(f"📧 Тестовая отправка на: {email}")
    print(f"{'='*60}")

    # Проверяем настройки
    print(f"\n🔧 Проверка настроек SMTP:")
    print(f"   Сервер:  {settings.smtp_host}")
    print(f"   Порт:    {settings.smtp_port}")
    print(f"   Логин:   {settings.smtp_login}")
    print(f"   Пароль:  {'✅ Установлен' if settings.smtp_password else '❌ ПУСТОЙ!'}")
    print(f"   Отправка включена: {settings.email_send_enabled}")

    if not settings.smtp_password:
        print("\n❌ ОШИБКА: SMTP_PASSWORD не задан в .env!")
        return False

    # Проверяем, не отправляли ли ранее
    db = load_sent_db()
    if email in db:
        print(f"\n⚠️  Этот email уже в базе отправленных!")
        print(f"   Последняя отправка: {db[email]}")
        print(f"   Будет проверена задержка {settings.email_resend_days} дней...")

    # Отправляем
    print(f"\n📤 Отправка письма...")
    success, status = send_email(to_email=email, org_name=TEST_ORG_NAME)

    if success:
        print(f"\n✅ УСПЕХ! Письмо отправлено")
        print(f"   Статус: {status}")
    else:
        print(f"\n❌ ОШИБКА: {status}")

    return success


def test_multiple_emails():
    """Отправить тестовые КП на все email'ы из списка"""
    print(f"\n{'#'*60}")
    print(f"# 🧪 ТЕСТ ОТПРАВКИ КП ПОБЕДИТЕЛЯМ (СОУТ)")
    print(f"#{'#'*60}")

    # Проверяем, что список не пустой
    if not TEST_EMAILS or TEST_EMAILS[0].startswith("tvoemail"):
        print("\n❌ ОШИБКА: Не настроены тестовые email'ы!")
        print("   Открой файл test_email_sender.py и замени:")
        print('   TEST_EMAILS = ["tvoemail@mail.ru"]')
        print("   на:")
        print('   TEST_EMAILS = ["tvoy_realnyy_email@mail.ru"]')
        return

    # Статистика до отправки
    stats_before = get_email_stats()
    print(f"\n📊 Статистика ДО теста:")
    print(f"   Всего отправлено: {stats_before['total_sent']}")
    print(f"   Сегодня: {stats_before['sent_today']}")

    # Отправляем на каждый email
    results = []
    for email in TEST_EMAILS:
        if email.strip():  # пропускаем пустые строки
            success = test_single_email(email.strip())
            results.append((email, success))

    # Итоговая статистика
    print(f"\n{'='*60}")
    print(f"📊 ИТОГИ ТЕСТА:")
    print(f"{'='*60}")

    stats_after = get_email_stats()
    print(f"\nОтправлено успешно: {sum(1 for _, s in results if s)}/{len(results)}")
    print(
        f"Всего в базе: {stats_after['total_sent']} (было {stats_before['total_sent']})"
    )
    print(f"Сегодня: {stats_after['sent_today']}")

    print(f"\n📋 Результаты по email:")
    for email, success in results:
        status = "✅ OK" if success else "❌ FAIL"
        print(f"   {status} {email}")

    # Советы
    print(f"\n💡 Что проверить:")
    print(f"   1. Проверь входящие на тестовых email'ах")
    print(f"   2. Если письмо в спам — жди настройки DKIM")
    print(f"   3. Если ошибка авторизации — проверь пароль в .env")
    print(f"   4. База отправленных: data/sent_emails.json")


def reset_test_email(email: str):
    """Удалить email из базы отправленных (для повторного теста)"""
    from src.email_sender import save_sent_db

    db = load_sent_db()
    if email in db:
        del db[email]
        save_sent_db(db)
        print(f"✅ Email {email} удалён из базы. Можно отправлять повторно.")
    else:
        print(f"ℹ️ Email {email} не найден в базе.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Тест отправки КП победителям")
    parser.add_argument(
        "--reset",
        metavar="EMAIL",
        help="Удалить email из базы отправленных для повторного теста",
    )
    args = parser.parse_args()

    if args.reset:
        reset_test_email(args.reset)
    else:
        test_multiple_emails()
