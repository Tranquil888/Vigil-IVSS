"""ONVIF probe CLI: discovery, device info, profiles, stream URI and PTZ test.

    python tools/onvif_probe.py --discover --json
    python tools/onvif_probe.py --host 192.168.1.50 --username admin --password '...' --profiles --json

Credentials are never printed; use only on cameras you are authorized to test.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.onvif import OnvifClient, discover  # noqa: E402
from vigil.telemetry.redaction import redact_text  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--host", default="")
    parser.add_argument("--username", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--auth-mode", choices=("digest", "wsse", "auto"), default="digest")
    parser.add_argument("--wsse-digest", action="store_true")
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--profiles", action="store_true")
    parser.add_argument("--stream-uri", action="store_true")
    parser.add_argument("--ptz", choices=("presets", "move", "stop"), default=None)
    parser.add_argument("--profile-token", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report: Dict[str, Any] = {"ok": True}
    if args.discover:
        devices = discover(timeout=args.timeout)
        report["devices"] = [
            {"xaddrs": item.xaddrs, "types": item.types, "scopes": item.scopes}
            for item in devices
        ]
    if args.host:
        client = OnvifClient(
            args.host,
            args.username,
            args.password,
            timeout=args.timeout,
            auth_mode=args.auth_mode,
            wsse_digest=args.wsse_digest,
        )
        try:
            report["device"] = client.device_information()
            profiles = client.profiles() if (args.profiles or args.stream_uri or args.ptz) else []
            if args.profiles:
                report["profiles"] = [
                    {
                        "token": item.token,
                        "name": item.name,
                        "width": getattr(item, "width", 0),
                        "height": getattr(item, "height", 0),
                    }
                    for item in profiles
                ]
            if args.stream_uri:
                token = args.profile_token or (profiles[0].token if profiles else "")
                report["stream_uri"] = redact_text(client.stream_uri(token)) if token else ""
            if args.ptz:
                token = args.profile_token or (profiles[0].token if profiles else "")
                if args.ptz == "presets":
                    report["presets"] = client.presets(token)
                elif args.ptz == "move":
                    client.continuous_move(token, 0.2, 0.0, 0.0)
                    report["ptz"] = "move sent"
                else:
                    client.stop_ptz(token)
                    report["ptz"] = "stop sent"
        except Exception as err:
            report["ok"] = False
            report["error"] = redact_text(str(err))
    if not (args.discover or args.host):
        parser.print_help()
        return 2
    print(json.dumps(report, indent=2, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
