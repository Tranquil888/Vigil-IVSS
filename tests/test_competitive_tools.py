import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

from vigil.cli import main
from vigil.sizing import estimate, storage_gb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def test_storage_sizing_formula_and_cli():
    assert storage_gb(1, 2, 30) == 648.0
    assert storage_gb(4, 2, 30) == 2592.0
    result = estimate(4, 2, 30)
    assert result["storage_gb"] == 2592.0
    out = io.StringIO()
    with redirect_stdout(out):
        code = main(
            ["sizing", "--cameras", "4", "--bitrate-mbps", "2", "--days", "30", "--json"]
        )
    assert code == 0
    assert json.loads(out.getvalue())["storage_gb"] == 2592.0


def test_provider_smoke_script_json():
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "provider_smoke.py"), "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert "providers" in data
    assert "CPUExecutionProvider" in data["providers"]["requested"]
    assert "dlib" in data


def test_scale_benchmark_runs_and_soak_evaluates():
    import scale_benchmark
    import soak_test

    report = scale_benchmark.run_benchmark(
        cameras=1, seconds=1.2, fps=4.0, mode="record+analysis"
    )
    assert report["config"]["cameras"] == 1
    metrics = report["metrics"]
    assert metrics["recording_segments"] >= 1
    assert metrics["inference_frames"] >= 0
    assert "rss_end_mb" in metrics
    assert report["hardware"]["cpu_count"]
    evaluated = soak_test.evaluate(report, max_growth_pct=100.0)
    assert evaluated["soak"]["pass"] is True


def test_doctor_report_includes_extended_operational_status(tmp_path):
    from tests.support import FakeBackend
    from vigil.config.models import CameraConfig, VigilConfig
    from vigil.core.app_context import AppContext
    from vigil.diagnostics import build_report, format_report

    cfg = VigilConfig(
        api={"enabled": False, "listen": "0.0.0.0:8080"},
        record={"enabled": True, "min_free_gb": 0},
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x")],
    )
    context = AppContext(cfg, data_path=tmp_path / "data", backend=FakeBackend())
    try:
        report = build_report(context)
        assert "providers" in report
        assert "objects" in report["providers"]
        assert "video_decode" in report["providers"]
        assert "disk" in report and "free_gb" in report["disk"]
        assert report["ports"]["api_listen"] == "0.0.0.0:8080"
        assert report["ports"]["loopback_only"] is False
        assert "licenses" in report and report["licenses"]["models"]
        assert "config_warnings" in report
        warnings = " ".join(report["config_warnings"])
        assert "min_free_gb" in warnings
        text = format_report(report)
        assert "Web/API" in text
        assert "Disk" in text
        assert "Config warnings" in text
        json.dumps(report, default=str)
    finally:
        context.shutdown(timeout=2.0)


def test_docker_packaging_and_docs_assets():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12" in dockerfile
    assert "USER vigil" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/api/health" in dockerfile
    assert "pyside6" not in dockerfile.lower()
    assert "x264" not in dockerfile.lower()
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:8080:8080" in compose
    assert "/config" in compose and "/data" in compose and "/media" in compose
    assert (ROOT / "scripts" / "fetch_objects.py").is_file()
    assert (ROOT / "deploy" / "install_macos.sh").is_file()
    spec = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")
    script = (ROOT / "scripts" / "build_cuda.ps1").read_text(encoding="utf-8")
    assert "VIGIL_BUNDLE_CUDA" in spec
    assert "BundleCudaRuntime" in script
    assert (ROOT / "docs" / "benchmarks.md").is_file()
    assert (ROOT / "docs" / "hardware-sizing.md").is_file()
    assert (ROOT / "docs" / "comparisons" / "README.md").is_file()
