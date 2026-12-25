# Competitive comparison (working table)

Free/open-source and local-first NVR comparison. Verify vendor features,
licensing and pricing at publication time; this table is not marketing copy.
Data points come from `docs/competitive-plan.md` and public vendor research
(December 2026).

| Capability | Vigil (this plan work) | Frigate 0.18 | Blue Iris 6.1.9.5 | Nx Witness | Synology Surveillance Station | ZoneMinder |
|---|---|---|---|---|---|---|
| License | MIT | MIT (Frigate+ optional paid model tier) | Proprietary one-time + support | Proprietary quote | Proprietary per-channel | GPL |
| Local-first / no cloud required | Yes | Yes | Yes | Yes | Yes (NAS) | Yes |
| Face recognition depth | Calibrated thresholds, per-person overrides, tracklet voting, unknown grouping, opt-in, review/CLI/UI | Built-in small/large embeddings, temporal voting, off by default | Built-in AI/facial recognition | Analytics/integrations | Analytics add-ons | Weak/third-party |
| Recording modes + retention | Continuous/motion/event days, size/free-space policy, 10 s segments, stream-copy first, OpenCV fallback | 10 s stream-copy, continuous/motion/alert retention | Continuous/motion/triggered, export | Continuous/event, retention rules | Continuous/event, retention | Continuous/event, retention |
| Playback/timeline/export | Web timeline/list, range streaming, clip export/redaction | Timeline/History/Explore, export | Timeline/export, UI3 | Rich playback/export | Timeline/export | Events/playback |
| Web/desktop UI + mobile | Frigate-style desktop app (first-run wizard, Open Web UI, snapshot gallery) + responsive web UI with Events gallery, Live tiles, playback timeline/export, `/zones` canvas editor, edit forms, tabbed settings, Models/Notifications pages; no native mobile app | Yes (modern web UI) | UI3 + mobile apps | Desktop/web/mobile | Web/mobile | Web |
| Auth/RBAC/audit | First-run admin, scrypt, sessions/CSRF, admin/operator/viewer, API keys, per-user TOTP/2FA + recovery codes, host-header hardening, audit | Auth/RBAC | User roles | Roles/LDAP etc | Roles | Users/groups |
| ONVIF discovery/PTZ | WS-Discovery, profiles, RTSP resolve, PTZ basics | ONVIF/PTZ | ONVIF/PTZ | Broad ONVIF/PTZ | ONVIF/PTZ | ONVIF |
| Object detection | Optional license-gated ONNX + person gate + zones/rules | Broad detector/hardware matrix | Built-in AI/OpenVINO/TensorRT | Analytics/integrations | Analytics | External |
| Live restream | WebRTC/MSE signaling through Vigil's authenticated WebSocket/HTTP proxy to go2rtc, MJPEG built-in fallback; WebRTC media port must be reachable | WebRTC/MSE/HLS, go2rtc | WebRTC/HLS/MJPEG | WebRTC/HLS | WebRTC/HLS | MJPEG/WebRTC |
| Hardware decode/accelerators | Per-camera FFmpeg rawvideo hardware modes (nvdec/qsv/vaapi/d3d11va/videotoolbox) with stderr evidence + fallback, OpenCV decode reporting, CUDA/OpenVINO/DirectML/CoreML/ROCm/XNNPACK via ONNX Runtime; hardware evidence still requires a reference-host probe | Broad accel matrix | QSV/NVENC/DXVA/D3D12 | Broad | NAS-specific | Varies |
| Notifications | SMTP, webhook HMAC, MQTT (optional), ntfy, Telegram, rules/quiet hours, delivery log | MQTT/HA/webhooks | Email/MQTT/push | Integrations | Email/push | Email/webhooks |
| Scale claim | 64-128 target requires soak; honest benchmark harness | Mature multi-camera scale | 128 cameras | Large deployments | NAS channel limits | Varies |
| Privacy/compliance tooling | Face opt-in, DSR export/delete, audit, retention guidance, compliance templates, redaction export | Limited | Limited | Enterprise features | Limited | Limited |

## Notes

- Frigate's hardware breadth and object-detection maturity exceed Vigil; Vigil
  competes on calibrated local face-recognition depth, privacy/compliance
  tooling, Windows desktop/headless simplicity and no paid model tier.
- InsightFace weights remain non-commercial research only; Frigate's
  Frigate+ paid model tier is a commercial feature Vigil will not copy.
- Verify current official pricing/features before quoting in user-facing
  material.
