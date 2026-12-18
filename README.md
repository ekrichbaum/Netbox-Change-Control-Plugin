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

The plugin provides a draft-only UI, persistent draft revisions, creation and
revision audit events, and priority calculation. It also contains an older
in-memory approval prototype and independent policy calculations; neither is
connected to an authenticated approval workflow.

The draft implementation has not been tested in NetBox or NetBox Branching.
It does **not** provide an API, inventory links, branch creation or binding,
submission, approvals, or merge controls. Existing NetBox Branching operations
are not restricted. Do not rely on it for change management or compliance evidence.
Approver eligibility, retention, access controls, evidence integrity, and
operational procedures must be addressed before use.

The project aims to support evidence relevant to SOC 2, ISO 27001, PCI DSS,
HIPAA, and SOX as applicable. It does not establish compliance or guarantee
that any control is satisfied. Direct NetBox changes are not blocked.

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

Use a disposable, non-production NetBox 4.7.7 installation. Install the plugin
from this source, enable `netbox_change_control` in `PLUGINS`, and run NetBox's
migrations. Grant the appropriate `view`, `add`, and `change` permissions for
change request drafts. Under Plugins, create and edit a draft and verify its
priority and revision history. Check that unauthorized users and users with
constrained object permissions cannot view or edit excluded drafts. With
NetBox Branching installed, also verify that drafts remain global when a
branch is active. These checks do not establish merge safety.
