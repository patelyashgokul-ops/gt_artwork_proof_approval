# Artwork Proof Approval

Odoo 20 Community addon by Golok Technology. Version 20.0.5.0.0,
OPL-1, USD 149. Support: patelyash.gokul@gmail.com.

Install from the custom addons path. Dependencies: mail, sale_management and
portal and sale_mrp (which brings mrp and sale_stock); Python dependencies:
Pillow and pypdf. Assign artwork roles explicitly, together with the standard
Sales, Manufacturing and Product permissions needed for each user's duties.

## Customer review

Create an artwork request, assign a designer and upload PDF, PNG or JPEG.
Only the assigned designer or Artwork Manager may upload or edit a draft.
Revision notes are mandatory after V001. Ownership and sales references freeze
after first submission. Files and audit history cannot be copied.

An Artwork Manager explicitly authorizes active portal contacts of the customer
organization and artwork company. The exact customer contact may default when
it has a valid portal account; sibling contacts never inherit authorization.
Reviewers require email addresses. Additional reviewers and revocations are
audited and serialized against customer decisions.

**Send for Review** verifies the file, reviewers and deadline, freezes the
version, starts a review cycle and queues an authenticated invitation without
artwork attachments or public tokens. **Resend Review Invitation** has a
five-minute duplicate-click cooldown. Customer Review shows actual Odoo mail
states: outgoing means queued, sent means processed by the mail transport,
exception means failed. Queue creation does not establish delivery or reading.

Customers use **My Artwork Proofs** at `/my/artwork`. They can search/filter
only authorized records, preview/download submitted files, compare two visible
versions, post plain-text version-specific comments, request corrections with
a reason, or confirm approval of the exact version using an unchecked checkbox.
The first terminal decision ends that cycle. Historical comments and decisions
are immutable. Approval records server-derived identities, UTC timestamps,
customer/product/file snapshots and SHA-256 over the exact stored bytes.
This is approval evidence, not a regulated or qualified digital signature.

Corrections require a new upload and submission. Replacing an in-review version
creates a private draft and prevents decisions on the earlier version. Deleting
an unused replacement draft can restore the prior submitted review; version
numbers are never reused. A subsequent submission starts a fresh cycle.

After approval, **Request New Revision** requires a reason and a new file with
revision notes in one atomic wizard operation. It opens a new cycle, clears
`approved_version_id` (effective approval), retains `last_approved_version_id`
(historical approval), and preserves all previous evidence and bytes. Submission
and fresh customer approval are mandatory. Released artwork additionally requires
confirmed manufacturing impact review; active or partially produced jobs must
be resolved before opening a new cycle.

## Authorization and storage

Portal/public users have no generic ORM permissions on proofs, versions,
comments, decisions or audit models. Authenticated portal controllers apply an
exact reviewer, customer organization, active account and company predicate
before retrieving records. Every file/version/compare/POST request repeats
its checks. State-changing routes require POST and Odoo CSRF validation.
Reviewer company membership is an additional boundary, never the sole rule.
Internal roles retain Phase 1 ownership/designer domains and mandatory company
restrictions. Production-only and unrelated internal users have no artwork
access. Managers cannot fabricate or overwrite customer decisions.

Private binaries use PostgreSQL fields with `attachment=False`, including
transient wizards. No artwork attachment, public file token or filestore path is
created. Submitted and approved bytes, names, metadata, relationships and
historical evidence are immutable through normal ORM, import, RPC and binary
operations, including application administrators. Generic binary routes deny
portal users and token bypasses. Binary exports are blocked. Database superusers
and filesystem/database backup administrators remain outside application-level
immutability. Back up PostgreSQL and the normal filestore for other Odoo data.

File validation conservatively parses PDF/PNG/JPEG, rejects unsafe filenames,
active/embedded PDF content, spoofed extensions and malformed files, and applies
size/pixel/complexity limits. This is not malware scanning or print preflight.
Portal files use verified MIME, safe disposition, nosniff, private/no-store and
sandbox response headers. PDF iframes are sandboxed; a secure download fallback
is provided. Integrity verification precedes approval and approved binary
retrieval. Failure blocks the operation, writes a durable server security log,
and separately commits an internal event for already committed files plus an
alert email queue for responsible users/managers. Email delivery is not claimed.
No automatic repair occurs. Initial uncommitted records use durable logging
because independent audit foreign keys cannot reference uncommitted records.

Parent-row writes serialize review decisions, reviewer changes, uploads,
reopening and cancellations at PostgreSQL REPEATABLE READ. Serialization errors
propagate to Odoo's transaction retry. A database UNIQUE(proof_id, approval_cycle)
constraint prevents multiple terminal decisions. Exact retries return existing
evidence without duplicate notifications; conflicting/stale requests fail.
Business operations use savepoints so caught failures leave no partial evidence.

## Upgrade and verification

Upgrading preserves Phase 1 internal submissions as private history. Existing
proofs receive no automatic reviewer grants. Upload and submit a customer-review
version to begin portal review; legacy internal versions never become customer
visible merely by adding a reviewer. Current submitted and historical customer
versions are visible; internal drafts, comments and audit events remain private.

`.test/run_phase2.py` creates a fresh synthetic database. `.test/upgrade_phase2.py`
clones the retained Phase 1 synthetic database and upgrades only the clone.
Use the project virtualenv Python. Actual Odoo-discovered tests remain in `tests/`;
logs, static verification, API notes and completion evidence remain in `.test/`.
No customer database is used for tests and no release ZIP is generated.

Verification uses ORM, real HTTP requests, role-specific backend view metadata,
rendered portal HTML and independent PostgreSQL transactions. Backend checks establish UI contracts. Eight additional isolated headless Edge
screen checks cover portal list, detail, comparison and confirmation at desktop
and mobile widths; screenshots and results are retained under `.test/`. Backend
CSS rendering, physical mobile devices and embedded PDF browser behavior are
not claimed verified. Secure PDF downloads are verified through actual HTTP.

## Sales and production authorization

An Artwork Manager with standard product write access can configure **Artwork
Required** and instructions on the product template. This defaults onto new
sales lines and new manually created manufacturing orders. Product configuration
changes never remove captured requirements. Confirmation or manufacturing
creation locks the sales requirement. Customer, company, product and variant
identity cannot change on artwork-linked lines; use a separate order/line.
Quantity-only changes preserve approval. Copies retain the requirement but
receive no proof, release or manufacturing binding.

An Artwork User with standard sales write access can create missing proofs from
one line or a whole order. The operation is serialized and idempotent. There is
one effective proof per sales line; independently approved files require separate
lines or independently managed proof requests. Cancelled proofs require a
reasoned manager replacement; associated manufacturing requires separate
resolution rather than silent replacement. Cancellation never erases evidence.

Sales confirmation, manufacturing confirmation, planning and reservation are
allowed before artwork approval. Actual execution requires current customer
approval **and** manager release. **Release for Production** requires a note and
explicit wizard confirmation, checks actual stored file bytes and immutable
approval evidence, creates an immutable release, and changes approved → released.
It never starts manufacturing or consumes stock. Repeating release returns the
existing release after fresh validation.

The shared readiness policy validates company, customer, exact product variant,
sales demand, cycle, current version, approval, effective release, binding,
holds and checksums. UI readiness is informational; protected operations perform
fresh validation and parse/hash the exact stored bytes.

Standard single-demand MTO manufacture is traced through `sale_mrp.sale_line_id`
and typed downstream stock-move relationships. Origin text is never authority.
Manual artwork manufacturing requires a manager to choose a compatible released
proof and explicitly identify the intended customer. **Associate / Rebind
Released Artwork** records immutable binding evidence. First authorized execution
also binds an eligible single-demand job if no binding exists. Multiple sales
demands fail closed, even if superficially similar; separate them using standard
Odoo orders. Artwork MO merges are blocked. Multi-level, subcontracting, mixed
demand and custom procurement routes are not certified by this addon; ambiguous
or incompatible source/product associations block artwork execution.

Manually supplying a sales-line relationship is not download authority. Normal
manufacturing users must obtain manager association; trusted procurement retains
its captured exact sales demand, and a changed demand invalidates readiness.

The gate covers MO start/completion, work order start/finish, physical ORM
state/quantity writes, work-center productivity creation and manufacturing stock
picked/completed operations. Reservations with unpicked quantities remain normal.
Ordinary products and unrelated inventory keep standard Odoo behavior. Protected
fields and evidence cannot be altered through imports/RPC or context flags.

Production users additionally need standard access to the manufacturing order.
They can see released reference/version/filename/checksum and approval/release
dates on that order, and download its exact bound file. Every HTTP retrieval
rechecks internal production role, MO access, company, binding, approval, release
and actual byte integrity. They receive no generic proof, version, release or
binding model access. Completed/cancelled jobs permit explicitly historical
bound-artwork retrieval even after a new revision; it is not new-production
authorization. Generic binary routes continue denying production-only users.

## Revision, holds and backorders

After release, **Request New Revision** shows affected job states and requires
impact confirmation, a reason, new file and revision notes. Active/partially
produced jobs block revision. Complete or cancel them using standard manufacturing
resolution as appropriate; this addon never scraps, reverses or reworks stock.
Completed/cancelled jobs retain their exact original bindings and quantities.
Unstarted jobs receive immutable holds; the old release receives append-only
revocation evidence. The new version needs fresh customer approval and release.
Managers must explicitly rebind unstarted jobs and resolve their holds with
reasons before execution. Original bindings and releases remain unchanged.

**Place Artwork Hold** and **Resolve Artwork Hold** are manager-only, reasoned
operations with append-only history. Resolution revalidates artwork and cannot
approve, release, substitute artwork on an active job, or bypass corruption.
A temporary hold on a started job can be resolved only with its original valid
binding. Held jobs cannot execute.

Standard manufacturing splits/backorders preserve sales demand and requirements,
create separate binding evidence when the release is valid, and hold new jobs
when it is invalid. Original bindings remain historical evidence. A split never
creates another release. Ambiguous artwork demand and artwork merges are blocked.

Integrity checks parse and hash the whole approved file at release, download and
each protected execution boundary. Readiness displays and integrity search also
hash the approved bytes without emitting audit/notification side effects. Large files and operations with many move
writes cost additional CPU/memory; validation is never disabled for performance.
Failures preserve evidence and log safe identifiers outside transaction rollback.
Committed file failures also queue internal email and deduplicated manager TODO
activities through the existing independent notification transaction; no partial
release, revision, hold resolution or stock business transaction is committed.
Database superusers, storage administrators and production outside Odoo remain
outside these application controls.

Phase 3 verification and requirement traceability are under `.test/`; runnable
Odoo tests remain in `tests/`. Current UI verification uses ORM view architecture,
field metadata, role/company access and actual HTTP endpoints. Visual CSS,
responsive layout and browser rendering are not verified in this phase. No
Computer Use was used in Phase 3 reverification. The Phase 4 changes below add
reminder automation and PDF evidence. External printing control and publication packaging remain excluded.

For Phase 3 reproduction, run `.test/run_phase3.py` using the project virtualenv
Python for an isolated fresh database, or `.test/upgrade_phase3.py` for a retained
Phase 2 clone. `.test/recheck_phase3.py fresh|upgrade` reruns the discovered suite
on those synthetic databases. Prior Phase 1/2 scripts and reports remain historical
evidence. Session-directory permissions must allow the real HTTP tests to write.

## Phase 4 communication and evidence

Company notification policies are configured by Artwork Managers through
**Artwork Approval → Notification Policy**, independently for each authorized
company. The same fields are available on `res.company` and related
`res.config.settings` fields. Calendar dates use the company's explicit artwork
timezone (default UTC), rather than a cron user's timezone. Recorded event and
transport timestamps are UTC. New review deadlines default to five calendar days.

An hourly bounded scheduler sends one reminder between two days before the
deadline and the deadline date, then at most three overdue reminders. The first
overdue opportunity is the day after the deadline; subsequent opportunities are
at least three company-local calendar days after the last recorded scheduling
date. All intervals and counts are configurable. Missed runs schedule one current
opportunity per reviewer, never a backlog. Skipped or failed overdue opportunities
count toward the configured maximum; managers may retry eligible failures.
Disabling customer reminders does not disable manager escalation or production
security. Escalation defaults to two days overdue and creates its own activity.

`gt.artwork.notification` centralizes invitations, reminders, escalations,
corrections, approvals, releases, revisions, holds and integrity alerts. Exact
responsible recipients are checked for company membership, record access and
current authorization. Deterministic SHA-256 keys have a database uniqueness
constraint; proof locking matches approval and manufacturing workflows. Reviewer
account/contact metadata is locked for authorization revalidation. Standard mail
processing revalidates queued messages before transport. Sent mail cannot be
recalled. “Sent” means acceptance by configured transport, never proof that the
recipient received or read the email.

Notification and separate attempt records retain email snapshots, queue status,
timestamps and safe failure reasons after standard mail records are removed.
Automatic transport retries are not duplicated: an Artwork Manager can retry a
relevant failed/skipped notification up to three times after increasing waiting
periods. The previous queue entry is cancelled before a replacement is queued;
each attempt retains its own evidence. Obsolete or already sent messages cannot
be retried. No artwork bytes, public access tokens or external tracking pixels
are included. Links use configured `web.base.url`, with authenticated access.

Only activities belonging to the notification service are completed by workflow
events. Unrelated activities remain open. Customer decisions are preserved if
mail queueing fails. Committed-file integrity failures use a separate transaction
for failure evidence, a manager notification and an investigation activity; the
failed business transaction is never committed. An advisory lock deduplicates
repeated incidents for a version. Uncommitted uploads have safe operational-log
evidence because another transaction cannot reference their uncommitted records.

Three uncached A4 QWeb reports provide approval certificates, production release
evidence and internal revision history. Future decisions capture artwork title
and sales order snapshots, and releases capture the releasing person's name.
Pre-existing records are preserved; missing historical fields display explicit
unavailable labels. Certificates record historical approval and do not authorize
production or constitute qualified digital signatures. Renderer entry points and
QWeb value providers authorize every requested record, including batches, HTML,
PDF and generic report URLs. Portal certificates require current reviewer
authorization. Production release reports require an authorized manufacturing
binding. Portal customers cannot retrieve internal history or production reports.

Notifications, attempt history, searchable audit categories and proof smart
buttons provide backend follow-up. Phase 5 adds the dashboard below.
Phase 4 verification uses ORM, CLI and real HTTP requests. Generated PDF pages
are inspected as local documents; application browser/CSS/responsive rendering
is a separate, unverified check. See `.test/PHASE4_REPORT.md` for the final
verification outcome, counts, traceability and limitations.

## Getting started with the dashboard

Install **Artwork Proof Approval** from Apps, or back up the database and
filestore and upgrade the technical module after deploying the new code.
Verify Odoo can write its session directory. Set the company artwork timezone,
approval interval, maximum upload size, manager and reminder policy. Configure
an outgoing mail server, company sender, authenticated base URL and the mail
queue and artwork scheduler. Test with an internal recipient before invitations.
Enable the Community PDF renderer and install patched Qt wkhtmltopdf 0.12.6
for the tested configuration. Ensure the report server can fetch Odoo assets.

Artwork Users manage their own requests. Designers work on assigned records.
Managers handle reviewer authorization, evidence, release and holds. Production
users also require standard MRP read access. Without MRP permission manufacturing
statistics are omitted. Portal contacts use My Artwork Proofs, never Dashboard.
Use a proof's approval evidence or a release record to print its report. Customers
can download certificates from the decision history. Check the selected company,
current reviewer assignment and portal login if a certificate is unavailable.

Dashboard is the first Artwork Approval menu. Choose companies in Odoo first.
The dashboard company selector narrows that scope. Customer, responsible user,
designer, product and workflow status narrow authorized active proofs. Cancelled
proofs appear only when selected. Production counts use open artwork-required
jobs, restricted by job product and company. Proof filters restrict those jobs
to matching linked proofs. The reporting period applies only to performance and
customer history. Refresh reads the latest committed data. Clear Filters resets
the selection and period. Opening a card recomputes its authorized records, so
concurrent changes may alter the list between refresh and click.

### Counting rules

* Total and distribution count each selected proof once by current state.
  Draft and Changes Requested are workflow states. Awaiting approval requires
  a live cycle and submitted current version. Overdue is the subset with review
  deadline before today in the company's artwork timezone.
* Approved awaiting release requires matching current approval evidence and
  a missing release. Released requires matching effective release metadata.
  An invalid release needs investigation. An independent production hold can
  still block a job. The chart describes workflow state even when evidence fails.
* Blocked orders fail the shared readiness check using recorded metadata.
  Active holds count distinct open jobs and may overlap blocked jobs. The
  readiness breakdown uses the primary reason and separately flags revision
  conflicts. The first ten blocked jobs are ordered by scheduled start.
  The dashboard does no file scan. Execution and retrieval always recheck bytes.
* Integrity incidents count affected versions whose last incident event is a
  failure. After authorized storage recovery, open the original version and use
  **Verify Restored File** to check it against the original evidence. Closing an
  activity alone does not restore a file. Failed notifications count current
  failed records including exhausted retries needing investigation. Previous
  attempts are excluded. My Pending Activities counts active proof activities
  assigned to the signed-in user. Never sum overlapping cards.
* Customer and designer summaries prioritize overdue reviews then proof volume.
  Open activities in workload belong to assigned proofs regardless of activity
  owner. Customer delays do not score designer performance. Open a row for
  its proofs or use All matching proofs and group by customer or designer.

### Historical measurements

The week begins Monday. Periods include both local calendar dates. UTC instants
are converted to each company's configured timezone before date comparison.
Changing the timezone can move older events between reporting periods. History includes archived and cancelled proofs unless restricted by a selected workflow state. Other proof filters also select the history cohort. Reopening or revoking a release
preserves its original dates. Approval and correction totals use decision time.
Release latency uses release time and the exact linked approved decision.

Calendar hours are elapsed UTC seconds divided by 3600. Response time starts at
the individual submission and ends at either terminal decision. Approval time
starts at the first submission after the preceding successful approval, or the
first customer submission. Revisions count subsequent submitted versions in
that round, including unanswered replacements. First pass is the percentage
of verifiable approved rounds with zero replacements. Gaps in cycle evidence
are excluded. On-time is the percentage approved on or before the deadline
using immutable decision-local date and deadline snapshots, available from
20.0.5.0.0. Prior deadlines are never reconstructed. Samples appear next to
rates and averages. An empty denominator displays Not Available.

### Troubleshooting

For missing records check the Odoo company selector, role, assignment, archived
status and dashboard filters. For late mail check the queue, outgoing server,
reviewer email, schedule and retry time. For production blocks check the
specific job's Artwork Approval tab and resolve the stated demand, release or
hold problem before retrying. For missing PDF layout check the patched renderer,
fonts and report URL. This addon has no physical printer integration or automatic
print preflight. Storage administrators must protect database backups and
restore original artwork bytes without modifying approval evidence.
