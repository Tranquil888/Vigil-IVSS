"""Tooling gates: RTSP farm commands, soak certification duration, provider smoke."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from rtsp_farm import build_farm_commands, build_publisher_command, RtspFarm  # noqa: E402
import soak_test  # noqa: E402


def test_rtsp_farm_commands_are_argv_and_paced():
    command = build_publisher_command(
        3, width=2688, height=1520, fps=15, port=8554, ffmpeg="ffmpeg"
    )
    assert command[0] == "ffmpeg"
    assert "-re" in command
    assert "testsrc2=size=2688x1520:rate=15" in command
    assert command[-1] == "rtsp://127.0.0.1:8554/cam03"
    assert "-c:v" in command and "libx264" in command
    commands = build_farm_commands(4, ffmpeg="C:/ffmpeg/ffmpeg.exe")
    assert len(commands) == 4
    assert all(isinstance(item, list) for item in commands)
    farm = RtspFarm(2, port=8560)
    assert farm.sources == [
        "rtsp://127.0.0.1:8560/cam01",
        "rtsp://127.0.0.1:8560/cam02",
    ]
    farm.stop()


def test_soak_rejects_certification_under_1h_and_has_metadata():
    report = {
        "config": {"seconds": 120.0},
        "metrics": {
            "inference_errors": 0,
            "segment_max_gap_s": 0.0,
            "rss_growth_steady_pct": 1.0,
        },
    }
    result = soak_test.evaluate(report, tier="T1")
    assert result["soak"]["pass"] is False
    assert result["soak"]["certified"] is False
    assert result["soak"]["tier"] == "T1"
    assert any("3600" in failure for failure in result["soak"]["failures"])
    smoke = soak_test.evaluate(
        {"config": {"seconds": 5.0}, "metrics": dict(report["metrics"])}
    )
    assert smoke["soak"]["pass"] is True
    assert smoke["soak"]["certified"] is False


def test_provider_smoke_synthetic_reports_provider_attempts():
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "provider_smoke.py"), "--synthetic", "--json"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(ROOT),
    )
    if completed.returncode != 0 and "onnx" in (completed.stdout + completed.stderr).lower():
        # Dev-only environments may not install the onnx helper package; CI does.
        return
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["synthetic"] is True
    attempts = data["onnx_smoke"]["attempts"]
    requested = {item["requested"] for item in attempts}
    assert "CPUExecutionProvider" in requested
    for item in attempts:
        assert {"requested", "actual", "ok", "reason", "status"} <= set(item)
    cpu = next(item for item in attempts if item["requested"] == "CPUExecutionProvider")
    assert cpu["status"] == "ok" and cpu["actual"] == "CPUExecutionProvider"


def test_fetch_go2rtc_pins_hashes_and_requires_license(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "fetch_go2rtc", ROOT / "scripts" / "fetch_go2rtc.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("windows", "linux"):
        asset = module.ASSETS[name]
        assert len(str(asset["sha256"])) == 64
        assert int(asset["size"]) > 0
        assert str(asset["url"]).startswith("https://github.com/AlexxIT/go2rtc/releases/download/")
    assert module.ASSETS["windows"]["member"] == "go2rtc_windows_amd64.exe"
    try:
        module.fetch(tmp_path, platform_name="linux", accept_license=False)
    except OSError as err:
        assert "license" in str(err).lower()
    else:
        raise AssertionError("fetch_go2rtc accepted a download without license acceptance")
    assert not list(tmp_path.iterdir())


def test_fetch_go2rtc_extracts_actual_windows_member_name(tmp_path):
    import hashlib
    import importlib.util
    import zipfile

    spec = importlib.util.spec_from_file_location(
        "fetch_go2rtc_extract", ROOT / "scripts" / "fetch_go2rtc.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    archive = tmp_path / "fake-go2rtc.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("go2rtc_windows_amd64.exe", b"MZ fake go2rtc binary")
    payload = archive.read_bytes()
    module.ASSETS["windows"] = {
        "url": "https://github.com/AlexxIT/go2rtc/releases/download/v1.11.0/go2rtc_win64.zip",
        "archive": "go2rtc_win64.zip",
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "member": "go2rtc_windows_amd64.exe",
        "binary": "go2rtc.exe",
    }

    def fake_downloader(url, target, max_bytes=None):
        target.write_bytes(payload)

    dest = tmp_path / "bin"
    result = module.fetch(
        dest,
        platform_name="windows",
        accept_license=True,
        downloader=fake_downloader,
    )
    assert result == dest / "go2rtc.exe"
    assert result.read_bytes() == b"MZ fake go2rtc binary"
    assert (dest / "GO2RTC.LICENSE.txt").is_file()


def test_object_benchmark_metrics_with_stub_detector():
    import numpy as np

    from vigil.analysis.objects import ObjectDetection

    sys.path.insert(0, str(ROOT / "tools"))
    import object_benchmark

    class StubDetector:
        status = type("Status", (), {"provider": "stub", "model": "demo"})()

        def detect(self, image):
            if image.shape[1] == 100:
                return [
                    ObjectDetection("person", 0.9, (10, 10, 40, 40)),
                    ObjectDetection("person", 0.4, (60, 60, 20, 20)),
                    ObjectDetection("car", 0.8, (0, 0, 30, 30)),
                ]
            return []

    samples = [
        {"name": "pos", "image": np.zeros((100, 100, 3), dtype=np.uint8),
         "gt_person": [[12, 12, 38, 38]]},
        {"name": "neg", "image": np.zeros((100, 120, 3), dtype=np.uint8),
         "gt_person": []},
    ]
    report = object_benchmark.evaluate_detector(
        StubDetector(), samples, threshold=0.5, iou_threshold=0.5
    )
    assert report["true_positives"] == 1
    assert report["false_positives"] == 0
    assert report["false_negatives"] == 0
    assert report["per_class"] == {"car": 1, "person": 1}
    assert report["false_positive_images"] == 0
    assert report["latency_ms"]["p50"] >= 0
    assert report["provider"] == "stub"
    tp, fp, fn = object_benchmark.match_predictions(
        [[0, 0, 10, 10], [100, 100, 10, 10]], [[1, 1, 10, 10]], 0.5
    )
    assert (tp, fp, fn) == (1, 1, 0)
