from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from netbox_change_control.policy import assess_authorship


class Command(BaseCommand):
    help = 'Read-only inspection of a ready NetBox Branching 1.2.5 branch.'

    def add_arguments(self, parser):
        parser.add_argument('branch_id', type=int, help='ID of the disposable branch to inspect')
        parser.add_argument(
            '--candidate-user-id', type=int,
            help='Optionally check whether this existing user appears in the recorded changes',
        )

    def handle(self, *args, **options):
        if not apps.is_installed('netbox_branching'):
            raise CommandError('NetBox Branching must be installed and enabled.')

        from netbox_branching import __version__
        from netbox_branching.choices import BranchEventTypeChoices
        from netbox_branching.models import Branch

        if __version__ != '1.2.5':
            raise CommandError('This inspection supports NetBox Branching 1.2.5 only.')
        try:
            branch = Branch.objects.using('default').get(pk=options['branch_id'])
        except Branch.DoesNotExist as exc:
            raise CommandError('Branch not found.') from exc
        if not branch.ready:
            raise CommandError('Branch must be Ready; no changes have been inspected.')

        users = get_user_model()._default_manager.using('default')
        candidate_id = options['candidate_user_id']
        if candidate_id is not None and (candidate_id < 1 or not users.filter(pk=candidate_id).exists()):
            raise CommandError('Candidate user not found.')

        changes = branch.get_unmerged_changes()
        counts = changes.aggregate(
            total=Count('pk'),
            missing_user=Count('pk', filter=Q(user_id__isnull=True)),
            missing_username=Count('pk', filter=Q(user_name='') | Q(user_name__isnull=True)),
            possible_sync=Count('pk', filter=Q(message__startswith='Synced from main (originally by ')),
        )
        recorded_ids = set(
            changes.order_by().exclude(user_id__isnull=True)
            .values_list('user_id', flat=True).distinct()
        )
        existing_ids = set(
            users.filter(pk__in=recorded_ids).values_list('pk', flat=True)
        )
        sync_events = branch.events.using('default').filter(type=BranchEventTypeChoices.SYNCED).count()
        validators = Branch._preaction_validators['merge']

        self.stdout.write(f'NetBox Branching version: {__version__}')
        self.stdout.write(f'Branch ID: {branch.pk}; status: {branch.status}')
        self.stdout.write(f'Unmerged change records: {counts["total"]}')
        self.stdout.write(f'Distinct recorded user IDs: {len(recorded_ids)}')
        self.stdout.write(f'Records without a user ID: {counts["missing_user"]}')
        self.stdout.write(f'Records without a username snapshot: {counts["missing_username"]}')
        self.stdout.write(f'Recorded user IDs with no current account: {len(recorded_ids - existing_ids)}')
        self.stdout.write(f'Records matching the sync message prefix: {counts["possible_sync"]}')
        self.stdout.write(f'Recorded successful sync events: {sync_events}')
        if candidate_id is not None:
            result = 'observed' if candidate_id in recorded_ids else 'not observed'
            self.stdout.write(f'Candidate in recorded changes: {result}; approval eligibility is NOT VERIFIED')
            decision = assess_authorship(candidate_id, recorded_ids)
            self.stdout.write(f'Authorship policy result: {decision.value}; approval eligibility is NOT VERIFIED')
        self.stdout.write(f'Merge validators registered in this process: {len(validators)}')
        self.stdout.write(
            'Original authorship and merge protection are NOT VERIFIED. '
            'Sync records, missing history, concurrent changes, other processes, '
            'and unlogged edits can affect these counts.'
        )
