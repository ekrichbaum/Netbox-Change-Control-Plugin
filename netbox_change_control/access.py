from django.contrib.auth import get_user_model

from utilities.querysets import RestrictedQuerySet


def visible_users(user):
    return RestrictedQuerySet(model=get_user_model(), using='default').restrict(user, 'view')
