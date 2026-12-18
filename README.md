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
field, persistent draft revisions, creation and revision audit events, and
priority calculation. It also contains an older
in-memory approval prototype and independent policy calculations; neither is
connected to an authenticated approval workflow.

Initial installation and draft creation/editing have been manually exercised in
NetBox, but the plugin has not been validated with NetBox Branching. It does
**not** provide an API, inventory links, branch creation or binding,
submission, approvals, or merge controls. Existing NetBox Branching operations
are not restricted. Do not rely on it for change management or compliance evidence.
Approver eligibility, retention, access controls, evidence integrity, and
operational procedures must be addressed before use.

The project aims to support evidence relevant to SOC 2, ISO 27001, PCI DSS,
HIPAA, and SOX as applicable. It does not establish compliance or guarantee
that any control is satisfied. Direct NetBox changes are not blocked.

## Installation

**For a disposable test instance only.** This pre-alpha plugin has not been
fully validated and is not suitable for operational use. The following
steps assume a Linux installation at `/opt/netbox` targeting NetBox 4.7.7;
adjust paths and service commands for your installation.

The planned workflow requires NetBox Branching. The current draft-only code
does not integrate with it; to test with Branching installed, follow its
[installation and configuration instructions](https://github.com/netboxlabs/netbox-branching/blob/v1.2.5/README.md#installation)
and verify version compatibility separately.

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

Add `netbox_change_control` to the existing `PLUGINS` list in
`/opt/netbox/netbox/netbox/configuration.py`:

```python
PLUGINS = [
    # Keep any other enabled plugins here.
    'netbox_change_control',
]
```

No plugin-specific `PLUGINS_CONFIG` settings are currently required. Preserve
any existing configuration for other plugins.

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

### 4. Grant access and verify

Grant users the `view`, `add`, and `change` permissions for change request
drafts as appropriate. In NetBox, open **Plugins > Change Control > Change
request drafts**, create a draft, and edit it to confirm that its priority and
revision history are recorded. See the manual validation checks below before
relying on any behavior.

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

### Read-only branch inspection

After updating the plugin, an administrator can inspect an existing disposable
branch using its numeric ID:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py \
  inspect_change_control_branch <branch-id>
```

The branch must be **Ready**. The command reads the existing NetBox database
and branch schema; it does not create a database, edit the branch, invoke merge
validators, or perform a merge. It reports counts only, without usernames,
object details, or change contents. For a useful authorship check, use a test
branch where known test users have staged changes and compare the reported
distinct user count with the known participants. Run while the branch is idle:
the counts are not an atomic snapshot.

The sync-message count is only a partial clue: sync can also create other
synthetic records, and messages are not proof of origin. Missing history,
unlogged edits, deleted accounts, and renamed users can make attribution
incomplete. The validator count reflects only the management-command process,
not the configuration or behavior of web workers or job workers. Neither
count verifies complete authorship or proves that a merge is protected.
Approval and merge actions remain unavailable.

### Developer-only compatibility tests

These optional tests target NetBox 4.7.7 and NetBox Branching 1.2.5. They are
not required to install or operate the plugin. Run them only in a disposable,
non-production development environment with both plugins enabled:

```sh
/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py test \
  netbox_change_control.tests.test_branching_compatibility
```

Django's test runner creates and destroys a separate test database. Confirm
that database is disposable before running the tests. The authorship test
provisions and deletes a branch in that database. The tests have not yet been
run against a real NetBox installation.

These are compatibility probes, **not** merge safeguards. They check a
temporary validator's behavior at selected UI-form, API-enqueue, job, and
direct-call paths, including known limitations of dry runs and cached
indicators. The authorship probe checks how a sync records its operator.
No actual job is queued by the API probe. Passing does not establish complete
path coverage, enforce approvals, or protect any branch.
