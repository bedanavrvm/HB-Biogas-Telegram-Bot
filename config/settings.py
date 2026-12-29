"""
Django settings for biogas_bot project.
Production-ready configuration for Render deployment.
"""
import os
import sys
from pathlib import Path
import dj_database_url
from decouple import config
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent
RUNNING_TESTS = 'test' in sys.argv

# SECURITY WARNING: keep the secret key used in production secret!
_DEFAULT_SECRET_KEY = 'django-inchange-me-in-production'
SECRET_KEY = config('DJANGO_SECRET_KEY', default=_DEFAULT_SECRET_KEY)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = config('DEBUG', default=False, cast=bool)
if not DEBUG and not RUNNING_TESTS and (
    SECRET_KEY == _DEFAULT_SECRET_KEY or len(str(SECRET_KEY)) < 50
):
    raise ImproperlyConfigured(
        'DJANGO_SECRET_KEY must be a long, random value when DEBUG=False.'
    )

ALLOWED_HOSTS = [
    host.strip()
    for host in config('ALLOWED_HOSTS', default='localhost,127.0.0.1').split(',')
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in config('CSRF_TRUSTED_ORIGINS', default='').split(',')
    if origin.strip()
]

# Application definition
INSTALLED_APPS = [
    'unfold',
    'unfold.contrib.filters',
    'unfold.contrib.forms',
    'unfold.contrib.inlines',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'allauth',
    'allauth.account',
    'allauth.mfa',
    'allauth.headless',
    'django_htmx',
    'health_check',
    'health_check.db',
    'health_check.storage',
    'health_check.contrib.migrations',
    # Local apps
    'core',
    'origination',
    'requisitions',
    'payments',
    'credit_assessments',
    'hb_operations',
    'portal_lafs',
    'document_signing',
    'portal_legacy',
    'complaint_legacy',
    'qa_tracker',
    'tat_recognition',
    'portal_recognition',
    'portal_fca',
    'report_delivery',
    'ui_review',
    'staff_auth',
    'portal_reminders',
    'complaint_workflow',
    'complaint_conversations',
    'complaint_publications',
    'sheet_publications',
]

# Optional Portal-owned Biogas LAF; upload remains the primary path.
PORTAL_LAF_FORM_ENABLED = config('PORTAL_LAF_FORM_ENABLED', default=False, cast=bool)

# ADR 0075 conditionally serves the native Complaints browser client. Default-off
# flags never disable Telegram's independent signed credentials.
STAFF_BROWSER_AUTH_ENABLED = config('STAFF_BROWSER_AUTH_ENABLED', default=False, cast=bool)
STAFF_BROWSER_COMPLAINTS_ENABLED = config('STAFF_BROWSER_COMPLAINTS_ENABLED', default=False, cast=bool)
STAFF_BROWSER_DEMO_ENABLED = config('STAFF_BROWSER_DEMO_ENABLED', default=False, cast=bool)
STAFF_BROWSER_INVITATIONS_ENABLED = config('STAFF_BROWSER_INVITATIONS_ENABLED',default=False,cast=bool)
STAFF_BROWSER_EMAIL_FROM = config('STAFF_BROWSER_EMAIL_FROM',default='')
STAFF_MFA_ENCRYPTION_KEYS = [
    value.strip() for value in config('STAFF_MFA_ENCRYPTION_KEYS', default='').split(',') if value.strip()
]
STAFF_BROWSER_SESSION_AGE_SECONDS = config('STAFF_BROWSER_SESSION_AGE_SECONDS', default=28800, cast=int)
# Preserve the existing local backend and ordinary workflow keys. Native
# allauth keys contain identifiers/codes: digest them before backend validation.
# Browser-on routes only pinned native security keys to PostgreSQL. Ordinary
# workflow keys retain local behaviour; no Redis service is required (ADR 0074).
CACHES = {'default': {
    'BACKEND': ('staff_auth.security_cache.PostgresSecurityCache' if STAFF_BROWSER_AUTH_ENABLED
                else 'django.core.cache.backends.locmem.LocMemCache'),
    'KEY_FUNCTION': 'staff_auth.cache_keys.native_cache_key',
}}
ACCOUNT_ADAPTER = 'staff_auth.adapters.StaffAccountAdapter'
ACCOUNT_LOGIN_METHODS = {'username'}
ACCOUNT_SIGNUP_FIELDS = ['username*', 'email*', 'password1*', 'password2*']
ACCOUNT_LOGIN_BY_CODE_ENABLED = False
ACCOUNT_EMAIL_VERIFICATION = 'mandatory'
MFA_ADAPTER = 'staff_auth.adapters.StaffMFAAdapter'
MFA_SUPPORTED_TYPES = ['totp', 'recovery_codes']
MFA_TOTP_ISSUER = 'Jawabu Business'
MFA_TRUST_ENABLED = False
MFA_RECOVERY_CODES_SHOW_ONCE = True
# Keep email verification as a prerequisite; existing user emails are not
# silently promoted to verified email addresses by this integration.
MFA_ALLOW_UNVERIFIED_EMAIL = False
# React uses a constrained browser-only adapter, not the generic account/app API.
# This app has no models; its URLs are intentionally not mounted in production.
# Native login stages may construct headed redirects before their JSON response
# is normalized. Headless-only mode handles those without mounting account URLs.
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ['browser']
HEADLESS_SERVE_SPECIFICATION = False

# Internal synthetic design review only; never enables operational UI migration.
UI_DESIGN_LAB_ENABLED = config('UI_DESIGN_LAB_ENABLED', default=False, cast=bool)

# Resend report delivery is independent of Gmail appraisal ingestion.
REPORT_EMAIL_DELIVERY_ENABLED = config('REPORT_EMAIL_DELIVERY_ENABLED', default=False, cast=bool)
COMPLAINT_REMINDER_EMAIL_FROM = config('COMPLAINT_REMINDER_EMAIL_FROM', default='')
COMPLAINT_WA_TOKEN = config('COMPLAINT_WA_TOKEN', default='')
COMPLAINT_WA_PHONE_ID = config('COMPLAINT_WA_PHONE_ID', default='')
COMPLAINT_WA_VERSION = config('COMPLAINT_WA_VERSION', default='')
PORTAL_WA_TEMPLATE = config('PORTAL_WA_TEMPLATE', default='')
PORTAL_REMINDER_EMAIL_FROM = config('PORTAL_REMINDER_EMAIL_FROM', default=COMPLAINT_REMINDER_EMAIL_FROM)
COMPLAINT_WA_TEMPLATE = config('COMPLAINT_WA_TEMPLATE', default='')
COMPLAINT_WA_LANGUAGE = config('COMPLAINT_WA_LANGUAGE', default='en_US')
RESEND_API_KEY = config('RESEND_API_KEY', default='')
REPORT_EMAIL_FROM = config('REPORT_EMAIL_FROM', default='')
REPORT_EMAIL_REPLY_TO = config('REPORT_EMAIL_REPLY_TO', default='')
RESEND_WEBHOOK_SECRET = config('RESEND_WEBHOOK_SECRET', default='')

ORIGINATION_WEBAPP_REQUIRE_TELEGRAM_AUTH = config(
    'ORIGINATION_WEBAPP_REQUIRE_TELEGRAM_AUTH', default=True, cast=bool,
)
ORIGINATION_WEBAPP_AUTH_MAX_AGE_SECONDS = config(
    'ORIGINATION_WEBAPP_AUTH_MAX_AGE_SECONDS', default=86400, cast=int,
)

UNFOLD = {
    'SITE_TITLE': 'JBL Workflow Admin',
    'SITE_HEADER': 'JBL/Jawabu HomeBiogas Operations',
    'SITE_SUBHEADER': 'Operations console',
    'SITE_URL': '/',
    'DASHBOARD_CALLBACK': 'core.admin_dashboard.dashboard_callback',
    'COMMAND': {
        'search_models': True,
        'show_history': False,
    },
    'SIDEBAR': {
        'show_search': True,
        'command_search': True,
        'show_all_applications': False,
        'navigation': 'core.admin_navigation.get_admin_navigation',
    },
    'STYLES': [
        # Bump this when admin chrome changes so Telegram/browser WebViews do
        # not keep an older unstyled maintenance page indefinitely.
        '/static/admin/css/compact_unfold.css?v=7',
    ],
    'COLORS': {
        'primary': {
            '50': '240 253 250',
            '100': '204 251 241',
            '200': '153 246 228',
            '300': '94 234 212',
            '400': '45 212 191',
            '500': '20 184 166',
            '600': '13 148 136',
            '700': '15 118 110',
            '800': '17 94 89',
            '900': '19 78 74',
            '950': '4 47 46',
        },
    },
}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'core.services.channel_context.ChannelRequestMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django_htmx.middleware.HtmxMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.miniapp_security.MiniAppFramePolicyMiddleware',
]

ROOT_URLCONF = 'config.urls'

AUTHENTICATION_BACKENDS = [
    'core.auth_backends.TelegramMiniAppBackend',
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]
TELEGRAM_AUTH_MAX_AGE_SECONDS = config('TELEGRAM_AUTH_MAX_AGE_SECONDS', default=86400, cast=int)

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'core' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.miniapp_diagnostics',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database
DATABASES = {
    'default': dj_database_url.config(
        default=config('DATABASE_URL', default=f'sqlite:///{BASE_DIR / "db.sqlite3"}'),
        conn_max_age=config('DATABASE_CONN_MAX_AGE', default=600, cast=int),
    )
}
DATABASES['default']['CONN_HEALTH_CHECKS'] = True

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'
USE_I18N = True
USE_TZ = True

# Compliance-audit checkpoints are generated locally by a supervised command.
# Outbound delivery remains disabled until an approved controlled mailbox is
# configured in Render; no Mini App request can send an evidence email.
COMPLIANCE_AUDIT_CHECKPOINT_DELIVERY_ENABLED = config(
    'COMPLIANCE_AUDIT_CHECKPOINT_DELIVERY_ENABLED', default=False, cast=bool,
)
COMPLIANCE_AUDIT_CHECKPOINT_RECIPIENT = config(
    'COMPLIANCE_AUDIT_CHECKPOINT_RECIPIENT', default='',
)

# Mini App transport-key cutover is complete. Production readiness rejects a
# disabled strict mode; tests/local DEBUG may override it deliberately.
REQUIRE_MINIAPP_IDEMPOTENCY_KEY = config(
    'REQUIRE_MINIAPP_IDEMPOTENCY_KEY', default=False, cast=bool,
)
MINIAPP_IDEMPOTENCY_OBSERVATION_DAYS = config(
    'MINIAPP_IDEMPOTENCY_OBSERVATION_DAYS', default=14, cast=int,
)
ACCESS_GRANT_GOVERNANCE_ENFORCED = config(
    'ACCESS_GRANT_GOVERNANCE_ENFORCED', default=not RUNNING_TESTS, cast=bool,
)

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Render terminates TLS before proxying requests to Gunicorn.  These defaults
# are safe for production while retaining a frictionless local DEBUG setup.
# Django's test client intentionally uses plain HTTP unless a test opts into
# HTTPS.  Keep production redirects enabled without forcing every endpoint
# test to follow an infrastructure redirect.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = config('SECURE_SSL_REDIRECT', default=not DEBUG and not RUNNING_TESTS, cast=bool)
SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=not DEBUG, cast=bool)
CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=not DEBUG, cast=bool)
SECURE_HSTS_SECONDS = config('SECURE_HSTS_SECONDS', default=31536000 if not DEBUG else 0, cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = config(
    'SECURE_HSTS_INCLUDE_SUBDOMAINS', default=not DEBUG, cast=bool
)
SECURE_HSTS_PRELOAD = config('SECURE_HSTS_PRELOAD', default=not DEBUG, cast=bool)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {'fca_download_proof': {'()': 'portal_fca.logging.DownloadProofFilter'}},
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'filters': ['fca_download_proof'],
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'filters': ['fca_download_proof'],
            'class': 'logging.FileHandler',
            'filename': BASE_DIR / 'logs' / 'biogas_bot.log',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'core': {
            'handlers': ['console', 'file'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# Ensure logs directory exists
if not (BASE_DIR / 'logs').exists():
    (BASE_DIR / 'logs').mkdir(parents=True)

# Telegram Bot Configuration
TELEGRAM_BOT_TOKEN = config('TELEGRAM_BOT_TOKEN', default='')
TELEGRAM_WEBHOOK_SECRET = config('TELEGRAM_WEBHOOK_SECRET', default='')
TELEGRAM_BOT_USERNAME = config('TELEGRAM_BOT_USERNAME', default='').lstrip('@')
TELEGRAM_BOT_DISPLAY_NAME = config('TELEGRAM_BOT_DISPLAY_NAME', default='Telegram Bot')
APP_DISPLAY_NAME = config('APP_DISPLAY_NAME', default='Telegram Workflow Bot')
APP_BASE_URL = config('APP_BASE_URL', default='').rstrip('/')
APP_RELEASE = config('APP_RELEASE', default='').strip()
RELEASE_BACKUP_REFERENCE = config('RELEASE_BACKUP_REFERENCE', default='').strip()
RELEASE_ALLOW_NO_BACKUP = config(
    'RELEASE_ALLOW_NO_BACKUP', default=False, cast=bool,
)
RELEASE_ACTOR = config('RELEASE_ACTOR', default='deployment').strip()
RELEASE_ENVIRONMENT = config(
    'RELEASE_ENVIRONMENT', default='production' if not DEBUG else 'development',
).strip()

# Optional production error reporting.  No data is sent when SENTRY_DSN is
# blank; configure this in Render rather than committing a DSN.
SENTRY_DSN = config('SENTRY_DSN', default='').strip()
SENTRY_ENVIRONMENT = config('SENTRY_ENVIRONMENT', default='production' if not DEBUG else 'development')
SENTRY_TRACES_SAMPLE_RATE = config('SENTRY_TRACES_SAMPLE_RATE', default=0.0, cast=float)
SENTRY_BROWSER_DSN = config('SENTRY_BROWSER_DSN', default='').strip()
SENTRY_BROWSER_TRACES_SAMPLE_RATE = config('SENTRY_BROWSER_TRACES_SAMPLE_RATE', default=0.05, cast=float)
MINIAPP_DIAGNOSTICS_ENABLED = config('MINIAPP_DIAGNOSTICS_ENABLED', default=True, cast=bool)
MINIAPP_DIAGNOSTICS_HEARTBEAT_SECONDS = config('MINIAPP_DIAGNOSTICS_HEARTBEAT_SECONDS', default=60, cast=int)
MINIAPP_DIAGNOSTICS_RAW_RETENTION_DAYS = config('MINIAPP_DIAGNOSTICS_RAW_RETENTION_DAYS', default=14, cast=int)
MINIAPP_DIAGNOSTICS_AGGREGATE_RETENTION_DAYS = config('MINIAPP_DIAGNOSTICS_AGGREGATE_RETENTION_DAYS', default=180, cast=int)
MINIAPP_DIAGNOSTICS_TOKEN_MAX_AGE_SECONDS = config('MINIAPP_DIAGNOSTICS_TOKEN_MAX_AGE_SECONDS', default=172800, cast=int)
MINIAPP_DIAGNOSTICS_MAX_PAYLOAD_BYTES = config('MINIAPP_DIAGNOSTICS_MAX_PAYLOAD_BYTES', default=8192, cast=int)

# Focused database-backed abuse controls. These are intentionally not applied
# to Telegram webhooks, whose legitimate retries must never be dropped.
PUBLIC_RATE_LIMIT_WINDOW_SECONDS = config('PUBLIC_RATE_LIMIT_WINDOW_SECONDS', default=600, cast=int)
STAFF_ACTIVATION_RATE_LIMIT = config('STAFF_ACTIVATION_RATE_LIMIT', default=10, cast=int)
TELEGRAM_SESSION_LOGIN_RATE_LIMIT = config('TELEGRAM_SESSION_LOGIN_RATE_LIMIT', default=120, cast=int)
SIGNING_TOKEN_RATE_LIMIT = config('SIGNING_TOKEN_RATE_LIMIT', default=60, cast=int)
# Diagnostics: requests per minute per actor, with tenfold shared-network
# headroom. Authentication/signing retain their separate ten-minute limits.
MINIAPP_DIAGNOSTICS_RATE_LIMIT = config('MINIAPP_DIAGNOSTICS_RATE_LIMIT', default=240, cast=int)
MANUAL_API_AUTH_FAILURE_RATE_LIMIT = config('MANUAL_API_AUTH_FAILURE_RATE_LIMIT', default=20, cast=int)

# API protection for manual endpoints
API_AUTH_TOKEN = config('API_AUTH_TOKEN', default='')
ESIGNATURES_BASE_URL = config('ESIGNATURES_BASE_URL', default='')
ESIGNATURES_API_KEY = config('ESIGNATURES_API_KEY', default='')
ESIGNATURES_WEBHOOK_SECRET = config('ESIGNATURES_WEBHOOK_SECRET', default='')

# Google Sheets Configuration
GOOGLE_SHEET_ID = config('GOOGLE_SHEET_ID', default='')
GOOGLE_SERVICE_ACCOUNT_FILE = config('GOOGLE_SERVICE_ACCOUNT_FILE', default='credentials.json')
GOOGLE_SHEET_TAB_NAME = config('GOOGLE_SHEET_TAB_NAME', default='Complaints Register')

# Media storage for workflows that receive Telegram photos/documents.
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

MEDIA_STORAGE_PROVIDER = config('MEDIA_STORAGE_PROVIDER', default='google_drive')
MEDIA_MAX_FILE_SIZE_MB = config('MEDIA_MAX_FILE_SIZE_MB', default=20, cast=int)
PORTAL_JBL_VISIT_MAX_FILES = config('PORTAL_JBL_VISIT_MAX_FILES', default=6, cast=int)
PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB = config(
    'PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB',
    default=40,
    cast=int,
)
ORDER_APPROVAL_MAX_FILES_PER_SLOT = config(
    'ORDER_APPROVAL_MAX_FILES_PER_SLOT',
    default=10,
    cast=int,
)
ORDER_APPROVAL_MAX_TOTAL_UPLOAD_MB = config(
    'ORDER_APPROVAL_MAX_TOTAL_UPLOAD_MB',
    default=30,
    cast=int,
)
FILE_UPLOAD_MAX_MEMORY_SIZE = config(
    'FILE_UPLOAD_MAX_MEMORY_SIZE',
    default=0,
    cast=int,
)
ORDER_APPROVAL_IMAGE_PREVIEWS_ENABLED = config(
    'ORDER_APPROVAL_IMAGE_PREVIEWS_ENABLED',
    default=False,
    cast=bool,
)
ORDER_APPROVAL_IMAGE_PREVIEW_LIMIT = config(
    'ORDER_APPROVAL_IMAGE_PREVIEW_LIMIT',
    default=3,
    cast=int,
)
GOOGLE_DRIVE_MEDIA_FOLDER_ID = config('GOOGLE_DRIVE_MEDIA_FOLDER_ID', default='')
# Governed credit-assessment intake. Supplying the dedicated mailbox enables
# polling. Personal Gmail uses one authorized-user OAuth JSON secret. Existing
# Google service-account credentials remain responsible only for Drive.
CREDIT_ASSESSMENT_GMAIL_ENABLED = config(
    'CREDIT_ASSESSMENT_GMAIL_ENABLED',
    default=False,
    cast=bool,
)
CREDIT_ASSESSMENT_GMAIL_USER = config('CREDIT_ASSESSMENT_GMAIL_USER', default='').strip()
CREDIT_ASSESSMENT_GMAIL_OAUTH_JSON = config('CREDIT_ASSESSMENT_GMAIL_OAUTH_JSON', default='').strip()
SPIN_HARD_CUTOVER = config('SPIN_HARD_CUTOVER', default=False, cast=bool)
# Order Approval is archived. Tests may override this setting to exercise the
# retained historical implementation, but deployments cannot re-enable it via
# a stale environment variable.
ORDER_APPROVAL_WEBAPP_ENABLED = False
ORDER_APPROVAL_MINI_APP_SHORT_NAME = config('ORDER_APPROVAL_MINI_APP_SHORT_NAME', default='').strip().strip('/')
FARMUP_MINI_APP_SHORT_NAME = config('FARMUP_MINI_APP_SHORT_NAME', default='').strip().strip('/')
FCAUP_MINI_APP_SHORT_NAME = config('FCAUP_MINI_APP_SHORT_NAME', default='').strip().strip('/')
PORTAL_MINI_APP_SHORT_NAME = config('PORTAL_MINI_APP_SHORT_NAME', default='').strip().strip('/')
CARTO_BASEMAP_API_KEY = config('CARTO_BASEMAP_API_KEY', default='').strip()
ORIGINATION_MINI_APP_SHORT_NAME = config('ORIGINATION_MINI_APP_SHORT_NAME', default='').strip().strip('/')
STAFF_ACTIVATION_MINI_APP_SHORT_NAME = config(
    'STAFF_ACTIVATION_MINI_APP_SHORT_NAME', default='',
).strip().strip('/')
ORIGINATION_TEMPLATE_MAX_FILE_SIZE_MB = config('ORIGINATION_TEMPLATE_MAX_FILE_SIZE_MB', default=15, cast=int)
ORIGINATION_LAF_BOOTSTRAP_ENABLED = config('ORIGINATION_LAF_BOOTSTRAP_ENABLED', default=False, cast=bool)
ORIGINATION_LAF_BOOTSTRAP_ACTOR = config(
    'ORIGINATION_LAF_BOOTSTRAP_ACTOR', default='',
).strip() or config('DJANGO_SUPERUSER_USERNAME', default='').strip()
ORIGINATION_FULL_RESET_ENABLED = config(
    'ORIGINATION_FULL_RESET_ENABLED', default=False, cast=bool,
)
TAT_FULL_RESET_ENABLED = config(
    'TAT_FULL_RESET_ENABLED', default=False, cast=bool,
)
PRODUCT_CATALOG_FULL_RESET_ENABLED = config(
    'PRODUCT_CATALOG_FULL_RESET_ENABLED', default=False, cast=bool,
)
ORIGINATION_PRODUCT_FAMILY_PURGE_ENABLED = config(
    'ORIGINATION_PRODUCT_FAMILY_PURGE_ENABLED', default=False, cast=bool,
)
MINIAPP_TEST_DELETION_ENABLED = config('MINIAPP_TEST_DELETION_ENABLED', default=False, cast=bool)
INVOICE_NAME_CHANGE_TEMPLATE_MAX_FILE_SIZE_MB = config(
    'INVOICE_NAME_CHANGE_TEMPLATE_MAX_FILE_SIZE_MB', default=10, cast=int,
)
PORTAL_VOICE_INPUT_ENABLED = config('PORTAL_VOICE_INPUT_ENABLED', default=False, cast=bool)
PORTAL_VOICE_PROVIDER = config('PORTAL_VOICE_PROVIDER', default='groq').strip().lower()
GROQ_API_KEY = config('GROQ_API_KEY', default='').strip()
PORTAL_VOICE_MODEL = config('PORTAL_VOICE_MODEL', default='whisper-large-v3').strip()
PORTAL_VOICE_MAX_SECONDS = config('PORTAL_VOICE_MAX_SECONDS', default=30, cast=int)
PORTAL_VOICE_DAILY_REQUEST_LIMIT = config('PORTAL_VOICE_DAILY_REQUEST_LIMIT', default=1000, cast=int)
PORTAL_VOICE_DAILY_AUDIO_SECONDS = config('PORTAL_VOICE_DAILY_AUDIO_SECONDS', default=14400, cast=int)
PORTAL_VOICE_USER_DAILY_REQUEST_LIMIT = config('PORTAL_VOICE_USER_DAILY_REQUEST_LIMIT', default=60, cast=int)
PORTAL_VOICE_RETRY_RETENTION_MINUTES = config('PORTAL_VOICE_RETRY_RETENTION_MINUTES', default=60, cast=int)
SPIN_MINI_APP_SHORT_NAME = config('SPIN_MINI_APP_SHORT_NAME', default='').strip().strip('/')
TAT_TRACKER_MINI_APP_SHORT_NAME = config('TAT_TRACKER_MINI_APP_SHORT_NAME', default='').strip().strip('/')
COMPLAINT_CASES_MINI_APP_SHORT_NAME = config('COMPLAINT_CASES_MINI_APP_SHORT_NAME', default='').strip().strip('/')
COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH = config('COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH', default=True, cast=bool)
COMPLAINT_CASES_WEBAPP_AUTH_MAX_AGE_SECONDS = config('COMPLAINT_CASES_WEBAPP_AUTH_MAX_AGE_SECONDS', default=86400, cast=int)
COMPLAINT_CASE_MAX_FILES_PER_UPDATE = config('COMPLAINT_CASE_MAX_FILES_PER_UPDATE', default=10, cast=int)
COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB = config('COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB', default=30, cast=int)
COMPLAINT_CASE_MAX_FILE_SIZE_MB = config('COMPLAINT_CASE_MAX_FILE_SIZE_MB', default=10, cast=int)
COMPLAINT_CATEGORY_AI_MODE = config('COMPLAINT_CATEGORY_AI_MODE', default='off').strip().lower()
COMPLAINT_CATEGORY_AI_API_URL = config('COMPLAINT_CATEGORY_AI_API_URL', default='').strip()
COMPLAINT_CATEGORY_AI_API_KEY = config('COMPLAINT_CATEGORY_AI_API_KEY', default='').strip()
COMPLAINT_CATEGORY_AI_MODEL = config('COMPLAINT_CATEGORY_AI_MODEL', default='').strip()
COMPLAINT_CATEGORY_AI_TIMEOUT_SECONDS = config('COMPLAINT_CATEGORY_AI_TIMEOUT_SECONDS', default=8, cast=int)
COMPLAINT_CATEGORY_AI_MAX_TOKENS = config('COMPLAINT_CATEGORY_AI_MAX_TOKENS', default=220, cast=int)
COMPLAINT_CATEGORY_AI_PROMPT_VERSION = config('COMPLAINT_CATEGORY_AI_PROMPT_VERSION', default='v1').strip()
COMPLAINT_CATEGORY_AI_TOKEN_MAX_AGE_SECONDS = config('COMPLAINT_CATEGORY_AI_TOKEN_MAX_AGE_SECONDS', default=7200, cast=int)
TAT_TRACKER_WEBAPP_REQUIRE_TELEGRAM_AUTH = config('TAT_TRACKER_WEBAPP_REQUIRE_TELEGRAM_AUTH', default=True, cast=bool)
TAT_TRACKER_WEBAPP_AUTH_MAX_AGE_SECONDS = config('TAT_TRACKER_WEBAPP_AUTH_MAX_AGE_SECONDS', default=86400, cast=int)
TAT_TRACKER_SYNC_SECONDARY_SHEETS = config('TAT_TRACKER_SYNC_SECONDARY_SHEETS', default=False, cast=bool)
TAT_REPAIR_RETRY_BASE_SECONDS = config('TAT_REPAIR_RETRY_BASE_SECONDS', default=2.0, cast=float)
TAT_REPAIR_CASE_DELAY_SECONDS = config('TAT_REPAIR_CASE_DELAY_SECONDS', default=1.1, cast=float)
DURABLE_JOB_RUNNERS_SHADOW_MODE = config('DURABLE_JOB_RUNNERS_SHADOW_MODE', default=True, cast=bool)
DURABLE_JOB_LEASE_SECONDS = config('DURABLE_JOB_LEASE_SECONDS', default=300, cast=int)
DURABLE_JOB_RUNNER_MAX_SILENCE_SECONDS = config(
    'DURABLE_JOB_RUNNER_MAX_SILENCE_SECONDS', default=900, cast=int,
)
TAT_REPAIR_RUNNER_REQUIRED = config('TAT_REPAIR_RUNNER_REQUIRED', default=False, cast=bool)
TAT_REPAIR_RUNNER_MAX_CASES = config('TAT_REPAIR_RUNNER_MAX_CASES', default=5, cast=int)
TAT_TRACKER_SIGNATURES_ENABLED = config('TAT_TRACKER_SIGNATURES_ENABLED', default=False, cast=bool)
TAT_NOTIFICATION_SCHEDULER_REQUIRED = config(
    'TAT_NOTIFICATION_SCHEDULER_REQUIRED', default=False, cast=bool,
)
TAT_NOTIFICATION_PROCESSOR_LOCK_SECONDS = config(
    'TAT_NOTIFICATION_PROCESSOR_LOCK_SECONDS', default=240, cast=int,
)
TAT_NOTIFICATION_SCHEDULER_MAX_SILENCE_SECONDS = config(
    'TAT_NOTIFICATION_SCHEDULER_MAX_SILENCE_SECONDS', default=180, cast=int,
)
TAT_NOTIFICATION_RUN_RETENTION_DAYS = config(
    'TAT_NOTIFICATION_RUN_RETENTION_DAYS', default=90, cast=int,
)
DEFAULT_WORKFLOW_BRANCH_CHOICES = (
    'Corporate,East Nairobi,West Nairobi,Thika Road,Limuru,Embu,Nakuru,Biogas Unit,Eco Conserve'
)
WORKFLOW_BRANCH_CHOICES = config(
    'WORKFLOW_BRANCH_CHOICES',
    default=DEFAULT_WORKFLOW_BRANCH_CHOICES,
)
TAT_TRACKER_BRANCH_CHOICES = config('TAT_TRACKER_BRANCH_CHOICES', default='')
PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH = config(
    'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH',
    default=True,
    cast=bool,
)
PORTAL_WEBAPP_AUTH_MAX_AGE_SECONDS = config(
    'PORTAL_WEBAPP_AUTH_MAX_AGE_SECONDS',
    default=86400,
    cast=int,
)
ORDER_APPROVAL_WEBAPP_REQUIRE_TELEGRAM_AUTH = config(
    'ORDER_APPROVAL_WEBAPP_REQUIRE_TELEGRAM_AUTH',
    default=True,
    cast=bool,
)
ORDER_APPROVAL_WEBAPP_AUTH_MAX_AGE_SECONDS = config(
    'ORDER_APPROVAL_WEBAPP_AUTH_MAX_AGE_SECONDS',
    default=86400,
    cast=int,
)
SPIN_WEBAPP_REQUIRE_TELEGRAM_AUTH = config(
    'SPIN_WEBAPP_REQUIRE_TELEGRAM_AUTH',
    default=True,
    cast=bool,
)
SPIN_WEBAPP_AUTH_MAX_AGE_SECONDS = config(
    'SPIN_WEBAPP_AUTH_MAX_AGE_SECONDS',
    default=86400,
    cast=int,
)
SPIN_MAX_FILES_PER_SLOT = config(
    'SPIN_MAX_FILES_PER_SLOT',
    default=2,
    cast=int,
)
SPIN_MAX_TOTAL_UPLOAD_MB = config(
    'SPIN_MAX_TOTAL_UPLOAD_MB',
    default=20,
    cast=int,
)
ORDER_APPROVAL_BRANCH_CHOICES = config(
    'ORDER_APPROVAL_BRANCH_CHOICES',
    default=WORKFLOW_BRANCH_CHOICES,
)

# Multi-Group/Multi-Tenant Configuration
# Maps Telegram group chat_id to Google Sheet configurations.
# Format:
#   GROUP_MAPPING = {
#       "-100123456789": {
#           "sheet_id": "1a2b3c...",
#           "sheet_name": "Complaints Register",
#       },
#   }
# If GROUP_MAPPING is empty, falls back to legacy single-group mode (GOOGLE_SHEET_ID).
import json
GROUP_MAPPING = {}
_group_mapping_json = config('GROUP_MAPPING_JSON', default='')
if _group_mapping_json:
    try:
        _raw_mapping = json.loads(_group_mapping_json)
        # Clean up any invisible whitespace from group ID keys (zero-width spaces, etc)
        GROUP_MAPPING = {
            str(group_id).strip(): config_dict 
            for group_id, config_dict in _raw_mapping.items()
        }
    except json.JSONDecodeError as e:
        import logging as _logging
        _logging.warning(f"Failed to parse GROUP_MAPPING_JSON: {e}")
        GROUP_MAPPING = {}

SHEET_SCHEMA = {}
_sheet_schema_json = config('SHEET_SCHEMA_JSON', default='')
if _sheet_schema_json:
    try:
        SHEET_SCHEMA = json.loads(_sheet_schema_json)
    except json.JSONDecodeError as e:
        import logging as _logging
        _logging.warning(f"Failed to parse SHEET_SCHEMA_JSON: {e}")
        SHEET_SCHEMA = {}

WORKFLOW_CONFIG = {}
_workflow_config_json = config('WORKFLOW_CONFIG_JSON', default='')
if _workflow_config_json:
    try:
        WORKFLOW_CONFIG = json.loads(_workflow_config_json)
    except json.JSONDecodeError as e:
        import logging as _logging
        _logging.warning(f"Failed to parse WORKFLOW_CONFIG_JSON: {e}")
        WORKFLOW_CONFIG = {}

PARSER_RULES = {}
_parser_rules_json = config('PARSER_RULES_JSON', default='')
if _parser_rules_json:
    try:
        PARSER_RULES = json.loads(_parser_rules_json)
    except json.JSONDecodeError as e:
        import logging as _logging
        _logging.warning(f"Failed to parse PARSER_RULES_JSON: {e}")
        PARSER_RULES = {}

# Default group ID for single-group deployments
DEFAULT_GROUP_ID = config('DEFAULT_GROUP_ID', default='default')

# Processing Configuration
DEDUPLICATION_WINDOW_MINUTES = config('DEDUPLICATION_WINDOW_MINUTES', default=5, cast=int)
BATCH_PROCESSING_DELAY = config('BATCH_PROCESSING_DELAY', default=1, cast=int)
WHATSAPP_BATCH_MAX_MESSAGES = config('WHATSAPP_BATCH_MAX_MESSAGES', default=0, cast=int)
WHATSAPP_BATCH_MAX_FILE_SIZE_MB = config('WHATSAPP_BATCH_MAX_FILE_SIZE_MB', default=5, cast=int)
FCA_BATCH_MAX_FILE_SIZE_MB = config('FCA_BATCH_MAX_FILE_SIZE_MB', default=10, cast=int)
# SysUp retains one size-validated source; matching chunks and approved-write
# request budgets are separate. Upload parsing/matching remains synchronous.
SYSUP_MAX_FILE_SIZE_MB = config('SYSUP_MAX_FILE_SIZE_MB', default=5, cast=int)
SYSUP_PROCESSING_CHUNK_SIZE = config('SYSUP_PROCESSING_CHUNK_SIZE', default=400, cast=int)
SYSUP_COMMIT_MAX_ROWS_PER_REQUEST = config('SYSUP_COMMIT_MAX_ROWS_PER_REQUEST', default=20, cast=int)
INVOICE_UPLOAD_MAX_FILE_SIZE_MB = config('INVOICE_UPLOAD_MAX_FILE_SIZE_MB', default=8, cast=int)
# Physically signed/stamped requisition and payment scans are stored in Django
# before their Drive upload, so keep the accepted payload bounded.
DOCUMENT_SIGNOFF_MAX_FILE_SIZE_MB = config('DOCUMENT_SIGNOFF_MAX_FILE_SIZE_MB', default=12, cast=int)
# Origination evidence is streamed to the restricted Drive media root and is
# governed separately from general workflow attachments.
# Advisory IT pilot: no provider requests occur unless explicitly enabled.
ORIGINATION_PHONE_ID_CHECK_ENABLED = config('ORIGINATION_PHONE_ID_CHECK_ENABLED', default=False, cast=bool)
ORIGINATION_PHONE_ID_CHECK_DAILY_LIMIT = config('ORIGINATION_PHONE_ID_CHECK_DAILY_LIMIT', default=50, cast=int)
DARAJA_ENVIRONMENT = config('DARAJA_ENVIRONMENT', default='sandbox').strip().casefold()
DARAJA_CONSUMER_KEY = config('DARAJA_CONSUMER_KEY', default='')
DARAJA_CONSUMER_SECRET = config('DARAJA_CONSUMER_SECRET', default='')
DARAJA_SHORTCODE = config('DARAJA_SHORTCODE', default='').strip()
DARAJA_PHONE_ID_HMAC_KEY = config('DARAJA_PHONE_ID_HMAC_KEY', default='')
ORIGINATION_EVIDENCE_MAX_FILE_SIZE_MB = config(
    'ORIGINATION_EVIDENCE_MAX_FILE_SIZE_MB', default=10, cast=int,
)
ORIGINATION_EVIDENCE_MAX_FILES_PER_REQUIREMENT = config(
    'ORIGINATION_EVIDENCE_MAX_FILES_PER_REQUIREMENT', default=5, cast=int,
)
ORIGINATION_EVIDENCE_MAX_TOTAL_UPLOAD_MB = config(
    'ORIGINATION_EVIDENCE_MAX_TOTAL_UPLOAD_MB', default=30, cast=int,
)
# Explicitly isolated drawn/typed signature and stamp simulator for slot
# placement and packet testing. The service also requires an explicit
# allowlisted non-production environment.
ORIGINATION_TEST_SIGNING_ENABLED = config(
    'ORIGINATION_TEST_SIGNING_ENABLED', default=False, cast=bool,
)
# Production-capable Origination signing remains disabled until a controlled
# provider readiness check is complete. Sandbox is intentionally configured
# separately from the watermarked no-OTP simulator above.
ORIGINATION_ESIGN_ENABLED = config('ORIGINATION_ESIGN_ENABLED', default=False, cast=bool)
# Post-sign conditional approval is separately gated until compliance has
# published an approved consent policy. Enabling this setting alone is not
# sufficient: the service also requires one active governed policy row.
ORIGINATION_CONDITIONAL_APPROVAL_ENABLED = config(
    'ORIGINATION_CONDITIONAL_APPROVAL_ENABLED', default=False, cast=bool,
)
AFRICASTALKING_SMS_ENVIRONMENT = config(
    'AFRICASTALKING_SMS_ENVIRONMENT', default='sandbox',
).strip().casefold()
AFRICASTALKING_USERNAME = config('AFRICASTALKING_USERNAME', default='').strip()
AFRICASTALKING_API_KEY = config('AFRICASTALKING_API_KEY', default='')
AFRICASTALKING_SENDER_ID = config('AFRICASTALKING_SENDER_ID', default='').strip()
# Selection affects new signer links only; active sessions retain their provider.
ORIGINATION_SMS_PROVIDER = config('ORIGINATION_SMS_PROVIDER', default='africas_talking').strip().casefold()
ORIGINATION_ADVANTA_PARTNER_ID = config('ORIGINATION_ADVANTA_PARTNER_ID', default='').strip()
ORIGINATION_ADVANTA_API_KEY = config('ORIGINATION_ADVANTA_API_KEY', default='')
ORIGINATION_ADVANTA_SENDER_ID = config('ORIGINATION_ADVANTA_SENDER_ID', default='').strip()
ORIGINATION_SIGNING_LINK_TTL_HOURS = config(
    'ORIGINATION_SIGNING_LINK_TTL_HOURS', default=48, cast=int,
)
# Optional public origin dedicated to compact signer links. It must route to
# this Django service; blank deliberately falls back to APP_BASE_URL.
ORIGINATION_SIGNING_BASE_URL = config(
    'ORIGINATION_SIGNING_BASE_URL', default='',
).strip().rstrip('/')

# API Configuration & Security
API_REQUEST_SIZE_LIMIT = 1_000_000  # 1MB - Prevent DoS from large payloads
API_REQUEST_TIMEOUT = 10  # seconds - Timeout for external API calls
SHEET_PUBLICATION_BATCH_SIZE = max(1, min(25, config('SHEET_PUBLICATION_BATCH_SIZE', default=25, cast=int)))
SHEET_QUOTA_ENABLED = config('SHEET_QUOTA_ENABLED', default=True, cast=bool)
GOOGLE_SHEETS_MAX_RETRIES = config('GOOGLE_SHEETS_MAX_RETRIES', default=4, cast=int)
# Portal publication is paced across scheduled drainers using the durable
# integration register. Other workflows sharing this account need quota room.
PORTAL_PUBLICATION_MIN_SPACING_SECONDS = max(1, config(
    'PORTAL_PUBLICATION_MIN_SPACING_SECONDS', default=5, cast=int,
))
MAX_SYNC_ATTEMPTS = 5  # Max retries before giving up on Google Sheets sync
MIN_CONFIDENCE_THRESHOLD = 0.5  # Minimum confidence score to consider parse acceptable
PARSING_BATCH_SIZE = 50  # Process up to 50 messages per batch request

# Required Telegram Message Fields (must be present in webhook)
REQUIRED_MESSAGE_FIELDS = ['message_id', 'chat', 'date']
