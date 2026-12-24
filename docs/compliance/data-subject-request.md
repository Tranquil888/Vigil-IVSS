# Data subject request (DSR) runbook

**NOT LEGAL ADVICE.** Verify identity and legal deadlines with counsel; do not
disclose data about other people when exporting clips or snapshots.

1. Log the request (date, requester, scope, identity verification) in the
   deployment's DSR register. Do not put unnecessary identity documents in
   Vigil.
2. Export the enrolled person's record as JSON:
   `vigil people export <ID> --json` (admin, audited). It includes metadata,
   photo references, embeddings and linked events. Review and redact other
   people before disclosure.
3. If recording footage or snapshots are in scope, locate clips by camera and
   time range and export with `blur`/redaction where required. Do not hand over
   raw footage of third parties without legal review.
4. For deletion: `vigil people delete <ID> --delete-events --delete-snapshots
   --yes` removes the person, photos/avatar, embeddings, cached face state,
   linked events and unreferenced snapshots, and writes an audit record. Use
   the web UI/API with `people.delete` permission (admin) when no shell is
   available. Backups and exports are separate copies; apply your backup
   retention/erasure procedure and record it.
5. Unknown visitors: identify clusters via `vigil clusters list --json`, then
   `vigil clusters delete <ID> --yes --delete-snapshots` or the web review UI.
6. Confirm completion to the requester within the legal deadline and retain
   only the minimum evidence of handling required by law.

Never claim deletion from immutable backups or exports you have not handled.
