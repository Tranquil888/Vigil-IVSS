# Records of processing (RoPA) starter

**NOT LEGAL ADVICE.** Adapt to the required local template and keep current.
Complete one row per deployment/site; do not copy without verification.

| Field | Entry |
|---|---|
| Controller / DPO contact | [ ] |
| Processing name | Local camera surveillance with optional face recognition |
| Categories of data subjects | Visitors, staff, residents, enrolled people, unknown visitors |
| Categories of personal data | Video, timestamps, camera/zone, event metadata, snapshots, face embeddings, audit/user records, optional notification payloads |
| Special categories | Biometric data for identification (where face recognition is enabled) |
| Purpose | Security, incident review, known-person alerting, access control integration |
| Lawful basis | [legitimate interests / consent / legal obligation / contract] |
| Sources | Local cameras, ONVIF/RTSP sources, enrolled photos supplied by operator |
| Recipients | Local administrators/operators/viewers; configured notification channels only |
| Transfers outside EEA | None by default; review notification channel destinations |
| Storage locations | `<data_dir>/vigil.db`, snapshots, people photos, recordings, backups |
| Retention | Continuous [ ] days; motion [ ] days; events [ ] days; snapshots follow events; logs [ ] days |
| Security measures | Secret vault, scrypt passwords, sessions/CSRF/RBAC, audit log, optional embedding encryption, TLS/proxy, backups |
| AI Act / biometric notes | Face recognition opt-in; prohibited-use checks; DPIA/FRIA reference |
| Data subject rights | Export/delete runbook and audit trail |
| Processor/third parties | Model sources (user-fetched; InsightFace non-commercial terms), optional channels |
| Review date / owner | [ ] |
