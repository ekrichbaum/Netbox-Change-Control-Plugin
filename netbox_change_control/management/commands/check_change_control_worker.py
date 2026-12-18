from django.apps import apps
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Queue a diagnostic of one NetBox Branching merge worker.'

    def handle(self, *args, **options):
        if not apps.is_installed('netbox_branching'):
            raise CommandError('NetBox Branching must be installed and enabled.')

        from netbox_branching.models import Branch
        from utilities.rqworker import get_queue_for_model

        from ...jobs import MergeGuardStatusJob

        queue = get_queue_for_model(Branch._meta.model_name)
        job = MergeGuardStatusJob.enqueue(queue_name=queue)
        self.stdout.write(f'Queued diagnostic job {job.pk} on queue {queue}.')
        self.stdout.write(f'View its result in NetBox: {job.get_absolute_url()}')
        self.stdout.write('This samples one worker; it does not prove merge protection.')
