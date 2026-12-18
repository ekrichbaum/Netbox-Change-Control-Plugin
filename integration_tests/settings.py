"""Minimal Django settings; NetBox-specific behavior still needs integration testing."""

import sys
import types
from pathlib import Path

from django.apps import AppConfig
from django.db import models


sys.path.insert(0, str(Path(__file__).parent / 'stubs'))
netbox = types.ModuleType('netbox')
netbox.__path__ = []
plugins = types.ModuleType('netbox.plugins')
plugins.PluginConfig = AppConfig
sys.modules['netbox'] = netbox
sys.modules['netbox.plugins'] = plugins


class RestrictedQuerySet(models.QuerySet):
    def restrict(self, user, action='view'):
        permission = f'{self.model._meta.app_label}.{action}_{self.model._meta.model_name}'
        if not user or not user.is_authenticated or not user.is_active or not user.has_perm(permission):
            return self.none()
        return self


utilities = types.ModuleType('utilities')
utilities.__path__ = []
querysets = types.ModuleType('utilities.querysets')
querysets.RestrictedQuerySet = RestrictedQuerySet
sys.modules['utilities'] = utilities
sys.modules['utilities.querysets'] = querysets

SECRET_KEY = 'test-only-key'
DEBUG = False
ALLOWED_HOSTS = ['testserver']
ROOT_URLCONF = 'integration_tests.urls'
INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'netbox_branching',
    'netbox_change_control.ChangeControlConfig',
]
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
]
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': ['integration_tests/templates'],
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': ['django.contrib.auth.context_processors.auth']},
}]
USE_TZ = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
