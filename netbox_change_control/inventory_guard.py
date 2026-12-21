from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.models import ProtectedError
from django.db.models.signals import pre_delete

from .inventory import INVENTORY_MODELS
from .models import ChangeRequest, InventoryReference


def _resolved_tables(alias, tables):
    connection = connections[alias]
    if connection.vendor != 'postgresql':
        raise ImproperlyConfigured('Inventory deletion through a branch requires PostgreSQL.')
    names = [connection.ops.quote_name(table) for table in tables]
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT to_regclass(%s)::oid, to_regclass(%s)::oid, to_regclass(%s)::oid',
            names,
        )
        return cursor.fetchone()


def _targets_main(model, using):
    if using == DEFAULT_DB_ALIAS:
        return True
    if not using.startswith('schema_'):
        raise ImproperlyConfigured(f'Unsupported inventory deletion database: {using}')
    tables = (
        model._meta.db_table,
        InventoryReference._meta.db_table,
        ChangeRequest._meta.db_table,
    )
    main = _resolved_tables(DEFAULT_DB_ALIAS, tables)
    current = _resolved_tables(using, tables)
    if main[0] is None or current[0] is None:
        raise ImproperlyConfigured('Cannot determine the inventory table for deletion.')
    if current[0] != main[0]:
        return False
    if None in main[1:] or current[1:] != main[1:]:
        raise ImproperlyConfigured('Cannot verify Main inventory protection tables.')
    return True


def _require_read_committed(using):
    connection = connections[using]
    if connection.vendor == 'sqlite':
        return
    if connection.vendor != 'postgresql':
        raise ImproperlyConfigured('Inventory deletion protection requires PostgreSQL.')
    with connection.cursor() as cursor:
        cursor.execute('SHOW transaction_isolation')
        isolation = cursor.fetchone()[0]
    if isolation.lower() != 'read committed':
        raise ImproperlyConfigured('Inventory deletion protection requires READ COMMITTED isolation.')


def prevent_linked_inventory_deletion(sender, instance, using, **kwargs):
    if not _targets_main(sender, using):
        return
    _require_read_committed(using)
    sender._base_manager.using(using).select_for_update().filter(pk=instance.pk).exists()
    references = InventoryReference.objects.using(using).filter(
        object_type=sender._meta.label_lower, object_id=instance.pk, active=True,
    )
    requests = list(
        ChangeRequest.objects.using(using).filter(
            inventory_references__in=references,
        ).distinct()
    )
    if requests:
        raise ProtectedError('This object is linked to change request drafts.', set(requests))


def register_inventory_guard():
    for label in INVENTORY_MODELS:
        app_label, model_name = label.split('.')
        if not apps.is_installed(app_label):
            continue
        model = apps.get_model(app_label, model_name)
        pre_delete.connect(
            prevent_linked_inventory_deletion,
            sender=model,
            weak=False,
            dispatch_uid=f'netbox_change_control.inventory_guard.{label}',
        )
