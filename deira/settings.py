from pathlib import Path
import os
import dj_database_url
from dotenv import load_dotenv

load_dotenv()


# BASE DIRECTORY

BASE_DIR = Path(__file__).resolve().parent.parent


# SECURITY

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
DEBUG = os.getenv("DEBUG", "False") == "True"

ALLOWED_HOSTS = [
    "127.0.0.1",
    "localhost",
    "deira.shop",
    "www.deira.shop",
    "deira.onrender.com",
]

CSRF_TRUSTED_ORIGINS = [
    "https://deira.onrender.com",
    "https://deira.shop",
    "https://www.deira.shop",
]


# APPLICATIONS

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "cloudinary",
    "cloudinary_storage",
    "store",
]


# MIDDLEWARE

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# URL CONFIGURATION

ROOT_URLCONF = "deira.urls"

WSGI_APPLICATION = "deira.wsgi.application"


# TEMPLATES

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "store.context_processors.cart_count",
                "store.context_processors.address_autocomplete",
            ],
        },
    },
]


# DATABASE

DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            ssl_require=True,
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }


# STATIC FILES

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# MEDIA FILES

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"


# CLOUDINARY

CLOUDINARY_STORAGE = {
    "CLOUD_NAME": os.getenv("CLOUDINARY_CLOUD_NAME", ""),
    "API_KEY": os.getenv("CLOUDINARY_API_KEY", ""),
    "API_SECRET": os.getenv("CLOUDINARY_API_SECRET", ""),
}


# STORAGE

STORAGES = {
    "default": {
        "BACKEND": (
            "cloudinary_storage.storage.MediaCloudinaryStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}


# GEOAPIFY ADDRESS AUTOCOMPLETE

GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "")


# STRIPE ACCOUNT A

STRIPE_SECRET_KEY_A = os.getenv(
    "STRIPE_SECRET_KEY_A", ""
)

STRIPE_PUBLIC_KEY_A = os.getenv(
    "STRIPE_PUBLIC_KEY_A", ""
)

STRIPE_WEBHOOK_SECRET_A = os.getenv(
    "STRIPE_WEBHOOK_SECRET_A", ""
)


# STRIPE ACCOUNT B

STRIPE_SECRET_KEY_B = os.getenv(
    "STRIPE_SECRET_KEY_B", ""
)

STRIPE_PUBLIC_KEY_B = os.getenv(
    "STRIPE_PUBLIC_KEY_B", ""
)

STRIPE_WEBHOOK_SECRET_B = os.getenv(
    "STRIPE_WEBHOOK_SECRET_B", ""
)


# PAYPAL

PAYPAL_CLIENT_ID = os.getenv(
    "PAYPAL_CLIENT_ID", ""
)

PAYPAL_CLIENT_SECRET = os.getenv(
    "PAYPAL_CLIENT_SECRET", ""
)

PAYPAL_MODE = os.getenv(
    "PAYPAL_MODE", "live"
)


# SQUARE

SQUARE_ACCESS_TOKEN = os.getenv(
    "SQUARE_ACCESS_TOKEN", ""
)

SQUARE_LOCATION_ID = os.getenv(
    "SQUARE_LOCATION_ID", ""
)

SQUARE_ENVIRONMENT = os.getenv(
    "SQUARE_ENVIRONMENT", "production"
)


# RESEND EMAIL CONFIGURATION

RESEND_API_KEY = os.getenv(
    "RESEND_API_KEY", ""
)

DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL",
    "DEIRA <orders@deira.shop>"
)


# LOCALISATION

LANGUAGE_CODE = "en-gb"

TIME_ZONE = "Europe/London"

USE_I18N = True
USE_TZ = True


# PRODUCTION SECURITY

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = (
        "HTTP_X_FORWARDED_PROTO",
        "https"
    )

    SECURE_SSL_REDIRECT = True

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    SECURE_CONTENT_TYPE_NOSNIFF = True


# LOGGING

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,

    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },

    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },

        "store": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}