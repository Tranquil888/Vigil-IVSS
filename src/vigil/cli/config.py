"""Config, doctor, and secret-vault CLI commands."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

import tomlkit

from ..config.loader import (
    ConfigError,
    _parse_env_scalar,
    default_config_path,
    load_config,
    read_toml,
    save_config,
)
from ..diagnostics import build_report, format_report
from ..paths import data_dir
from ..permissions import private_file, tight_chmod
from ..secrets import (
    SecretError,
    SecretStore,
    protected_config,
    resolve_camera_sources,
    unresolved_channel_secrets,
)


def cmd_config_path(args) -> int:
    configured = getattr(args, "config", None)
    path = Path(configured) if configured else default_config_path()
    print(str(path))
    return 0


def cmd_config_validate(config, data_path, args) -> int:
    copy = config.model_copy(deep=True)
    try:
        store = SecretStore(data_dir(config, data_path))
        resolve_camera_sources(copy, store)
    except SecretError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    missing = [camera.id for camera in copy.cameras if camera.source == "vault"]
    if missing:
        print(
            "Vigil: no stored secret for camera(s): %s" % ", ".join(missing),
            file=sys.stderr,
        )
        return 2
    missing_channel = unresolved_channel_secrets(copy)
    if missing_channel:
        print(
            "Vigil: no stored notification secret for: %s"
            % ", ".join(missing_channel),
            file=sys.stderr,
        )
        return 2
    cameras = len(config.cameras)
    enabled = sum(1 for camera in config.cameras if camera.enabled)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {"ok": True, "cameras": cameras, "enabled": enabled},
                indent=2,
            )
        )
    else:
        print("Config OK: %d camera(s), %d enabled." % (cameras, enabled))
    return 0


def _config_target(args) -> Path:
    configured = getattr(args, "config", None)
    return Path(configured) if configured else default_config_path()


def _get_dotted(data: Any, key: str) -> Any:
    cursor = data
    for part in key.split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            raise KeyError(key)
        cursor = cursor[part]
    return cursor


def _set_dotted(data: Dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    cursor = data
    for part in parts[:-1]:
        child = cursor.get(part)
        if not isinstance(child, dict):
            child = {}
            cursor[part] = child
        cursor = child
    cursor[parts[-1]] = value


def _del_dotted(data: Dict[str, Any], key: str) -> bool:
    parts = key.split(".")
    cursor = data
    for part in parts[:-1]:
        if not isinstance(cursor, dict) or part not in cursor:
            return False
        cursor = cursor[part]
    if not isinstance(cursor, dict) or parts[-1] not in cursor:
        return False
    del cursor[parts[-1]]
    return True


def _raw_main(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    return read_toml(path)


def _data_path(args) -> Optional[Path]:
    value = getattr(args, "data_dir", None)
    return Path(value) if value else None


def _validate_raw(target: Path, raw: Dict[str, Any]):
    payload = dict(raw)
    payload["schema"] = 2
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=".vigil-validate-", suffix=".toml", dir=str(target.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(tomlkit.dumps(payload))
        return load_config(temp_path, env={})
    finally:
        try:
            temp_path.unlink()
        except OSError:
            pass


def _write_document(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(tomlkit.dumps(document))
            stream.flush()
            os.fsync(stream.fileno())
        tight_chmod(temp_path, 0o600)
        os.replace(str(temp_path), str(path))
        tight_chmod(path, 0o600)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _document_for(path: Path):
    if path.exists():
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    return tomlkit.document()


def _set_table_value(document, key: str, value: Any) -> None:
    parts = key.split(".")
    cursor = document
    for part in parts[:-1]:
        if part not in cursor or not isinstance(cursor[part], dict):
            cursor[part] = tomlkit.table()
        cursor = cursor[part]
    cursor[parts[-1]] = value


def _del_table_value(document, key: str) -> bool:
    parts = key.split(".")
    cursor = document
    for part in parts[:-1]:
        if part not in cursor or not isinstance(cursor[part], dict):
            return False
        cursor = cursor[part]
    if parts[-1] not in cursor:
        return False
    del cursor[parts[-1]]
    return True


def cmd_config_get(args) -> int:
    target = _config_target(args)
    try:
        config = load_config(target)
        data = config.model_dump(mode="json", exclude_none=True)
        value = _get_dotted(data, str(args.key))
    except (ConfigError, KeyError) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    if isinstance(value, (dict, list, bool)) or value is None:
        print(json.dumps(value))
    else:
        print(value)
    return 0


def cmd_config_set(args) -> int:
    target = _config_target(args)
    try:
        raw = _raw_main(target)
        value = _parse_env_scalar(args.value)
        _set_dotted(raw, str(args.key), value)
        _validate_raw(target, raw)
        document = _document_for(target)
        _set_table_value(document, str(args.key), value)
        _write_document(target, document)
    except Exception as err:
        print("Vigil: could not set %s: %s" % (args.key, err), file=sys.stderr)
        return 2
    print("Set %s = %s" % (args.key, json.dumps(value, default=str)))
    return 0


def cmd_config_unset(args) -> int:
    target = _config_target(args)
    try:
        raw = _raw_main(target)
        if not _del_dotted(raw, str(args.key)):
            print("Vigil: config key %s is not set." % args.key, file=sys.stderr)
            return 1
        _validate_raw(target, raw)
        document = _document_for(target)
        if not _del_table_value(document, str(args.key)):
            print("Vigil: config key %s is not set." % args.key, file=sys.stderr)
            return 1
        _write_document(target, document)
    except Exception as err:
        print("Vigil: could not unset %s: %s" % (args.key, err), file=sys.stderr)
        return 2
    print("Unset %s" % args.key)
    return 0


def _flatten_lines(value: Any, prefix: str = "") -> list:
    lines = []
    if isinstance(value, dict):
        for key in sorted(value):
            lines.extend(
                _flatten_lines(value[key], "%s.%s" % (prefix, key) if prefix else str(key))
            )
    else:
        lines.append("%s = %s" % (prefix, json.dumps(value, sort_keys=True)))
    return lines


def cmd_config_diff(args) -> int:
    left_path = _config_target(args)
    right_path = Path(args.other)
    try:
        left_config = load_config(left_path, env={})
        right_config = load_config(right_path, env={})
        store = SecretStore(
            data_dir(left_config, _data_path(args))
        )
        left = protected_config(left_config, store).model_dump(
            mode="json", exclude_none=True
        )
        right = protected_config(right_config, store).model_dump(
            mode="json", exclude_none=True
        )
    except ConfigError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    diff = list(
        difflib.unified_diff(
            _flatten_lines(left),
            _flatten_lines(right),
            fromfile=str(left_path),
            tofile=str(right_path),
            lineterm="",
        )
    )
    if not diff:
        print("No configuration differences.")
        return 0
    print("\n".join(diff))
    return 1


def cmd_config_migrate(args) -> int:
    target = _config_target(args)
    try:
        raw = dict(_raw_main(target))
        if target.exists():
            shutil.copy2(str(target), str(target) + ".bak")
        raw["schema"] = 2
        _validate_raw(target, raw)
        document = _document_for(target)
        document["schema"] = 2
        _write_document(target, document)
    except Exception as err:
        print("Vigil: could not migrate config: %s" % err, file=sys.stderr)
        return 2
    print("Migrated %s to schema 2." % target)
    return 0


def cmd_config_export(args) -> int:
    target = _config_target(args)
    try:
        config = load_config(target, env={})
        store = SecretStore(data_dir(config, _data_path(args)))
        safe = protected_config(config, store)
        data = safe.model_dump(mode="json", exclude_none=True)
        fmt = getattr(args, "format", "toml") or "toml"
        if fmt == "json":
            text = json.dumps(data, indent=2, sort_keys=True) + "\n"
        else:
            text = tomlkit.dumps(data)
        output = getattr(args, "output", None)
        if output:
            out_path = Path(output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text, encoding="utf-8")
            private_file(out_path, 0o600)
            print("Exported configuration to %s." % out_path)
        else:
            print(text, end="")
    except Exception as err:
        print("Vigil: could not export config: %s" % err, file=sys.stderr)
        return 2
    return 0


def cmd_config_import(args) -> int:
    target = _config_target(args)
    source = Path(args.input_file)
    try:
        imported = load_config(source, env={})
        if target.exists():
            shutil.copy2(str(target), str(target) + ".bak")
        store = SecretStore(data_dir(imported, _data_path(args)))
        save_config(target, imported, secrets=store)
        private_file(target, 0o600)
    except Exception as err:
        print("Vigil: could not import config: %s" % err, file=sys.stderr)
        return 2
    print("Imported %s into %s." % (source, target))
    return 0


def cmd_doctor(config, data_path, args, context_factory=None) -> int:
    from ..core.app_context import AppContext

    factory = context_factory or AppContext
    context = None
    try:
        context = factory(config, data_path=data_path)
        report = build_report(context)
        if getattr(args, "json", False):
            print(json.dumps(report, indent=2, default=str))
        else:
            print(format_report(report))
        return 0
    except Exception as err:
        print("Vigil: doctor failed: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            try:
                context.shutdown(timeout=2.0)
            except Exception:
                pass


def _store(config, data_path) -> SecretStore:
    return SecretStore(data_dir(config, data_path))


def cmd_secrets_set(config, data_path, args) -> int:
    if not getattr(args, "stdin", False):
        print(
            "Vigil: pipe the camera source into stdin and pass --stdin.",
            file=sys.stderr,
        )
        return 2
    value = sys.stdin.readline().strip()
    if not value:
        print("Vigil: a camera source URL is required on stdin.", file=sys.stderr)
        return 2
    try:
        _store(config, data_path).set(args.camera_id, value)
    except (SecretError, OSError) as err:
        print("Vigil: could not store the secret: %s" % err, file=sys.stderr)
        return 1
    print("Stored secret for camera %s." % args.camera_id)
    return 0


def cmd_secrets_list(config, data_path, args) -> int:
    try:
        keys = _store(config, data_path).keys()
    except (SecretError, OSError) as err:
        print("Vigil: could not read secrets: %s" % err, file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(keys, indent=2))
    else:
        for key in keys:
            print(key)
    return 0


def cmd_secrets_delete(config, data_path, args) -> int:
    try:
        deleted = _store(config, data_path).delete(args.camera_id)
    except (SecretError, OSError) as err:
        print("Vigil: could not delete the secret: %s" % err, file=sys.stderr)
        return 1
    if not deleted:
        print("Vigil: no secret stored for camera %s." % args.camera_id, file=sys.stderr)
        return 1
    print("Deleted secret for camera %s." % args.camera_id)
    return 0
