# Retention policy guidance

**NOT LEGAL ADVICE.** Set retention using counsel, business need and
proportionality. Do not keep data indefinitely by default.

Vigil stores data in `<data_dir>` (default `%LOCALAPPDATA%\Vigil` on Windows
or `~/.local/share/vigil` on Linux):

- **Events and snapshots:** `storage.event_retention_days` (default 90). The
  DB writer prunes older events, orphan snapshots, tracklets, clusters and
  notification logs hourly.
- **Recordings:** `record.continuous_days`, `record.motion_days`,
  `record.event_days`/`detection_days`/`alert_days`, plus `record.max_size_gb`
  and `record.min_free_gb`. Locked/exported clips are not auto-deleted.
- **Logs:** `storage.log_retention_days` (default 14).
- **Backups/exports:** not covered by app retention; define a separate
  schedule and deletion procedure. Encrypt or restrict access.

Use the most restrictive retention that meets the purpose. Review `vigil
doctor --json`, `GET /api/diagnostics`, storage stats and `/api/recordings`
periodically. For individual deletion use `vigil people delete ID
--delete-events --delete-snapshots --yes` or the web People/Audit flow; for
bulk erasure use `vigil events delete --camera/--person/--before --yes` and
`vigil clusters delete --yes`. Record the request and result in the audit log.
