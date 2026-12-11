# Artwork Proof Approval — Phase 1

Odoo 20 Community addon by Golok Technology. Version 20.0.1.0.0,
OPL-1, USD 149. Support: patelyash.gokul@gmail.com.

Install `gt_artwork_proof_approval` from a custom addons path. Required Odoo
modules are `mail` and `sale_management`; Python requires Pillow and pypdf.
Portal and manufacturing integration are deferred. No Enterprise modules are
required. Assign artwork roles explicitly after installation.

## Workflow

Create a standalone request or link a sales order/line you can read. A sales
line derives its order and product; customer and company must match. Assign a
designer, then upload PDF, PNG or JPEG through **Upload New Version**. The first
file becomes V001. Only the assigned designer or an Artwork Manager may edit
the draft. An existing active draft must be edited or explicitly deleted
before another upload. Revision notes are mandatory after V001.

Only an Artwork Manager can **Submit for Internal Review**. This records the
user and time, verifies file integrity, freezes the version and moves the
request to In Review. It does not deliver an email or record customer approval.
A later upload creates a new draft, retaining the submitted version unchanged.
Ownership and sales references remain frozen after the first submission.
Cancellation is manager controlled. Requests retain their audit history;
archive them instead of deleting them. Explicit deletion of an unused current
draft preserves audit descriptions and never reuses its allocated number.
Deleting an unsubmitted revision restores the prior submitted version and its
existing In Review state without changing the original submission identity/time.

Approved/released states are reserved data values. Phase 1 exposes no action
to enter them, approve as a customer, reopen them, or release to production.

## Permissions

| Role | Requests/history | Draft files | Workflow/configuration |
| --- | --- | --- | --- |
| Artwork User | Create own; read own; edit own draft information | Read own | None |
| Artwork Designer | Read assigned | Upload/edit/delete unused assigned drafts | None |
| Artwork Manager | Manage permitted companies | Upload/edit drafts; never replace submitted bytes | Internal submit, cancel, artwork configuration |
| Artwork Production User | No access in Phase 1 | No access | Deferred released-artwork access |
| Other internal, portal, public | No access | No access | None |

Odoo 20 `ir.access` group permissions carry role domains. Mandatory global
company restrictions intersect those permissions. Combined roles add
their permissions. Sales access is not implicitly granted: linking sales
records requires existing standard Sales permissions. Audit events have no
ordinary create/write/delete rights. Server-only methods record actual
operations, without caller-supplied authorization flags.

## Storage, privacy and integrity

Files use `fields.Binary(attachment=False)` in PostgreSQL, including short-lived
upload wizards. They do not create `ir.attachment` records, public URLs or raw
filestore paths. Back up the database to preserve artwork bytes and checksums;
database size and WAL/backup volume grow with artwork history. Odoo's ordinary
filestore must still be backed up for other application data. Restrict database
administrator and backup access: trusted administrators can read database bytes.

The default limit is 25 MB, configurable per company within 1–100 MB. Turnaround
is 1–365 days. Format checks use decoded bytes, strict PDF parsing and Pillow
verification/loading. Encrypted/active/embedded-content PDFs, unsupported formats,
spoofed extensions, unsafe filenames, empty and malformed files are rejected.
Image pixels, PDF pages and traversed objects have limits. This is basic format
validation, not antivirus scanning or print preflight.

SHA-256, MIME type, byte length, upload user/time and sanitized filename are
server generated. Binary exports (including nested relation exports) are blocked.
Authorized sessions may read files through RPC and the standard binary routes;
model ACLs, record rules and field restrictions apply. Artwork binary routes
reject token access entirely, including limited-field token bypasses. No
artwork bytes or checksums are posted to chatter or logs.

Current pointers and version allocation serialize by updating the parent row.
Odoo's REPEATABLE READ isolation aborts stale concurrent writers; the standard
request transaction retry mechanism can retry them. SQL unique constraints
protect references and version numbers, and partial unique indexes protect
the single-current and single-draft invariants. Never catch a PostgreSQL
serialization failure and continue in the same transaction.

## Verification

Run `.test/run_phase1.py` with the project virtualenv Python and access to local
PostgreSQL. It creates a uniquely named **new** database, installs the addon,
runs only this addon's discovered tests and writes logs under `.test/`.
`last_run.json` identifies the database. Synthetic test records are retained in
that isolated database, including committed race fixtures. The launcher does
not update or delete an existing database. No release ZIP is generated.

Tests use non-administrator roles, real ORM views and metadata, HTTP binary
routes, and separate PostgreSQL transactions for concurrency. This is backend
UI-contract verification. Browser appearance, CSS and responsive rendering
are not observed or claimed. Detailed evidence and acceptance mapping live
in `.test/` and are retained for subsequent phases.
