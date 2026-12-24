# NetBox Change Control

Pre-alpha foundation for a NetBox change-control plugin targeting NetBox 4.7.7.
This project is not ready to install for operational use.
See [requirements.md](requirements.md) for the living requirements,
definitions, and repository layout.

The intended workflow records a change plan, links existing inventory devices,
uses role-based approvals, and requires a dedicated NetBox Branching branch
for staged changes. The plugin is intended to control merges and maintenance
windows. Editing the plan or branch invalidates approvals. Direct NetBox
changes outside a request remain allowed.

The plugin provides a draft-only UI, including a Method of Procedure (MOP)
field, informational links to existing branches, persistent draft revisions,
an optional implementer, creation and revision audit events, priority calculation, and an informational
approval-role preview after security relevance is assessed. Draft details show
partial plan checks for test and rollback plans and security relevance; these
do not establish submission readiness. Drafts can reference permitted Main
inventory objects and preserve their identity snapshots in revisions. Drafts can
also request asynchronous creation of an informational branch. It also contains an older
in-memory approval prototype and independent policy calculations; neither is
connected to an authenticated approval workflow.

Initial installation and draft creation/editing have been manually exercised in
NetBox. Limited Branching compatibility probes have also been run, but merge
protection and authorship have not been validated. An internal, inactive merge
blocking foundation is registered when Branching is enabled; it is not an
operational safeguard. A draft's branch reference does **not** block or
authorize merges, verify authorship, or establish that a branch is dedicated.
The plugin does **not** provide an API, submission, approvals, or an authorized
merge workflow. No branches are blocked
by default. Do not rely on it for change
management or compliance evidence.
Approver eligibility, retention, access controls, evidence integrity, and
operational procedures must be addressed before use.

The project aims to support evidence relevant to SOC 2, ISO 27001, PCI DSS,
HIPAA, and SOX as applicable. It does not establish compliance or guarantee
that any control is satisfied. Direct NetBox changes remain possible, subject
to the inventory deletion guard described below.

## Installation

**For a disposable test instance only.** This pre-alpha plugin has not been
fully validated and is not suitable for operational use. The following
steps assume a Linux installation at `/opt/netbox` targeting NetBox 4.7.7;
adjust paths and service commands for your installation.

NetBox Branching 1.2.5 is required, including its configuration and database
router, even when using drafts without a branch. Follow its
[installation and configuration instructions](https://github.com/netboxlabs/netbox-branching/blob/v1.2.5/README.md#installation)
before enabling Change Control. The Change Control package declares the
Branching package dependency, but installing it does not enable or configure
the plugin.

### 1. Add the package

Add the following line to `/opt/netbox/local_requirements.txt`, preserving any
existing entries:

```text
netbox-change-control @ git+https://github.com/ekrichbaum/Netbox-Change-Control-Plugin.git@main
```

Git and access to the repository are required when NetBox installs its local
requirements. `main` is a moving development branch; replace it with a tested
commit or tag when a reproducible installation is needed.

### 2. Enable the plugin

Add both plugins to the existing `PLUGINS` list in
`/opt/netbox/netbox/netbox/configuration.py`:

```python
PLUGINS = [
    # Keep any other enabled plugins here.
    'netbox_branching',
    'netbox_change_control',
]
```

No plugin-specific `PLUGINS_CONFIG` settings are currently required. Preserve
any existing configuration for other plugins.

When Branching is enabled, this plugin registers an experimental merge
validator and pre-merge signal receiver. They read an initially empty
plugin table in the existing NetBox database, including for unrelated
branches. A database error or missing migration prevents the affected merge
check rather than allowing it, and can affect pages evaluating that check.
The plugin does not yet create branch blocks or provide a supported way to
manage them; do not create them manually or rely on these hooks for protection.

The inventory deletion guard is active for supported object types. It checks
the Main database on application deletion paths, including unrelated deletes;
a missing migration, database error, or unsupported PostgreSQL isolation level
can block those deletes. It requires READ COMMITTED isolation and attempts to
serialize deletion with link creation. Restart every web and worker process
after migration. Its PostgreSQL concurrency and real NetBox/Branching behavior
have received only limited testing; do not rely on it for protection.

### 3. Install and initialize

After updating both files, run the NetBox upgrade script, then restart NetBox
and its workers:

```sh
sudo /opt/netbox/upgrade.sh
sudo systemctl restart netbox netbox-rq
```

The upgrade script rebuilds NetBox's virtual environment, installs local
requirements, applies database migrations, and collects static files. Plan for
service interruption and use the deployment-specific procedure for container
installations. If the script was run before enabling the plugin, rerun it after
the configuration change so the plugin's migration is applied.

Existing drafts are left with security relevance unassessed when the new
assessment migration is applied and with no assigned implementer after the
implementer migration; existing revision snapshots are unchanged.

### 4. Grant access and verify

Grant users the `view`, `add`, and `change` permissions for change request
drafts as appropriate. To select or change a branch reference, they also need
NetBox Branching `view` and `change` permissions for the relevant branches.
To assign an implementer, they need permission to view the user. Only active
users may be newly assigned. Existing assignments can be retained if the user
later becomes inactive; assignment grants no additional permissions.
In NetBox, open **Plugins > Change Control > Change request drafts**, create a
draft, and optionally select an existing Ready branch or link visible Main
inventory objects. Confirm the associations and revision history are recorded. See the manual validation checks below
before relying on any behavior.

A draft editor with Branching `add`, `view`, and `change` permissions can
create a branch from the draft. The generated name includes the ticket number
and revision. Provisioning is asynchronous; use the Branching branch and job
pages to check its status. A failed branch can be replaced without deleting
the failed branch or its historical reference. A branch in `New` or
`Provisioning` cannot be detached or replaced through the draft.

An enqueue error can occur after the branch and draft revision have committed:
the request may fail even though a branch exists. Check the draft, branch,
and job before taking further action. A branch stuck in `New` may require
administrator investigation; this plugin does not yet provide a safe
reconciliation or retry action. Automatic creation and failure recovery have
not been tested against a real NetBox/Branching installation. Do not rely on
the association for merge protection.

A branch may be referenced by only one draft, including after it is replaced
or removed from that draft. Historical references retain the branch's original
name and prevent deletion of the branch record through Django while the
reference exists. A user without permission to view a referenced branch sees
it as restricted. Direct schema deprovisioning and privileged database changes
are not prevented by this reference.

Inventory links are informational and grant no object permissions or merge
authorization. Removing a link requires permission to view its object. Removed
references are retained in revision evidence, but their names are withheld
from the UI because current identity and access can no longer be established
reliably. Direct SQL and privileged access are outside the deletion guard.

## Prototype tests

Run the standalone approval tests with Python 3.12 or newer:

```text
python -m unittest discover -s tests
```

The draft persistence and UI can also be exercised with Django 6.1.4:

```text
python -m django test integration_tests --settings=integration_tests.settings
```

These tests use SQLite and minimal NetBox stubs; they do not verify NetBox
permissions, PostgreSQL locking, branch routing, or the real NetBox UI.

## Manual NetBox validation

On the disposable installation described above, check that unauthorized users
and users with constrained object permissions cannot view or edit excluded
drafts. With NetBox Branching installed, also verify that drafts remain global
when a branch is active. These checks do not establish merge safety.

### Read-only inventory compatibility inspection

After updating the plugin, an administrator can inspect the planned inventory
types without creating a database or modifying inventory:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py inspect_change_control_inventory
```

The command reports model and table availability on the Main connection and
whether Branching considers each model branchable. It does not inspect object
permissions or prove that linking, deletion protection, or merging is safe.
The application plugin's types are reported as unavailable if it is not
installed.

### Inventory link and deletion validation

On a disposable NetBox 4.7.7 and Branching 1.2.5 installation running
commit `841d7cc`, the following checks were reported as passing:

- A linked Main site was protected through the UI and single-object and bulk
  APIs; an unlinked site could be deleted. A blocked bulk delete left both
  the linked and unlinked sites present, and blocked API deletes produced no
  deletion changelog entry.
- Deletion in a branch did not delete the linked Main site. Main inventory
  browsing while a branch was active showed a Main site, not a branch-only site.
- A linked Software object was protected until its link was removed. Deleting
  its parent was blocked while a child Software object was linked. A site
  linked to two drafts remained protected until both links were removed.
- Removed inventory was redacted in an older revision, and the newer revision
  no longer listed it. A concurrent Main delete waited for a pending link to
  commit and then returned 409, leaving the site and link intact.
- Linking the same site twice did not create another active link or revision.
  A stale inventory selection in a second tab was rejected after the draft
  changed in the first tab.

These are limited checks, not a validation of every supported model or path.
Deletion-first concurrency, Main-table fallback through a branch, constrained
inventory permissions, and webhook or event dispatch remain unverified.

On a disposable installation with disposable inventory, verify that an editor
can link and remove a visible Main object, and that restricted objects cannot
be linked or disclosed through draft history. Check that a linked Main object
cannot be deleted through the UI or single-object and bulk APIs, and that it
can be deleted after its link is removed. Confirm that blocked deletes do not
produce deletion changelog entries or dispatch deletion events. Check both
branch-local objects and Main-table fallback while a branch is active.

Separately test concurrent link creation and deletion against PostgreSQL: if
the link commits first, deletion must fail; if deletion commits first, linking
must fail. Repeat for the relevant Main and branch-routed paths. These checks
must not use production inventory, and do not establish protection against
direct SQL or other privileged changes.

### Read-only branch inspection

After updating the plugin, an administrator can inspect an existing disposable
branch using its numeric ID:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py \
  inspect_change_control_branch <branch-id>
```

The branch must be **Ready**. The command reads the existing NetBox database
and branch schema; it does not create a database, edit the branch, invoke merge
validators, or perform a merge. It reports counts and, optionally, whether a
user ID appears, without usernames, object details, or change contents. For a
useful authorship check, use a test branch where known test users have staged
changes and compare the reported distinct user count with the known
participants. Run while the branch is idle: the counts are not an atomic
snapshot.

To check a specific existing user without displaying names, append
`--candidate-user-id <user-id>`. An observed user includes any sync operator
recorded on a change; a user who is not observed is **not** thereby eligible
to approve. The inspection reports an observed user as excluded and any other
user as unverified. Complete authorship remains unverified.

The sync-message and recorded sync-event counts are only partial clues: sync
can also create other synthetic records, messages are not proof of origin, and
an interrupted sync may leave no event. Missing history,
unlogged edits, deleted accounts, and renamed users can make attribution
incomplete. The validator count reflects only the management-command process,
not the configuration or behavior of web workers or job workers. Neither
count verifies complete authorship or proves that a merge is protected.
Approval and merge actions remain unavailable.

### Database-free merge compatibility probes

These optional probes target NetBox 4.7.7 and NetBox Branching 1.2.5. With
both plugins enabled, run the isolated merge-validator tests without
Django's database-creating test runner:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell -c \
  'import sys, unittest; from netbox_change_control.tests.test_branching_compatibility import MergeValidatorCompatibilityTests; r = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(MergeValidatorCompatibilityTests)); sys.exit(not r.wasSuccessful())'
```

The probes use unsaved branch objects and mocks; they do not merge a branch or
enqueue a job. All seven passed on a NetBox installation with Branching 1.2.5.
They do not verify live web or job workers. They exercise selected form, API,
job, and direct-call behavior, including the dry-run and cached-indicator
limitations.

For a marked branch, the internal blocking foundation checks again at the
pre-merge signal, even when a validator result was cached, and also blocks dry
runs. It is not yet a safe branch-binding or approval mechanism: worker
registration, concurrent binding and merging, branch deletion, and authorship
remain unverified. A worker without the plugin or with stale code can bypass
its hooks. Branching 1.2.5 also runs the pre-merge signal before changing the
branch status, leaving a gap in which a concurrent block can be created after
the signal has passed. No production branch should depend on this foundation.

### Process registration diagnostics

After updating the plugin, applying migrations, and restarting NetBox and its
workers, a NetBox superuser can open
`/plugins/change-control/guard-status/` (include the configured base path, if
any). The uncached response checks the process serving that request for the
expected Branching version, registered hooks, and a readable guard table. HTTP
503 means a check failed; a database error returns an error rather than a
successful status.

To sample one job execution process, run:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py \
  check_change_control_worker
```

This creates a normal NetBox job record in the existing database and queues
one diagnostic on the configured Branch merge queue. It does not merge or edit
a branch. Open the job URL printed by the command to see its status and log;
an errored job or a job that never runs is not a successful check.

Both diagnostics report the host, process ID, and parent process ID. RQ may
fork a new process for each job, so distinct job process IDs do not prove that
distinct workers were checked. Load balancers and queues may repeatedly select
the same process. These are point-in-time samples, not proof that every web
process or worker is protected, that a merge is safe, or that authorship is
complete.

### Database-free sync authorship probe

The following database-free probes exercise change logging with and without a
request context and one sync-recording path with mocked writes. They do not
create a database, edit a branch, or queue a job:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell -c \
  'import sys, unittest; from netbox_change_control.tests.test_branching_compatibility import BranchAuthorshipProbeTests; r = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(BranchAuthorshipProbeTests)); sys.exit(not r.wasSuccessful())'
```

They check request attribution and how a synthetic sync record is attributed
in isolation; they do not establish complete authorship or verify a live job
or sync.

### Developer-only full compatibility tests

The optional full suite also includes an authorship test that provisions a
branch. Run it only in a disposable, non-production development environment
with both plugins enabled:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py test \
  netbox_change_control.tests.test_branching_compatibility
```

Django's test runner creates and destroys a separate test database. Confirm
that database is disposable before running the tests. The authorship test
provisions and deletes a branch in that database. That authorship test has not
yet been run against the real NetBox installation. These tests are not required
for plugin installation or operation. Passing them does not establish complete
path coverage, enforce approvals, or protect any branch.
