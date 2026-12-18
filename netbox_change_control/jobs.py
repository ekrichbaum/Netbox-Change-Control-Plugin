import json

from netbox.jobs import JobRunner

from .merge_guard import get_merge_guard_status


class MergeGuardStatusJob(JobRunner):
    class Meta:
        name = 'Change Control merge guard diagnostic'

    def run(self):
        status = get_merge_guard_status()
        self.logger.info(json.dumps(status, sort_keys=True))
        if not status['checks_passed']:
            raise RuntimeError('Change Control merge guard is not registered or supported in this worker.')
