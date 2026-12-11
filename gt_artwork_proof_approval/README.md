# Artwork Proof Approval — Phase 2

Odoo 20 Community addon by Golok Technology. Version 20.0.2.0.0,
OPL-1, USD 149. Support: patelyash.gokul@gmail.com.

Install from the custom addons path. Dependencies: mail, sale_management and
portal; Python dependencies: Pillow and pypdf. Assign artwork roles explicitly.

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
and fresh customer approval are mandatory. Released artwork cannot be reopened.
No manufacturing authorization is implemented in this phase.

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

Phase 3 retains production release, manufacturing snapshots and production
eligibility enforcement. Reminder automation, certificates, dashboards and
publication packaging remain outside this phase.
