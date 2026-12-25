# Compliance starter pack

**NOT LEGAL ADVICE.** These templates are engineering aids, not legal advice.
Consult qualified counsel in every jurisdiction where Vigil is deployed before
publishing notices, relying on retention settings, or processing biometric
data. Verify the current EU AI Act Regulation (EU) 2024/1689 consolidated text
(including the 27/07/2026 amendments) and applicable local law yourself.

Vigil is local-first: no cloud service, no telemetry, no model calls to a
remote service. Deployers remain responsible for lawful basis, notices,
access controls, retention and data-subject requests. Face recognition is off
by default for new installs created by `vigil setup` or the example headless
config, and requires an explicit opt-in confirmation.

## Use boundary

Do not use Vigil for prohibited or high-risk practices without legal review,
including: emotion recognition in the workplace or education; biometric
categorisation by sensitive attributes; social scoring; untargeted face
scraping; or real-time remote biometric identification in publicly accessible
spaces for law enforcement. Audio recording is off by default because consent
rules vary by jurisdiction.

## Templates

- [Signage and privacy notice](signage-and-privacy-notice.md)
- [DPIA starter](dpia-starter.md)
- [Records of processing (RoPA) starter](ropa-starter.md)
- [Retention policy guidance](retention-policy.md)
- [Data subject request runbook](data-subject-request.md)
- [Incident response](incident-response.md)

## Jurisdiction checklist (verify with counsel)

- **EU/EEA:** GDPR lawful basis and special-category data rules; AI Act
  deployer transparency/fundamental-rights impact assessment (FRIA)
  applicability; worker consultation; signage. Reference the current
  consolidated AI Act text rather than secondary summaries.
- **United States:** Illinois BIPA written release/retention; Texas CUBI;
  Washington biometric identifiers; California CPRA sensitive personal
  information and notice/access/deletion rights; state camera/audio laws.
- **United Kingdom:** UK GDPR/Data Protection Act 2018; ICO biometric guidance.
- **Canada:** PIPEDA and provincial privacy laws; transparency and consent.
- **Australia:** Privacy Act/APPs and surveillance device laws.
- **Brazil:** LGPD legitimate interest/consent and biometric data rules.

Keep a copy of the signed approval, notices, access list, retention settings,
audit export and DSR log with the deployment record.
