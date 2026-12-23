from pathlib import Path

from vigil.analysis.backend import BackendStatus
from vigil.config.models import FaceConfig, VigilConfig
from vigil.diagnostics import build_report, format_report


class FakeReader:
    def count_events(self):
        return 3

    def count_notifications(self):
        return 1

    def count_people(self):
        return 2

    def count_snapshots(self):
        return 4

    def count_unknown_clusters(self):
        return 1


class FakeBackend:
    can_embed = True


class FakeContext:
    def __init__(self, config, data_path):
        self.config = config
        self.data_path = data_path
        self.reader = FakeReader()
        self.backend = FakeBackend()
        self.status = BackendStatus(
            True,
            True,
            "insightface",
            "ready on GPU",
            provider="CUDAExecutionProvider",
            model="buffalo_s",
            recognition=True,
        )

    def stats(self):
        return {}


def test_report_includes_insightface_provider_and_model_files(tmp_path):
    config = VigilConfig()
    config.face = FaceConfig(
        detector="insightface",
        models_dir=str(tmp_path / "models"),
    )
    pack = tmp_path / "models" / "insightface" / "buffalo_s"
    pack.mkdir(parents=True)
    for name in ("det_500m.onnx", "w600k_mbf.onnx"):
        with (pack / name).open("wb") as handle:
            handle.truncate(1024)

    report = build_report(FakeContext(config, tmp_path))
    assert report["backend"]["provider"] == "CUDAExecutionProvider"
    assert report["backend"]["model"] == "buffalo_s"
    assert any("det_500m.onnx" in key for key in report["models"])
    text = format_report(report)
    assert "CUDAExecutionProvider" in text
    assert "buffalo_s" in text
