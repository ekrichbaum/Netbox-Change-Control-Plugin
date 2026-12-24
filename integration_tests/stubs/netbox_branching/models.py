from django.conf import settings
from django.db import models
from django.urls import reverse

from utilities.querysets import RestrictedQuerySet


class Branch(models.Model):
    name = models.CharField(max_length=100)
    status = models.CharField(max_length=50, default='ready')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    objects = RestrictedQuerySet.as_manager()
    _preaction_validators = {'merge': set()}

    @property
    def ready(self):
        return self.status == 'ready'

    @classmethod
    def register_preaction_check(cls, func, action):
        cls._preaction_validators[action].add(func)

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_branching:branch', args=[self.pk])
