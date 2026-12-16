from pathlib import Path
from pydantic_settings import BaseSettings
from pydantic import Field

BASE_DIR = Path(__file__).parent.parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
USERS_DIR = DATA_DIR / "users"

for directory in [DATA_DIR, LOGS_DIR, USERS_DIR]:
    directory.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    # === Основные настройки ===
    telegram_bot_token: str = Field(alias="TELEGRAM_BOT_TOKEN")
    admin_chat_id: str = Field(alias="ADMIN_CHAT_ID")
    yandex_disk_token: str = Field(alias="YANDEX_DISK_TOKEN")

    # === Прокси ===
    proxy_url: str = Field(default="", alias="PROXY_URL")
    telegram_proxy_url: str = Field(default="", alias="TELEGRAM_PROXY_URL")

    # === Общие настройки ===
    timezone: str = Field(default="Europe/Moscow", alias="TIMEZONE")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # === Парсер СОУТ ===
    max_parse_pages_sout: int = Field(default=50, alias="MAX_PARSE_PAGES_SOUT")
    max_workers_sout: int = Field(default=5, alias="MAX_WORKERS_SOUT")

    # === SMTP для рассылки КП победителям тендеров ===
    smtp_host: str = Field(default="smtp.timeweb.ru", alias="SMTP_HOST")
    smtp_port: int = Field(default=465, alias="SMTP_PORT")
    smtp_login: str = Field(default="info@acesafety.ru", alias="SMTP_LOGIN")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")  # УБРАЛ ХАРДКОД!
    email_send_enabled: bool = Field(
        default=False, alias="EMAIL_SEND_ENABLED"
    )  # default=False для безопасности
    email_send_delay: int = Field(default=5, alias="EMAIL_SEND_DELAY")
    email_resend_days: int = Field(default=7, alias="EMAIL_RESEND_DAYS")

    class Config:
        env_file = BASE_DIR / ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


settings = Settings()
