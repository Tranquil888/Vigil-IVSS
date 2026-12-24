# Incident response starter

**NOT LEGAL ADVICE.** Align with your legal breach-notification duties and
counsel; deadlines and regulators vary by jurisdiction.

1. **Detect/triage:** unexpected login/lockout spikes, new admin/API key,
   camera offline, disk-full deletion, failed notification deliveries, exposed
   web port, leaked credential, corrupted DB or suspicious export.
2. **Contain:** stop `vigil serve`/GUI if credentials or host may be
   compromised; block the network path; revoke sessions/API keys by disabling
   users or changing passwords (`AuthStore` invalidates sessions on password
   change); rotate camera/notification secrets in the vault; remove exposed
   exports/backups. Preserve relevant logs and `/api/audit` before cleanup.
3. **Eradicate/recover:** patch/update, restore from a verified backup
   (`/api/backups`), verify DB integrity and model/provider status with `vigil
   doctor --json`, re-enable only loopback/TLS-protected access, and confirm
   face-recognition opt-in state.
4. **Assess:** data categories affected (video/snapshots, biometric
   embeddings/photos, user/audit data, secrets), individuals affected, likely
   risk to rights and freedoms. Consult counsel on notification to individuals,
   regulators and processors within statutory deadlines. Preserve evidence.
5. **Learn:** document root cause, timeline, actions and verification; add
   tests/monitoring; review retention and access; update DPIA/RoPA and notices.
