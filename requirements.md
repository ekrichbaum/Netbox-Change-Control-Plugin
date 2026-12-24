# Change Control Requirements

This living document records intended behavior and proposed design, not
implemented features. Update it as decisions are made. The project is
pre-alpha; see [Current implementation](#current-implementation).

## Goal and scope

- Provide change control for NetBox, initially targeting 4.7.7, linked to
  multiple existing NetBox objects, including inventory devices.
- Require a compatible NetBox Branching installation and a dedicated branch
  for each request. Request-related supported inventory edits are staged in
  that branch; the plugin controls their merge.
- Allow direct NetBox changes outside a request, except for the intended
  protection against deleting linked objects. Consequently this plugin cannot
  guarantee that all production changes follow this workflow.
- Support audit needs relevant to SOC 2, ISO 27001, PCI DSS, HIPAA, and SOX
  where applicable. Neither a schema nor use of this plugin establishes
  compliance.

## Definitions

| Term | Meaning |
| --- | --- |
| Change request | Governance record describing a proposed change, its branch, and its lifecycle. |
| Requester | NetBox user who initiates the change request. |
| Change revision | A preserved version of the change plan and affected objects. |
| Branch | Dedicated NetBox Branching workspace used to stage supported inventory changes. |
| Approval requirement | A role-based sign-off required for a particular request revision and branch diff. |
| Approval record | A user's decision for a specific approval requirement and reviewed revision and diff. |
| Audit event | A chronological record of a significant action, actor, and outcome. |
| PIR | Post-implementation review, including review notes and, where required, manager sign-off. |

## Intended workflow

### 1. Initiation and isolation

The requester creates a draft with a title, description, business reason,
impact, urgency, change type, risk assessment, method of procedure (MOP), pre- and post-change testing,
test and rollback plans, teams involved, notification requirements, and
requested date. Multiple existing NetBox objects, including devices, can be
associated with the request.

The initial inventory association is informational and selects objects from
Main only; branch-created objects are not selectable. The selected types are
devices, virtual machines, sites, racks, device and virtual-machine interfaces,
IP addresses, prefixes, VLANs, circuits, and the installed applications,
application types, software, and software versions provided by
[`netbox_applications`](https://github.com/ekrichbaum/netbox_applications).
Associations do not authorize changes or protect branch merges.

Linked Main objects must be protected from deletion through supported
application paths while linked. Preserve historical identity snapshots, but
do not expose historical names when the viewer's access cannot be verified.
Deletion protection, concurrency, cross-schema behavior, and historical access
still need real NetBox and PostgreSQL validation.
An application deletion signal alone does not serialize deletion against
concurrent link creation. Branching connections search the branch schema
before Main, so a table absent from the branch may resolve to Main even when
the branch connection is used. A guard must account for both cases.

The plugin provisions or binds a dedicated branch and tracks provisioning
failures. The change request is `Draft`; this is not necessarily the branch's
own status. Request-related changes must be staged in the branch, not directly
in main. Both newly created and existing branches are intended to be eligible
for protection; an existing branch whose history or dedication cannot be
verified must fail closed. Existing branches require verifiable history from
branch creation; administrator attestation alone is not sufficient. An
independent history source is not currently integrated, so existing branches
cannot yet satisfy this requirement through the plugin. An informational
reference alone is not binding.

### 2. Validation and approval

On submission, run preflight checks for branch readiness, drift and conflicts
against main, and applicable NetBox custom validation. Record the results.
Derive priority from impact and urgency, and derive role-based approval
requirements from priority and change type. The requester and any user who
authored changes in the branch cannot approve. Approval requires an
authenticated, eligible user for the required role.

Review applies to a particular revision and branch diff. A material plan
change or branch change invalidates existing approvals and returns the request
to draft. Prior revisions and decisions remain available for audit. The adopted
priority matrix and approval rules are described in policy version 1 below.

### 3. Maintenance and merge

An authorized plugin action or scheduled job may start a merge only after
successful checks, required approvals, and
`window_start <= current time <= window_end`. An approved emergency change may
bypass the window and must receive a post-implementation review. Revalidate
the current revision, branch diff, readiness, conflicts, permissions, and
window at execution time; fail closed if any prerequisite cannot be verified.

Record merge attempts, actual start and end times, outcomes, and correlation
to resulting NetBox `ObjectChange` records. The merge must be atomic to the
extent supported and tested by the branching implementation; do not assume a
wrapper transaction can atomically include background jobs, other database
connections, or external effects. Recovery must explicitly reconcile a merge
that succeeds while recording its result fails.

### 4. Verification and closure

Capture verification and notification outcomes. Emergency changes require PIR
notes and manager sign-off before closure. Failed changes require a separate
PIR after entering the terminal state. Both remain in an open compliance queue
until their PIR requirements are completed.

Once `Completed`, `Failed`, or `Rolled Back`, the request, approvals, and
existing audit records are read-only through the application. New audit events
may still be appended for access, administrative actions, or corrections.
A failed request's required PIR is recorded separately without modifying the
terminal request, and the request remains in the open compliance queue until
the PIR is complete. A failed implementation is not retried by modifying the
failed request: submit a new request with the necessary changes or a new date.
Corrections must preserve the original record rather than silently modifying it.

## Proposed database structure

This is a logical blueprint, not a migrated schema. Exact Django models,
constraints, cross-schema behavior, permissions, and integration must be
validated against the deployed NetBox and NetBox Branching versions. Store
timestamps as timezone-aware instants.

### ChangeRequest

Proposed as a NetBox `NetBoxModel` with a dedicated, unique branch relationship
protected from deletion. Its interaction with branch routing and global
governance records requires validation before selecting the actual foreign-key
or exemption design.

| Fields | Purpose |
| --- | --- |
| `ticket_number` | Unique generated internal identifier, for example `CHG-2026-0001`; generation must be concurrency-safe. |
| `external_ticket_url`, `external_ticket_id` | Optional external ITSM references. |
| `branch` | Unique relationship to the dedicated `netbox_branching.Branch`, with deletion protection. |
| `title`, `description`, `reason` | Summary, details, and business justification. |
| `change_type` | Standard, Normal, or Emergency. |
| `status` | Draft, Pending Review, Approved, Scheduled, In Progress, Completed, Failed, Rolled Back, or Cancelled. |
| `impact`, `urgency`, `priority` | Impact: Low/Medium/High; urgency: Low/Medium/High/Critical; priority: calculated P1–P4 using an agreed matrix. |
| `security_relevant` | Explicit security-relevance assessment; unassessed drafts remain distinct from a negative assessment. |
| `risk_assessment` | Assessment of the change's risks. |
| `method_of_procedure` | Steps for implementing the change; optional while the request is a draft. |
| `pre_change_testing`, `post_change_testing` | Tests to perform before and after implementation, respectively. |
| `test_plan`, `rollback_plan`, `verification_plan` | Test approach, recovery plan, and verification criteria or evidence; test and rollback plans are required before leaving Draft. |
| `teams_involved` | Teams responsible for, consulted on, or otherwise involved in the change. |
| `notification_requirements`, `notifications_sent` | Required communications and an explicit attestation; a checkbox alone does not prove delivery. |
| `requester`, `implementer` | Protected references to the initiating and assigned implementing NetBox users, plus historical identity snapshots. |
| `requested_date`, `window_start`, `window_end` | Requested implementation time and approved maintenance window. |
| `actual_start`, `actual_end` | System-recorded merge start and completion times. |
| `requires_pir` | Flag indicating that a separate PIR is required. |
| `current_revision` | Reference to the current preserved plan and review cycle. |

Mutable request fields above describe the current view; reviewed values must
also be preserved in the associated revision.

### Supporting records

| Record | Key fields and purpose |
| --- | --- |
| `ChangeRevision` | Request, revision number, actor, timestamp, and immutable snapshots of the material plan and policy inputs. Unique revision number per request. |
| `RevisionObject` | Revision, NetBox object type and ID, and historical display-name snapshot; multiple objects per revision. |
| `ApprovalRequirement` | Revision, required role (`PEER`, `CAB`, `SECURITY`, or `MANAGEMENT`), policy version, and any ordering or quorum information. Satisfaction is derived from valid decisions, not trusted as an independently writable boolean. |
| `ApprovalRecord` | Requirement, approver and identity snapshot, decision (`APPROVED` or `REJECTED`), comments, time, and reviewed revision and diff snapshot. Preserve prior decisions when a revision is invalidated. |
| `BranchSnapshotSummary` | Revision and review cycle, object create/update/delete counts, canonicalization version, digest algorithm, SHA-256 digest, and capture time. Preserve each approved snapshot, rather than overwriting a single record on the request. |
| `AuditEvent` | Request, revision where applicable, actor and identity snapshot, event type, old and new status, timestamp, optional IP address, and structured details. Append-only in application paths. |
| `MergeAttempt` | Request, revision, branch snapshot, initiating actor, start/end timestamps, job or operation identifier, result and error details. Supports retries and reconciliation without overwriting prior attempts. |
| `ObjectChangeLink` | Merge attempt and resulting NetBox `ObjectChange` identifier, retaining an appropriate historical snapshot if logs are later removed. Exact correlation mechanism requires verification. |
| `PostImplementationReview` | Request, review notes, completion state, and preserved versions, recorded separately from terminal requests. |
| `PIRSignoff` | Request, reviewer and identity snapshot, sign-off time, and review decision or comments. Links the sign-off to the reviewed PIR version. |

User and object deletion must not silently erase historical evidence. Restrict
or protect relevant references and preserve minimal stable identity snapshots;
avoid exposing object details to users without the necessary permissions.

### Integrity and security guardrails

- Only authorized actors may submit, approve, create or bind branches, merge,
  record PIR, or close requests. Role membership, branch authorship, and
  separation of duties must be verified server-side on every relevant path.
  If branch authors cannot be identified reliably, approval must fail closed;
  model validation alone does not cover bulk updates, direct SQL, or all APIs.
- Approval is valid only for the current revision, required policy, and
  reviewed branch diff. Define deterministic canonical serialization of all
  material changes before hashing; a bare digest is not proof of authenticity
  or sufficient protection from privileged tampering.
- Prevent a branch edit or relevant main change between final verification and
  merge, or detect it safely and abort; revalidate after sync. Implement
  locking and concurrency control only after verifying the branching
  plugin's transaction and job behavior.
- Save state transitions, revision snapshots, decisions, and associated audit
  events transactionally where they share a database transaction. Enforce
  uniqueness and race protection for approvals, ticket numbers, and branch
  associations. Never report success after an unrecorded failure.
- Protect associated branches from deletion throughout the required retention
  period, subject to a defined controlled disposal process. A Django
  `pre_delete` signal alone is not protection against direct SQL or privileged
  administrators.
- Restrict historical records against updates and deletes in all supported
  application paths, including bulk operations. `save()` and `delete()`
  overrides alone do not ensure immutability. Use least privilege, backups,
  and independently protected audit exports as appropriate.
- Do not put secrets, protected health information, or payment card data in
  free-text fields unless an approved handling process permits it. Define
  retention, legal holds, evidence access, and export policies before use.

### Branching integration constraints

NetBox Branching 1.2.5 documents branch statuses including `New` and `Ready`,
not `Draft`. Its [plugin development guide](https://github.com/netboxlabs/netbox-branching/blob/v1.2.5/docs/plugin-development.md)
states that models without branching support may write to main even when a
branch is active, and that relationships between global and branchable models
have integrity constraints. Therefore the requirement for branch-only staging
must be limited to verified branchable models or unsupported edits must be
blocked; branch selection by itself is insufficient.

The same guide describes merge validators and lifecycle signals. Confirm their
coverage for UI, API, jobs, and direct invocation before relying on them to
prevent bypasses. Branch status alone does not establish that there are no
conflicts or that custom validation passed. Branch authorship, stable diff
hashing, merge correlation, safe global governance storage, and transaction
boundaries remain integration work to verify with a real installation.

Source inspection of Branching 1.2.5 identifies specific limitations:
`Branch.can_merge` is cached on the instance; committed `Branch.merge()` calls
check it, but dry runs skip the validator. The API can enqueue a merge job
before the job checks that validator. A sync may also create synthetic
`ObjectChange` records attributed to the sync operator, so treating every
record's user as an original branch author is not reliable. Seven isolated
merge-validator compatibility probes passed on the NetBox installation with
Branching 1.2.5. They use mocks and do not establish protection in live web or
job workers. An internal blocking foundation now registers a validator and
an uncached pre-merge receiver, backed by an initially empty table in the
existing NetBox database. No supported action creates merge blocks. Drafts can
reference an existing branch for information only; this does not protect it.
The receiver also blocks dry runs; its probes simulate blocked branches and
jobs in the management-command process. Missing tables or database errors
abort affected checks. In Branching 1.2.5, the pre-merge signal runs before the
branch status is changed to merging, without an enclosing transaction covering
both operations. A merge can pass that signal before a concurrent block is
created, then continue after it is created. Locking only the binding operation
cannot prevent this: merge and binding need a verified shared atomic exclusion
mechanism before blocks can be enabled safely.

Branch deletion protection and authorship also remain unresolved, so this is
not an operational safeguard. A superuser-only web diagnostic and an on-demand
job diagnostic passed in one sampled web process and one sampled worker, but
cannot prove coverage of all workers or merge safety. Draft association,
global visibility, and selected view, edit, and object-level restrictions were
also manually exercised. These are point-in-time checks, not complete coverage. The
authorship compatibility test has not been run on the installation. A
read-only management command reported four unmerged records and two recorded
user IDs on a test branch, without missing user IDs or username snapshots.
These observations do not verify complete authorship or merge protection.

The preferred deployment approach must leave unrelated branches independently
mergeable through the UI; ordinary users do not require the Branching merge
API. This access policy is not implemented or validated. Branching 1.2.5
checks the merge permission in its UI and API, but
its API uses a plain DRF `ModelViewSet` and the merge action checks
`has_perm()` without explicitly restricting the branch queryset for the
`merge` action. In NetBox 4.7.7's default configuration, the API's POST
permission check uses the branch `add` permission, not the object-level
`merge` permission. A constrained model-level `has_perm()` does not itself
check an individual branch. Consequently, per-branch merge constraints
alone are not a verified protection for the API path. The merge job also
calls `Branch.merge()` without rechecking the initiating user's permissions.
Pending jobs, privileged server-side calls, and superusers require separate
controls. Permission changes alone do not close the concurrent
merge-and-binding race; no permission changes have been made or validated for
this purpose.

#### Branch creation investigation

In Branching 1.2.5, saving a new `Branch` normally creates a provisioning
job; the UI sets its owner to the requesting user. NetBox 4.7.7 creates the
job record and schedules its RQ enqueue on transaction commit. Consequently,
an enqueue failure after commit can leave a persisted branch and job even if
the request reports an error. A retry must reconcile existing records rather
than blindly create another branch. This behavior is based on source
inspection, not a live failure test.

Provisioning is asynchronous: `New` or `Provisioning` is not `Ready`.
Branching marks failed provisioning as `Failed`; an interrupted partial
provision cannot be resumed and its documented recovery is to delete and
create a new branch. Existing Change Control branch references protect the
branch from deletion and reserve it for a draft, so a failed branch associated
at creation needs an explicit, audited recovery and retention design before
automatic creation is implemented. The chosen policy is to retain failed
branches and their history and allow a replacement without deleting them; the
draft UI now supports this for branches in `Failed` status. It shows the
associated branch's status and links to Branching for job details; it does not
reconcile lost queue entries or provide a retry for branches stuck in `New`.
Creation and recovery have not been tested with real NetBox or RQ. Branch
creation remains informational: it does not establish complete
authorship, dedication, or merge protection.

## Decisions still needed

- Implementation and enforcement details for role membership, standard-change
  model eligibility, and emergency classification authorization.
- Detailed lifecycle transitions, cancellation handling, and emergency
  window bypass authorization.
- How branch authors are identified reliably and how an existing branch
  qualifies as dedicated and safe to bind.
- How manual or otherwise external branch merges are prevented for bound
  branches, given that unrelated direct production edits remain allowed.
  Plugin approval and merge actions remain disabled until branch authorship and
  external merge protection can be verified. This does not block existing
  NetBox Branching merge interfaces.
- Enforcement of inventory deletion protection and authorization for
  historical snapshots, branch creation failure recovery, and object-change
  correlation.
- Retention, legal holds, deletion, evidence export, and whether attachments or
  external evidence references are required.

## Approval policy version 1

The priority and approval policy below is adopted as version 1. Its controls
are not yet implemented as an operational workflow.

Impact is assessed by blast radius and known dependencies, not object count:
Low is narrowly scoped with minimal consequences; Medium affects multiple
devices, a service, or a contained group of users; High affects critical
infrastructure, significant operations, or substantial security or compliance
exposure. Urgency measures the consequences of delay, not the preferred date:
Low can be deferred, Medium fits a normal planning cycle, High means delay
creates significant risk, and Critical requires immediate action.

| Impact / urgency | Low | Medium | High | Critical |
| --- | --- | --- | --- | --- |
| High | P2 | P2 | P1 | P1 |
| Medium | P3 | P2 | P2 | P1 |
| Low | P4 | P3 | P3 | P2 |

Priority, separately assessed risk, and change type are distinct: P1 does not
automatically qualify as Emergency. Risk considers likelihood, complexity,
recoverability, and security implications.

For Normal changes, P3 and P4 require PEER; P2 requires PEER and CAB; and P1
requires PEER, CAB, SECURITY, and MANAGEMENT. SECURITY is additionally
required at any priority when the change materially affects authentication or
authorization, network boundaries, firewall or access-control policies,
sensitive or regulated infrastructure, security monitoring or logging,
encryption, certificates, key management, or a security-control exception.
Security relevance must be explicitly assessed when it cannot be determined
automatically; it must not be inferred solely from object type. A user can hold
multiple roles, subject to the proposed separation-of-duties rules below.

Normal reviews proceed in the order PEER, SECURITY, CAB, MANAGEMENT, skipping
roles not required by the policy. Each required role needs one affirmative
decision from a different person. Emergency reviews may run concurrently:
P1 and P2 require MANAGEMENT and CAB; P3 and P4 require MANAGEMENT and PEER;
SECURITY is additionally required when the change is security-sensitive.
All required approvals must precede merge. An authorized requester must justify
emergency classification, and an authorized actor must approve that
classification. An unavailable approver does not reduce the quorum.

Role membership is mapped to NetBox groups `change-peer-approvers`,
`change-cab-members`, `change-security-approvers`, and
`change-management-approvers`. At approval time the user must be active,
authenticated, in the required role, and authorized to review both the request
and its branch changes. The requester, implementer, branch authors, and users
who already approved another role for this revision are ineligible. Record
membership evidence. Disabled accounts or explicitly revoked authorization
invalidate affected approvals; later group membership changes alone do not.
Rejection records the decision, prevents approval, and returns the request for
revision without discarding previous decisions.

For future authorship checks, treat every user recorded on a branch change,
including sync operators, as a potential author. If completeness cannot be
established, approval must fail closed; absence from recorded changes does not
establish eligibility. This policy is not yet enforced by an approval workflow.
A standalone authorship decision can exclude observed users but cannot clear
an unobserved user or authorize an approval. No current evidence source can
verify complete history; administrator attestation alone is insufficient.
The read-only inspection always treats history as unverified.
The intended audit scope covers changes made through NetBox UI, API, and jobs.
Privileged direct database and shell writes are outside this trust boundary.
The plugin has not yet verified that all in-scope writes produce complete,
durable attribution; unsupported or unattributed changes must fail closed.
NetBox 4.7.7's `handle_changed_object` does not record a change when
`current_request` is absent, and Branching 1.2.5 temporarily disconnects
NetBox's change handlers during sync and migration jobs. Therefore, observing
the normal change-log signal alone cannot establish complete job coverage.
NetBox's asynchronous view and API jobs explicitly apply request processors,
including event tracking, but the general `JobRunner` does not do so on behalf
of every job. These paths need separate verification rather than a blanket
assumption that all jobs are either attributed or unattributed.
Only individually verified job types may eventually be accepted for protected
branches; other or unidentified job activity must fail closed for approval.
NetBox job records can be associated with an arbitrary object or no object, so
their presence or absence alone does not establish which branch a job changed.
No job type is currently verified for this workflow.

An eligible Standard change inherits authorization from an active, immutable,
versioned pre-approved model; it does not fabricate a per-request approval.
It must be P3 or P4, low risk, repeatable, within the model's scope and
restrictions, and have applicable test and rollback procedures. Model approval
requires PEER and CAB, plus SECURITY when relevant. Models have an owner,
authorization date, expiration, and a 12-month review interval, and can be
suspended or revoked. Scope, risk, procedure, security, or branch-diff
deviations remove eligibility. Eligibility and model lifecycle enforcement
remain to be implemented and validated.

## Current implementation

The repository is pre-alpha and not ready for operational use. A draft-only UI
persists change plans, informational existing-branch references, preserved
revisions, and creation/revision audit events;
it calculates priority, previews Normal and Emergency approval roles after an
explicit security assessment, and enforces NetBox object permissions on its paths.
The preview does not authorize approvals, assess Standard model eligibility, or
approve Emergency classification. Existing drafts remain unassessed after the
assessment migration; historical revision snapshots are unchanged.
Drafts may optionally assign a visible active user as implementer; changing or
removing an assignment requires permission to view the current user as well.
Existing inactive assignments can be retained. The current user reference is
protected from deletion and revisions preserve an identity snapshot. Viewing
an assignment or snapshot is subject to user visibility. Assignment grants no
permissions and does not establish approval eligibility.
Draft details also identify missing test and rollback plans and security
assessment. These partial checks do not establish submission readiness or
verify branch readiness, conflicts, authorship, or merge protection.
Draft viewers can browse permitted Main inventory; editors can add and remove
informational references to visible objects. Revisions preserve identity
snapshots; removed or currently inaccessible references are redacted in the UI.
The application deletion guard checks active references and locks the target
row. Limited real NetBox/Branching and link-first PostgreSQL concurrency checks
have passed; deletion-first concurrency and other paths remain unverified.
It requires READ COMMITTED isolation. Missing migrations or
database errors can block deletion of supported objects even if unlinked.
Neither these links nor the guard protect branch merges.
Draft editors with Branching add, view, and change permissions can request a
new informational branch or replace a failed one. The branch and revision are
recorded before asynchronous provisioning is confirmed. Pending or stuck
creation, enqueue failures, and recovery need real integration validation.
Installation and draft add/edit have also been manually exercised in NetBox;
permissions, branching, and concurrency still need real integration validation.
The governance models are global plain Django models rather than
`NetBoxModel` subclasses because branch isolation is inappropriate for these
records; cross-schema routing must still be verified.

The standalone prototype models two sequential named approvals in memory; this
is superseded by role-based routing. Priority and Normal/Emergency role
calculations are not connected to an authorization or submission workflow.
The branch reference requires Branching 1.2.5; its historical references reserve
the branch for one draft and protect the branch record from deletion through
Django. This does not prevent direct schema deprovisioning or establish merge
protection. There is no API, submission, approval, or merge action. The internal merge-blocking hooks do not establish
operational protection; no branches are blocked by default. No compliance or
operational guarantees are made.

## Repository layout

```text
README.md                       Overview and test commands
requirements.md                 Living requirements and definitions
pyproject.toml                  Python package metadata
netbox_change_control/
  __init__.py                   NetBox plugin registration
  models.py                     Draft, revision, and audit records
  services.py                   Transactional draft persistence
  forms.py, views.py, urls.py   Draft-only UI
  migrations/                   Django schema migrations
  templates/                    Draft-only templates
  policy.py                     Standalone priority and approval-role policy
  workflow.py                   In-memory approval prototype
tests/
  test_policy.py                Priority and approval-role policy tests
  test_workflow.py              Standalone workflow tests
integration_tests/              Django tests with NetBox stubs
```

Additional models, migrations, views, and integration components will be
defined as their design is established.
