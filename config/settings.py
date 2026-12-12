"""
تنظیمات پروژه ابزار بیمه کارکنان فضای سبز.

همه‌ی مقادیر حساس و قابل تغییر از متغیرهای محیطی (یا فایل .env کنار manage.py) خوانده می‌شوند
تا بدون تغییر کد بشود پروژه را روی هر سیستمی اجرا کرد یا کنار سامانه اصلی مستقر کرد.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """بارگذاری ساده‌ی فایل .env بدون وابستگی اضافه."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def env(key, default=None):
    return os.environ.get(key, default)


def env_bool(key, default=False):
    return str(env(key, default)).lower() in ("1", "true", "yes", "on")


SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [h for h in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in env("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o]

# برای سوار کردن ابزار زیر یک مسیر از سامانه اصلی (مثلا /insurance/) پشت reverse proxy
FORCE_SCRIPT_NAME = env("DJANGO_SCRIPT_NAME") or None

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "insurance",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# اگر قرار شد داخل iframe سامانه اصلی نمایش داده شود: DJANGO_X_FRAME_OPTIONS=SAMEORIGIN
X_FRAME_OPTIONS = env("DJANGO_X_FRAME_OPTIONS", "DENY")

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "insurance.context_processors.sidebar",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# پیش‌فرض: دیتابیس محلی SQLite. برای اتصال به Postgres (مثلا دیتابیس سامانه اصلی در schema جدا)
# کافیست DB_ENGINE=postgres و بقیه متغیرها را ست کنید (نیاز به نصب psycopg).
if env("DB_ENGINE", "sqlite") == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", "insurance"),
            "USER": env("DB_USER", "postgres"),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "localhost"),
            "PORT": env("DB_PORT", "5432"),
            "OPTIONS": {"options": f"-c search_path={env('DB_SCHEMA', 'public')}"},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / env("SQLITE_NAME", "db.sqlite3"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "fa-ir"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / env("MEDIA_DIR", "media")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "insurance:login"
LOGIN_REDIRECT_URL = "insurance:dashboard"
LOGOUT_REDIRECT_URL = "insurance:login"

DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

# ---------------------------------------------------------------------------
# پیام‌رسان ایتا (از طریق API ایتایار: https://eitaayar.ir)
# اگر توکن خالی باشد، پیام‌ها ارسال نمی‌شوند ولی کامل در لاگ ثبت می‌شوند (حالت شبیه‌سازی).
# ---------------------------------------------------------------------------
EITAA = {
    "TOKEN": env("EITAA_TOKEN", ""),
    "BASE_URL": env("EITAA_BASE_URL", "https://eitaayar.ir/api"),
    "TIMEOUT": int(env("EITAA_TIMEOUT", "20")),
}

# کلید API برای وقتی سامانه اصلی (دات‌نت) بخواهد داده‌ها را به‌صورت JSON بخواند
INTEGRATION_API_KEY = env("INTEGRATION_API_KEY", "")
