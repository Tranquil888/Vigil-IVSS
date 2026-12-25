# Notifications and integrations

Vigil records every alert in the local database and can deliver it to local
desktop toasts and/or configured outbound channels. Channels are disabled by
default; a disabled channel makes no network call. The core application does
not use a cloud service, telemetry, or a vendor account.

## Configuration shape

Channels are an array of tables in `config.toml` (schema 2). Each channel has
an `id` (lowercase slug), a `type`, and optional routing filters:

```toml
[[notifications.channels]]
id = "ops-webhook"
type = "webhook"
enabled = true
url = "https://alerts.example.internal/vigil"
secret = "replace-with-a-long-shared-secret"   # HMAC-SHA256 signing key
events = ["stranger", "camera_offline"]        # empty = all event types
cameras = []                                   # empty = all cameras
persons = []                                   # person ids; empty = all
roles = ["visitor"]                           # person roles; empty = all
zones = []                                     # zone names; empty = all
watchlist_only = false
min_score = 0.0
cooldown_s = 30
quiet_hours = "23:00-07:00"
include_snapshot = false
retries = 2
backoff_s = 0.5
timeout_s = 10

[[notifications.channels]]
id = "office-mail"
type = "smtp"
enabled = false
smtp_host = "smtp.example.internal"
smtp_port = 587
smtp_user = "vigil@example.internal"
smtp_password = "use-a-vault-ref-or-secret-placeholder"
smtp_from = "vigil@example.internal"
smtp_to = ["security@example.internal"]
smtp_tls = true
smtp_starttls = true

[[notifications.channels]]
id = "home-assistant"
type = "mqtt"
enabled = false
mqtt_host = "192.168.1.20"
mqtt_port = 1883
mqtt_username = "vigil"
mqtt_password = "use-a-vault-ref-or-secret-placeholder"
mqtt_topic = "vigil/events"
ha_discovery = true

[[notifications.channels]]
id = "phone-ntfy"
type = "ntfy"
enabled = false
ntfy_url = "https://ntfy.sh"
ntfy_topic = "vigil-your-private-topic"
ntfy_token = ""

[[notifications.channels]]
id = "telegram"
type = "telegram"
enabled = false
telegram_token = ""
telegram_chat_id = ""
```

`desktop` is also accepted as a channel type for explicit desktop-toast
routing. The legacy `[notify]` section controls desktop toast/sound and the
stranger cooldown.

## Channels

| Type | Behavior | Optional extra |
|---|---|---|
| `webhook` | HTTP request with JSON payload; optional `secret` adds `X-Vigil-Signature` HMAC-SHA256 over the body. | none (stdlib) |
| `smtp` | Email with STARTTLS/SMTPS; certificates are verified. | none (stdlib) |
| `mqtt` | Publishes event JSON (QoS 1) and optional Home Assistant discovery/availability topics. | `paho-mqtt>=2.0` (`.[mqtt]`) |
| `ntfy` | HTTP publish to an ntfy server/topic, with optional bearer token. | none (stdlib) |
| `telegram` | Telegram Bot API `sendMessage`. | none (stdlib) |
| `desktop` | Local toast callback where a GUI host is attached; headless reports unavailable. | GUI host |

If an optional dependency is missing, that channel reports an explicit
unavailable reason in its delivery log and does not crash the process.

## Routing, retries and delivery log

- Filters are ANDed: event type (`events`), camera, person, person role,
  zone, watchlist-only, minimum score, and quiet hours
  (`"HH:MM-HH:MM"`, local time).
- `cooldown_s` is per channel; `retries` and `backoff_s` apply to outbound
  HTTP/SMTP/MQTT failures. Attempts, status, reason and error are stored in
  the `notification` table and shown on the web **Notifications** page and
  `GET /api/notifications`.
- Payloads include camera id/name, event type, timestamps, person display
  name/role when known, score and event id/deep link. They never include
  embeddings, thresholds or model internals. Snapshots are attached only when
  `include_snapshot` is enabled.
- Disabled channels return immediately without DNS lookup or socket work.

## Outbound URL safety

Webhook/ntfy URLs must be `http://` or `https://` without embedded
credentials. Loopback, private/RFC1918, link-local, multicast, metadata and
unspecified targets are rejected unless the hostname is an explicitly allowed
local address, and redirects are followed only after re-validating each hop.
Response bodies are capped. If you use an internal hostname, resolve it in
your network/proxy and verify the address is not a metadata/link-local target.

## Secrets

Do not keep long-lived channel passwords/tokens in plaintext in `config.toml`
when the vault is available. Store them with `vigil secrets` or the web
Settings flow; API responses and config exports mask secret fields and header
values whose names look like auth/token/key/secret.

## Home Assistant example

With MQTT enabled and `ha_discovery = true`, Vigil publishes a discovery
config and events under `mqtt_topic` (default `vigil/events`). A minimal
automation can trigger on the event JSON:

```yaml
alias: Vigil stranger alert
trigger:
  - platform: mqtt
    topic: vigil/events
condition:
  - condition: template
    value_template: "{{ trigger.payload_json.type == 'stranger' }}"
action:
  - service: notify.mobile_app_phone
    data:
      title: "Vigil: {{ trigger.payload_json.camera_id }}"
      message: "Stranger detected at {{ trigger.payload_json.ts_start }}"
```

The REST API (`/api/events`, `/api/recordings`, `/api/events/<id>/clip`,
`/api/cameras/<id>/snapshot.jpg`) can be used with an API key
(`Authorization: Bearer <token>`) for pull-based automations.

## Testing locally

Unit and integration tests use local mock servers and real localhost sockets:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/notify tests/test_channels_competitive.py
```

For a manual smoke test, enable a `webhook` channel pointed at a local test
server on `127.0.0.1`, trigger an event (or `vigil notify`/CLI path if
available), and inspect `GET /api/notifications` or the Notifications page for
the delivery status and attempt count. No cloud account is required.
