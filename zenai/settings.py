"""
ZenAI（智测禅道）Django 配置。

后台使用 django-simpleui，菜单按产品 / 测试 / 缺陷三块组织，对标禅道的研发管理布局。
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-zenai-dev-key-change-before-deploy',
)

DEBUG = os.environ.get('DJANGO_DEBUG', 'True').lower() in {'1', 'true', 'yes'}

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost').split(',')
    if host.strip()
]

# simpleui 必须位于 django.contrib.admin 之前，否则主题不会生效。
INSTALLED_APPS = [
    'simpleui',
    'qa_hub',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'zenai.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'zenai.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'zh-hans'
TIME_ZONE = 'Asia/Shanghai'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# SimpleUI：站点标题、Logo 名称与禅道式侧栏
# 标题文字由 qa_hub.admin 写入 AdminSite.site_header / site_title。
# ---------------------------------------------------------------------------
ZENAI_SITE_NAME = '智测禅道 (ZenAI)'

SIMPLEUI_HOME_TITLE = ZENAI_SITE_NAME
SIMPLEUI_HOME_ICON = 'fa fa-home'
# 隐藏右侧服务器信息栏中的 SimpleUI 官方广告与使用文档链接。
SIMPLEUI_HOME_INFO = False
# 关闭使用情况上报，避免首页再带官方统计脚本。
SIMPLEUI_ANALYSIS = False

SIMPLEUI_CONFIG = {
    'system_keep': False,
    'dynamic': False,
    'menu_display': ['产品中心', '测试中心', '缺陷管理'],
    'menus': [
        {
            'name': '产品中心',
            'icon': 'fa fa-file-alt',
            'models': [
                {
                    'name': '产品需求/PRD',
                    'icon': 'fa fa-file-alt',
                    'url': 'qa_hub/productrequirement/',
                },
            ],
        },
        {
            'name': '测试中心',
            'icon': 'fa fa-vial',
            'models': [
                {
                    'name': '测试用例库',
                    'icon': 'fa fa-list-ol',
                    'url': 'qa_hub/testcase/',
                },
                {
                    'name': 'AI测试执行记录',
                    'icon': 'fas fa-robot',
                    'url': 'qa_hub/testexecution/',
                },
            ],
        },
        {
            'name': '缺陷管理',
            'icon': 'fa fa-bug',
            'models': [
                {
                    'name': 'Bug 缺陷列表',
                    'icon': 'fa fa-bug',
                    'url': 'qa_hub/bugreport/',
                },
            ],
        },
    ],
}

def _first_setting(*names, default=''):
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return default


# OpenAI 兼容接口。DeepSeek、Qwen（DashScope）和 OpenAI 共用这一组配置。
# DeepSeek: DEEPSEEK_API_KEY + https://api.deepseek.com
# Qwen: QWEN_API_KEY 或 DASHSCOPE_API_KEY + https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_API_KEY = _first_setting(
    'LLM_API_KEY',
    'OPENAI_API_KEY',
    'DEEPSEEK_API_KEY',
    'QWEN_API_KEY',
    'DASHSCOPE_API_KEY',
)
LLM_BASE_URL = _first_setting(
    'LLM_BASE_URL',
    'OPENAI_BASE_URL',
    'DEEPSEEK_BASE_URL',
    'QWEN_BASE_URL',
) or None
if not LLM_BASE_URL and os.environ.get('DEEPSEEK_API_KEY') and not os.environ.get('OPENAI_API_KEY'):
    LLM_BASE_URL = 'https://api.deepseek.com'
if not LLM_BASE_URL and (
    os.environ.get('QWEN_API_KEY') or os.environ.get('DASHSCOPE_API_KEY')
) and not os.environ.get('OPENAI_API_KEY'):
    LLM_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
LLM_MODEL = _first_setting('LLM_MODEL', 'OPENAI_MODEL', 'DEEPSEEK_MODEL', 'QWEN_MODEL')
if not LLM_MODEL:
    if LLM_BASE_URL and 'deepseek' in LLM_BASE_URL:
        LLM_MODEL = 'deepseek-chat'
    elif LLM_BASE_URL and 'dashscope' in LLM_BASE_URL:
        LLM_MODEL = 'qwen-plus'
    else:
        LLM_MODEL = 'gpt-4o-mini'
OPENAI_API_KEY = LLM_API_KEY
OPENAI_BASE_URL = LLM_BASE_URL
OPENAI_MODEL = LLM_MODEL
ZENAI_BROWSER_HEADLESS = os.environ.get('ZENAI_BROWSER_HEADLESS', 'true').lower() in {
    '1', 'true', 'yes',
}

# 为 true 时「启动 AI 自动测试」提交到 Celery；默认同步执行，方便本地调试。
ZENAI_TEST_ASYNC = os.environ.get('ZENAI_TEST_ASYNC', 'false').lower() in {'1', 'true', 'yes'}

# AI 用例生成与 Playwright 执行走 Celery，结果后端使用 Redis。
CELERY_BROKER_URL = os.environ.get('CELERY_BROKER_URL', 'redis://127.0.0.1:6379/0')
CELERY_RESULT_BACKEND = os.environ.get('CELERY_RESULT_BACKEND', 'redis://127.0.0.1:6379/1')
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
