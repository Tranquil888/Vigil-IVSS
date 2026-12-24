import io
import json
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest
from pydantic import ValidationError

from vigil.cli import main
from vigil.config.loader import (
    ConfigError,
    deep_merge,
    defaults_dict,
    load_config,
    save_config,
)
from vigil.config.models import (
    ChannelConfig,
    ProfileConfig,
    RuleConfig,
    ScheduleConfig,
    VigilConfig,
)


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def local_timestamp(year, month, day, hour, minute=0):
    return time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))


def test_v2_defaults_keep_v1_behavior_and_new_sections():
    cfg = VigilConfig()
    assert cfg.schema == 2
    assert cfg.face.detector == "dlib_cnn"
    assert cfg.api.enabled is False
    assert cfg.api.listen == "127.0.0.1:8080"
    assert cfg.auth.enabled is True
    assert cfg.record.enabled is False
    assert cfg.record.segment_s == 10
    assert cfg.record.codec == "copy"
    assert cfg.hardware.decode == "auto"
    assert cfg.hardware.face.detect_provider == "auto"
    assert cfg.detection.enabled is False
    assert cfg.detection.person_gate_faces is False
    assert cfg.notifications.channels == []
    assert cfg.profiles == {}
    assert cfg.schedules == {}
    assert cfg.rules == []
    assert cfg.privacy.encrypt_embeddings is False


def test_v1_toml_loads_unchanged_and_reports_schema_2(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[inference]
analysis_fps = 5

[[cameras]]
id = "front"
name = "Front"
source = "rtsp://10.0.0.2/sub"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.schema == 2
    assert cfg.inference.analysis_fps == 5
    assert cfg.cameras[0].id == "front"


def test_unknown_section_and_unknown_key_are_actionable_errors(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[api]\nlistne = '0.0.0.0:80'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        load_config(path)
    assert "listne" in str(err.value)
    path.write_text("schema = 99\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_camera_section_overrides_merge_over_global(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[face]
detector = "dlib_cnn"
known_threshold = 0.31

[record]
continuous_days = 5
segment_s = 7

[[cameras]]
id = "gate"
name = "Gate"
source = "rtsp://x"

[[cameras.streams]]
name = "main"
url = "rtsp://x/main"

[[cameras.streams]]
name = "sub"
url = "rtsp://x/sub"

[cameras.face]
detector = "none"

[cameras.record]
continuous_days = 1

[cameras.inference]
analysis_fps = 2

[cameras.detection]
enabled = true

[cameras.hardware]
decode = "qsv"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    camera = cfg.cameras[0]
    assert cfg.face.detector == "dlib_cnn"
    assert cfg.face_for(camera).detector == "none"
    assert cfg.face_for(camera).known_threshold == 0.31
    assert cfg.record_for(camera).continuous_days == 1
    assert cfg.record_for(camera).segment_s == 7
    assert cfg.inference_for(camera).analysis_fps == 2
    assert cfg.detection_for(camera).enabled is True
    assert cfg.hardware_for(camera).decode == "qsv"
    assert cfg.hardware.decode == "auto"
    assert cfg.stream_url(camera, "sub") == "rtsp://x/sub"
    assert cfg.stream_url(camera, "main") == "rtsp://x/main"


def test_profiles_and_schedule_precedence(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
schema = 2

[record]
continuous_days = 5

[profiles.night]
record.continuous_days = 0
face.detector = "none"

[profiles.office]
record.continuous_days = 2

[schedules.office]
days = "mon-fri"
start = "08:00"
end = "18:00"
profile = "office"

[schedules.night]
days = "*"
start = "22:00"
end = "06:00"
profile = "night"

[[cameras]]
id = "gate"
name = "Gate"
source = "rtsp://x"
profile = "night"

[cameras.record]
continuous_days = 4
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    camera = cfg.cameras[0]
    # No schedule active: camera override beats profile, profile beats global.
    daytime_free = local_timestamp(2026, 12, 24, 20, 0)
    assert cfg.active_profile(camera, daytime_free) == "night"
    assert cfg.active_schedule(camera, daytime_free) is None
    assert cfg.record_for(camera, daytime_free).continuous_days == 4
    assert cfg.face_for(camera, daytime_free).detector == "none"
    # Office schedule active Wednesday 10:00: schedule profile wins.
    office_time = local_timestamp(2026, 12, 23, 10, 0)
    assert cfg.active_profile(camera, office_time) == "office"
    assert cfg.active_schedule(camera, office_time).profile == "office"
    assert cfg.record_for(camera, office_time).continuous_days == 2
    # Saturday 10:00 is not office; the camera's own profile remains.
    saturday = local_timestamp(2026, 12, 26, 10, 0)
    assert cfg.active_profile(camera, saturday) == "night"
    assert cfg.active_schedule(camera, saturday) is None
    # Overnight schedule: 23:00 and 02:00 active, 12:00 inactive.
    assert cfg.active_profile(camera, local_timestamp(2026, 12, 24, 23, 0)) == "night"
    assert cfg.active_profile(camera, local_timestamp(2026, 12, 25, 2, 0)) == "night"
    assert cfg.active_profile(camera, local_timestamp(2026, 12, 26, 12, 0)) == "night"
    assert cfg.active_schedule(camera, local_timestamp(2026, 12, 26, 12, 0)) is None


def test_include_glob_merges_camera_files(tmp_path):
    cfg_dir = tmp_path / "cfg"
    (cfg_dir / "cameras").mkdir(parents=True)
    (cfg_dir / "cameras" / "gate.toml").write_text(
        '[[cameras]]\nid = "gate"\nname = "Gate"\nsource = "rtsp://g"\n',
        encoding="utf-8",
    )
    main = cfg_dir / "config.toml"
    main.write_text(
        'include = ["cameras/*.toml"]\n[api]\nlisten = "127.0.0.1:9000"\n',
        encoding="utf-8",
    )
    cfg = load_config(main)
    assert [camera.id for camera in cfg.cameras] == ["gate"]
    assert cfg.api.listen == "127.0.0.1:9000"


def test_env_overrides_apply_typed_values(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("[face]\nmin_votes = 2\n", encoding="utf-8")
    monkeypatch.setenv("VIGIL__API__LISTEN", "127.0.0.1:9123")
    monkeypatch.setenv("VIGIL__FACE__MIN_VOTES", "4")
    monkeypatch.setenv("VIGIL__RECORD__ENABLED", "true")
    cfg = load_config(path)
    assert cfg.api.listen == "127.0.0.1:9123"
    assert cfg.face.min_votes == 4
    assert cfg.record.enabled is True


def test_invalid_profile_and_references_are_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[profiles.bad]
face.unknown_key = 1

[[cameras]]
id = "front"
name = "Front"
source = "0"
profile = "missing"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)
    with pytest.raises(ValidationError):
        VigilConfig.model_validate(
            {
                "profiles": {"night": {"face": {"unknown_key": 1}}}
            }
        )
    with pytest.raises(ValidationError):
        VigilConfig.model_validate(
            {
                "rules": [
                    {
                        "name": "after hours",
                        "camera": "missing",
                        "when": ["stranger"],
                        "actions": ["notify:webhook"],
                    }
                ]
            }
        )
    with pytest.raises(ValidationError):
        VigilConfig.model_validate(
            {
                "rules": [
                    {"name": "dup", "when": ["person"]},
                    {"name": "dup", "when": ["stranger"]},
                ]
            }
        )
    with pytest.raises(ValidationError):
        VigilConfig.model_validate(
            {"schedules": {"bad": {"start": "25:00", "profile": "x"}}}
        )


def test_channel_and_rule_models_have_safe_defaults():
    cfg = VigilConfig(
        notifications={
            "channels": [
                {"id": "hook", "type": "webhook", "url": "https://example.test/h"}
            ]
        },
        rules=[
            {
                "name": "night stranger",
                "when": ["stranger"],
                "actions": ["notify:hook"],
                "zone": "walkway",
            }
        ],
    )
    channel = cfg.notifications.channels[0]
    assert isinstance(channel, ChannelConfig)
    assert channel.type == "webhook"
    assert channel.retries == 2
    assert isinstance(cfg.rules[0], RuleConfig)
    assert isinstance(ScheduleConfig(profile="night"), ScheduleConfig)
    assert isinstance(ProfileConfig(record={"continuous_days": 0}), ProfileConfig)


def test_cli_config_get_set_unset_diff_migrate_export_import(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("# comment\nschema = 1\n[face]\nmin_votes = 2\n", encoding="utf-8")
    code, out, err = run_cli(["config", "get", "face.min_votes", "--config", str(path)])
    assert code == 0, err
    assert out.strip() == "2"

    code, out, err = run_cli(
        ["config", "set", "face.min_votes", "4", "--config", str(path)]
    )
    assert code == 0, err
    assert load_config(path).face.min_votes == 4
    assert "# comment" in path.read_text(encoding="utf-8")

    code, out, err = run_cli(
        ["config", "set", "face.known_threshold", "0.9", "--config", str(path)]
    )
    assert code == 2
    assert load_config(path).face.known_threshold == 0.28

    code, out, err = run_cli(["config", "unset", "face.min_votes", "--config", str(path)])
    assert code == 0, err
    assert load_config(path).face.min_votes == 2

    other = tmp_path / "other.toml"
    other.write_text("[api]\nlisten = '127.0.0.1:9001'\n", encoding="utf-8")
    code, out, err = run_cli(
        ["config", "diff", "--config", str(path), "--other", str(other)]
    )
    assert code == 1
    assert "listen" in out

    code, out, err = run_cli(["config", "migrate", "--config", str(path)])
    assert code == 0, err
    assert (tmp_path / "config.toml.bak").exists()
    text = path.read_text(encoding="utf-8")
    assert "schema = 2" in text

    exported = tmp_path / "export.json"
    code, out, err = run_cli(
        [
            "config",
            "export",
            "--config",
            str(path),
            "--output",
            str(exported),
            "--format",
            "json",
        ]
    )
    assert code == 0, err
    data = json.loads(exported.read_text(encoding="utf-8"))
    assert data["schema"] == 2

    imported = tmp_path / "imported.toml"
    imported.write_text(
        "[api]\nlisten = '127.0.0.1:9100'\n", encoding="utf-8"
    )
    code, out, err = run_cli(
        ["config", "import", str(imported), "--config", str(path)]
    )
    assert code == 0, err
    assert load_config(path).api.listen == "127.0.0.1:9100"
    assert (tmp_path / "config.toml.bak").exists()


def test_save_config_round_trips_new_sections(tmp_path):
    cfg = VigilConfig()
    cfg.api.listen = "127.0.0.1:9090"
    cfg.record.continuous_days = 2
    path = tmp_path / "config.toml"
    save_config(path, cfg)
    loaded = load_config(path)
    assert loaded.api.listen == "127.0.0.1:9090"
    assert loaded.record.continuous_days == 2
    assert loaded.schema == 2
    assert "demo" not in defaults_dict()
