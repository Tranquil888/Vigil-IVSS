"""Read and write the TOML config without losing comments on scalar sections."""

from __future__ import annotations

import glob
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set

import tomlkit

from ..permissions import tight_chmod
from .models import VigilConfig

try:  # Python 3.11+
    import tomllib as _toml_reader
except ModuleNotFoundError:  # pragma: no cover - exercised on 3.9
    import tomli as _toml_reader


class ConfigError(ValueError):
    """A config file exists but cannot be used."""


def defaults_dict() -> Dict[str, Any]:
    return VigilConfig().model_dump(mode="json", exclude_none=True)


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _home_for(
    env: Mapping[str, str], home: Optional[Path]
) -> Path:
    if home is not None:
        return Path(home)
    value = env.get("HOME") or env.get("USERPROFILE")
    return Path(value) if value else Path.home()


def default_config_path(
    env: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> Path:
    values = os.environ if env is None else env
    explicit = values.get("VIGIL_CONFIG")
    if explicit:
        return Path(explicit)
    system = platform or sys.platform
    home_dir = _home_for(values, home)
    if system == "win32":
        appdata = values.get("APPDATA")
        root = Path(appdata) if appdata else home_dir / ".config"
        return root / "Vigil" / "config.toml"
    xdg = values.get("XDG_CONFIG_HOME")
    root = Path(xdg).expanduser() if xdg else home_dir / ".config"
    return root / "vigil" / "config.toml"


def read_toml(path: Path) -> Dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return _toml_reader.load(handle)
    except _toml_reader.TOMLDecodeError as err:
        raise ConfigError("%s is not valid TOML: %s" % (path, err)) from err
    except OSError as err:
        raise ConfigError("cannot read %s: %s" % (path, err)) from err


def _parse_env_scalar(value: str) -> Any:
    """Parse an environment override as a TOML literal, falling back to text."""
    text = value.strip()
    try:
        parsed = _toml_reader.loads("value = %s" % text)
        if isinstance(parsed, dict) and "value" in parsed:
            return parsed["value"]
    except Exception:
        pass
    return value


def _env_overrides(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    values = os.environ if env is None else env
    result: Dict[str, Any] = {}
    for key in sorted(values):
        if not key.startswith("VIGIL__"):
            continue
        parts = [part.lower() for part in key[len("VIGIL__") :].split("__") if part]
        if len(parts) < 2:
            continue
        cursor = result
        for part in parts[:-1]:
            child = cursor.get(part)
            if not isinstance(child, dict):
                child = {}
                cursor[part] = child
            cursor = child
        cursor[parts[-1]] = _parse_env_scalar(values[key])
    return result


def _load_raw(
    path: Path,
    seen: Optional[Set[Path]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    resolved = path.resolve()
    seen = set() if seen is None else seen
    if resolved in seen:
        raise ConfigError("include cycle detected at %s" % path)
    seen.add(resolved)
    raw = read_toml(path)
    raw = dict(raw) if isinstance(raw, dict) else {}
    includes = raw.get("include", [])
    if includes:
        if not isinstance(includes, list) or not all(
            isinstance(item, str) for item in includes
        ):
            raise ConfigError("%s: include must be a list of paths" % path)
        merged: Dict[str, Any] = {}
        for pattern in includes:
            matches = sorted(
                glob.glob(str((path.parent / pattern).resolve()), recursive=True)
            )
            for match in matches:
                candidate = Path(match)
                if not candidate.is_file():
                    continue
                merged = deep_merge(merged, _load_raw(candidate, seen, env))
        merged = deep_merge(merged, raw)
        raw = merged
    overrides = _env_overrides(env)
    if overrides:
        raw = deep_merge(raw, overrides)
    return raw


def load_config(
    path: Optional[Path] = None, *, env: Optional[Mapping[str, str]] = None
) -> VigilConfig:
    target = Path(path) if path is not None else default_config_path()
    if not target.exists():
        raw = _env_overrides(env)
    else:
        raw = _load_raw(target, env=env)
    schema = raw.get("schema", 1)
    if schema not in (1, 2):
        raise ConfigError(
            "%s: unsupported config schema %r (this version supports 1 and 2)"
            % (target, schema)
        )
    # Schema 1 is the 2.3 layout; all existing sections keep their names and
    # defaults, so migration is additive and in-memory until saved.
    raw = dict(raw)
    raw["schema"] = 2
    try:
        return VigilConfig.model_validate(deep_merge(defaults_dict(), raw))
    except Exception as err:  # pydantic raises ValidationError
        raise ConfigError("%s is not a valid Vigil config: %s" % (target, err)) from err


def _is_same(current: Any, wanted: Any) -> bool:
    if isinstance(current, (list, tuple)) and isinstance(wanted, (list, tuple)):
        return list(current) == list(wanted)
    return current == wanted


def _apply(table: Any, data: Dict[str, Any]) -> None:
    """Write data into a tomlkit table, keeping untouched items and comments."""
    for key, value in data.items():
        if value is None:
            # None means "unset" for optional config sections/fields; remove
            # any stale key so cleared API fields don't survive a save.
            if key in table:
                del table[key]
            continue
        if isinstance(value, dict):
            if key not in table or not isinstance(table[key], (dict, tomlkit.items.Table)):
                table[key] = tomlkit.table()
            _apply(table[key], value)
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            # Arrays of tables are rebuilt. Comments inside [[cameras]] do not
            # survive an edit, which is the documented cost of structured edits.
            if key in table:
                del table[key]
            array = tomlkit.aot()
            for item in value:
                entry = tomlkit.table()
                _apply(entry, item)
                array.append(entry)
            table[key] = array
        elif isinstance(value, list) and not value:
            # Deleting the last rule/camera leaves an empty list. Assigning a
            # plain empty list over an existing array of tables raises in
            # tomlkit 0.12; remove the key instead (the model default is []).
            if key in table:
                del table[key]
        else:
            if key in table and _is_same(table[key], value):
                continue
            table[key] = value


def save_config(
    path: Path, config: VigilConfig, secrets=None
) -> None:
    from ..secrets import SecretStore, protected_config, has_credentials

    if secrets is None:
        secrets = SecretStore(resolve_data_dir(config))
    safe = protected_config(config, secrets)
    data = safe.model_dump(mode="json", exclude_none=False)
    document = tomlkit.document()
    if path.exists():
        try:
            document = tomlkit.parse(path.read_text(encoding="utf-8"))
        except Exception as err:
            raise ConfigError("%s is not valid TOML: %s" % (path, err)) from err
    _apply(document, data)
    parent = path.parent
    created = not parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    if created:
        tight_chmod(parent, 0o700)
    mode = 0o600
    if path.exists():
        # Tighten legacy 0644 files to 0600 while preserving the deliberate
        # root:vigil 0640 system config installed under /etc/vigil.
        existing_mode = path.stat().st_mode & 0o777
        if existing_mode & ~0o640:
            mode = 0o600
        else:
            mode = 0o600 | (existing_mode & 0o040)
    fd, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(tomlkit.dumps(document))
            handle.flush()
            os.fsync(handle.fileno())
        tight_chmod(temporary, mode)
        os.replace(str(temporary), str(path))
        tight_chmod(path, mode)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def resolve_data_dir(
    config: VigilConfig,
    override: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> Path:
    if override is not None:
        return Path(override)
    if config.storage.data_dir:
        return Path(config.storage.data_dir).expanduser()
    values = os.environ if env is None else env
    env_dir = values.get("VIGIL_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    system = platform or sys.platform
    home_dir = _home_for(values, home)
    if system == "win32":
        local = values.get("LOCALAPPDATA")
        if local:
            return Path(local) / "Vigil"
        return home_dir / ".vigil"
    xdg = values.get("XDG_DATA_HOME")
    root = Path(xdg).expanduser() if xdg else home_dir / ".local" / "share"
    target = root / "vigil"
    legacy = home_dir / ".vigil"
    if not target.exists() and legacy.exists():
        return legacy
    return target
