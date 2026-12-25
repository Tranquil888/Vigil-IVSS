from pathlib import Path

import cv2
import numpy as np
import pytest

from vigil.analysis import backend as backend_module
from vigil.analysis import insightface_backend as ifb
from vigil.analysis.backend import BackendStatus
from vigil.config.models import FaceConfig


class FakeOrt:
    def __init__(self, providers=("CPUExecutionProvider",)):
        self._providers = list(providers)

    def get_available_providers(self):
        return list(self._providers)


def make_file(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(int(size))
    return path


def make_pack(root, model="buffalo_s", det=True, rec=True, det_size=None, rec_size=None):
    spec = ifb.PACKS[model]
    directory = Path(root) / "insightface" / model
    directory.mkdir(parents=True, exist_ok=True)
    if det:
        make_file(
            directory / spec.detector,
            det_size if det_size is not None else spec.detector_min_bytes,
        )
    if rec:
        make_file(
            directory / spec.recognizer,
            rec_size if rec_size is not None else spec.recognizer_min_bytes,
        )
    return directory


def test_pack_specs_pin_the_lightweight_model_files():
    small = ifb.PACKS["buffalo_s"]
    large = ifb.PACKS["buffalo_l"]
    assert small.detector == "det_500m.onnx"
    assert small.recognizer == "w600k_mbf.onnx"
    assert large.detector == "det_10g.onnx"
    assert large.recognizer == "w600k_r50.onnx"
    assert ifb.insightface_model_id("buffalo_s") == "insightface_buffalo_s"
    assert ifb.insightface_model_id("buffalo_l") == "insightface_buffalo_l"


def test_resolve_model_dir_prefers_app_models_dir(tmp_path):
    local = make_pack(tmp_path / "models")
    home = tmp_path / "home"
    make_pack(home / ".insightface")
    assert ifb.resolve_model_dir(tmp_path / "models", "buffalo_s", home=home) == local


def test_resolve_model_dir_accepts_pack_at_models_root(tmp_path):
    spec = ifb.PACKS["buffalo_s"]
    pack = tmp_path / "models" / "buffalo_s"
    make_file(pack / spec.detector, spec.detector_min_bytes)
    make_file(pack / spec.recognizer, spec.recognizer_min_bytes)
    assert ifb.resolve_model_dir(tmp_path / "models", "buffalo_s", home=tmp_path / "home") == pack


def test_resolve_model_dir_falls_back_to_insightface_cache(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cache = home / ".insightface" / "models" / "buffalo_s"
    spec = ifb.PACKS["buffalo_s"]
    make_file(cache / spec.detector, spec.detector_min_bytes)
    make_file(cache / spec.recognizer, spec.recognizer_min_bytes)
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(home / ".insightface"))
    assert ifb.resolve_model_dir(tmp_path / "empty", "buffalo_s") == cache


def test_probe_reports_missing_pack_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ifb, "_runtime_modules", lambda: (object(), FakeOrt(("CPUExecutionProvider",)))
    )
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(tmp_path / "empty-home"))
    status = ifb.probe_insightface(
        FaceConfig(detector="insightface"), tmp_path / "models"
    )
    assert status.available is False
    assert status.detector == "none"
    assert "buffalo_s" in status.reason
    assert "not found" in status.reason.lower()


def test_probe_reports_missing_package(tmp_path, monkeypatch):
    def fail():
        raise ImportError("No module named 'insightface'")

    monkeypatch.setattr(ifb, "_runtime_modules", fail)
    status = ifb.probe_insightface(
        FaceConfig(detector="insightface"), tmp_path / "models"
    )
    assert status.available is False
    assert status.detector == "none"
    assert status.recognition is False
    assert "insightface" in status.reason.lower()
    assert "installed" in status.reason.lower()


def test_probe_degrades_when_recognition_model_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ifb, "_runtime_modules", lambda: (object(), FakeOrt(("CPUExecutionProvider",)))
    )
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(tmp_path / "empty-home"))
    make_pack(tmp_path / "models", rec=False)
    status = ifb.probe_insightface(
        FaceConfig(detector="insightface"), tmp_path / "models"
    )
    assert status.available is True
    assert status.detector == "insightface"
    assert status.cuda is False
    assert "recognition is disabled" in status.reason.lower()
    assert "w600k_mbf.onnx" in status.reason


def test_probe_rejects_too_small_model_files(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ifb, "_runtime_modules", lambda: (object(), FakeOrt(("CPUExecutionProvider",)))
    )
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(tmp_path / "empty-home"))
    make_pack(tmp_path / "models", det_size=100)
    status = ifb.probe_insightface(
        FaceConfig(detector="insightface"), tmp_path / "models"
    )
    assert status.available is False
    assert status.detector == "none"
    assert "too small" in status.reason.lower()


def test_select_providers_prefers_cuda_for_auto():
    choice = ifb.select_providers(
        "auto", ("CUDAExecutionProvider", "CPUExecutionProvider")
    )
    assert choice.providers == [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    assert choice.ctx_id == 0
    assert choice.used_cuda is True
    assert choice.note == ""


def test_select_providers_falls_back_to_cpu_for_auto_without_cuda():
    choice = ifb.select_providers("auto", ("CPUExecutionProvider",))
    assert choice.providers == ["CPUExecutionProvider"]
    assert choice.ctx_id == -1
    assert choice.used_cuda is False
    assert "CUDA" in choice.note


def test_select_providers_honors_explicit_cpu_and_cuda_device():
    cpu = ifb.select_providers(
        "cpu", ("CUDAExecutionProvider", "CPUExecutionProvider")
    )
    assert cpu.providers == ["CPUExecutionProvider"]
    assert cpu.ctx_id == -1
    assert cpu.used_cuda is False

    cuda = ifb.select_providers(
        "cuda:1", ("CUDAExecutionProvider", "CPUExecutionProvider")
    )
    assert cuda.providers[0] == "CUDAExecutionProvider"
    assert cuda.ctx_id == 1
    assert cuda.used_cuda is True


def test_select_providers_falls_back_when_cuda_is_requested_but_missing():
    choice = ifb.select_providers("cuda", ("CPUExecutionProvider",))
    assert choice.providers == ["CPUExecutionProvider"]
    assert choice.ctx_id == -1
    assert choice.used_cuda is False
    assert "CUDA" in choice.note


def test_select_providers_supports_openvino_directml_and_coreml():
    openvino = ifb.select_providers(
        "openvino", ("OpenVINOExecutionProvider", "CPUExecutionProvider")
    )
    assert openvino.providers == [
        "OpenVINOExecutionProvider",
        "CPUExecutionProvider",
    ]
    assert openvino.used_cuda is False and openvino.note == ""
    directml = ifb.select_providers(
        "directml", ("DmlExecutionProvider", "CPUExecutionProvider")
    )
    assert directml.providers[0] == "DmlExecutionProvider"
    missing = ifb.select_providers("coreml", ("CPUExecutionProvider",))
    assert missing.providers == ["CPUExecutionProvider"]
    assert "CoreMLExecutionProvider" in missing.note
    auto = ifb.select_providers(
        "auto", ("OpenVINOExecutionProvider", "CPUExecutionProvider")
    )
    assert auto.providers[0] == "OpenVINOExecutionProvider"
    assert "CUDA" in auto.note
    from vigil.config.models import InferenceConfig

    assert InferenceConfig(device="openvino").device == "openvino"
    assert InferenceConfig(device="directml").device == "directml"


def test_provider_options_use_heuristic_cudnn_search():
    choice = ifb.select_providers(
        "cuda:1", ("CUDAExecutionProvider", "CPUExecutionProvider")
    )
    options = ifb._provider_options(choice)
    assert options[0]["device_id"] == "1"
    assert options[0]["cudnn_conv_algo_search"] == "HEURISTIC"
    assert ifb._provider_options(
        ifb.select_providers("cpu", ("CPUExecutionProvider",))
    ) is None


def test_choose_det_size_is_adaptive_for_small_crops():
    assert ifb.choose_det_size(1920, 1080, 640) == 640
    assert ifb.choose_det_size(96, 96, 640) == 192
    assert ifb.choose_det_size(158, 158, 640) == 320
    assert ifb.choose_det_size(96, 96, 160) == 160
    assert ifb.choose_det_size(640, 480, 650) == 640
    for side in (ifb.choose_det_size(97, 97, 640), ifb.choose_det_size(700, 700, 900)):
        assert side % 32 == 0


def test_alignment_matrix_maps_landmarks_to_arcface_template():
    template = ifb.arcface_template(112)
    angle = np.deg2rad(17.0)
    scale = 0.55
    rotation = np.array(
        [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    )
    points = ((template @ rotation.T) * scale + np.array([90.0, 40.0])).astype(
        np.float32
    )
    matrix = ifb.alignment_matrix(points, 112)
    mapped = cv2.transform(points.reshape(1, -1, 2), matrix).reshape(-1, 2)
    assert np.allclose(mapped, ifb.arcface_template(112), atol=1e-3)

    image = np.full((120, 120, 3), 80, dtype=np.uint8)
    crop = ifb.align_face(image, points, 112)
    assert crop.shape == (112, 112, 3)
    assert crop.dtype == np.uint8


class FakeSession:
    def __init__(self, providers):
        self._providers = list(providers)

    def get_providers(self):
        return list(self._providers)


class FakeDetector:
    def __init__(self, boxes=None, kpss=None):
        self.session = FakeSession(["CPUExecutionProvider"])
        self.boxes = boxes
        self.kpss = kpss
        self.calls = []
        self.input_size = (640, 640)

    def detect(self, image, input_size=None, max_num=0, metric="default"):
        self.calls.append(tuple(input_size) if input_size else None)
        if self.boxes is not None:
            return self.boxes, self.kpss
        height, width = image.shape[:2]
        if x1_y1 := (10, 15):
            boxes = np.array([[10, 15, 60, 70, 0.9]], dtype=np.float32)
        kpss = np.array(
            [[[22, 35], [48, 35], [35, 48], [24, 60], [46, 60]]],
            dtype=np.float32,
        )
        return boxes, kpss


class FakeRecognizer:
    def __init__(self):
        self.session = FakeSession(["CPUExecutionProvider"])
        self.input_size = (112, 112)
        self.calls = []

    def get_feat(self, crops):
        self.calls.append(len(crops))
        values = np.arange(len(crops) * 512, dtype=np.float32).reshape(len(crops), 512) + 1.0
        return values


def fake_loaded(detector=None, recognizer=None, providers=None):
    detector = detector or FakeDetector()
    recognizer = recognizer or FakeRecognizer()
    return ifb.LoadedModels(
        detector=detector,
        recognizer=recognizer,
        provider="CPUExecutionProvider",
        cuda=False,
        notes=[],
    )


def make_backend(tmp_path, monkeypatch, loader=None, **kwargs):
    pack_dir = tmp_path / "insightface" / "buffalo_s"
    pack_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ifb, "resolve_model_dir", lambda *a, **k: pack_dir)
    monkeypatch.setattr(
        ifb,
        "probe_insightface",
        lambda face, models_dir, device="auto": BackendStatus(
            True,
            False,
            "insightface",
            "ready on CPU",
            provider="CPUExecutionProvider",
            model="buffalo_s",
        ),
    )
    monkeypatch.setattr(
        ifb,
        "_runtime_modules",
        lambda: (object(), FakeOrt(("CPUExecutionProvider",))),
    )
    monkeypatch.setattr(ifb, "_load_models", loader or (lambda *a, **k: fake_loaded()))
    monkeypatch.setattr(ifb, "_warmup", lambda *a, **k: None)
    return ifb.InsightFaceBackend(pack_dir.parent.parent, warmup=False, **kwargs)


def test_backend_detects_once_and_reuses_cache_for_embedding(tmp_path, monkeypatch):
    detector = FakeDetector()
    recognizer = FakeRecognizer()
    loaded = fake_loaded(detector, recognizer)
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: loaded, det_size=640
    )
    image = np.zeros((480, 640, 3), dtype=np.uint8)

    rects = backend.detect(image)
    assert rects == [(10, 15, 50, 55)]
    assert detector.calls == [(640, 640)]
    assert backend.can_embed is True
    assert backend.model_id == "insightface_buffalo_s"

    vector = backend.embed(image, rects[0])
    assert vector is not None
    assert vector.shape == (512,)
    assert np.isclose(np.linalg.norm(vector), 1.0, atol=1e-5)
    assert detector.calls == [(640, 640)]
    assert recognizer.calls == [1]
    backend.close()
    assert backend.can_embed is False


def test_backend_uses_adaptive_detection_size_for_tiny_crops(tmp_path, monkeypatch):
    detector = FakeDetector()
    backend = make_backend(
        tmp_path,
        monkeypatch,
        loader=lambda *a, **k: fake_loaded(detector),
        det_size=640,
    )
    backend.detect(np.zeros((96, 96, 3), dtype=np.uint8))
    assert detector.calls[-1] == (192, 192)


def test_backend_embed_without_cache_runs_detection_or_returns_none(tmp_path, monkeypatch):
    detector = FakeDetector()
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: fake_loaded(detector)
    )
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    vector = backend.embed(image, (10, 15, 50, 55))
    assert vector is not None
    assert len(detector.calls) == 1

    empty_detector = FakeDetector(
        boxes=np.zeros((0, 5), dtype=np.float32), kpss=np.zeros((0, 5, 2))
    )
    backend2 = make_backend(
        tmp_path,
        monkeypatch,
        loader=lambda *a, **k: fake_loaded(empty_detector),
    )
    assert backend2.detect(image) == []
    assert backend2.embed(image, (10, 15, 50, 55)) is None


def test_cached_empty_detection_is_not_recomputed_on_full_image(tmp_path, monkeypatch):
    detector = FakeDetector(
        boxes=np.zeros((0, 5), dtype=np.float32), kpss=np.zeros((0, 5, 2))
    )
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: fake_loaded(detector)
    )
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    assert backend.detect(image) == []
    assert len(detector.calls) == 1
    assert backend.embed(image, (10, 15, 50, 55)) is None
    # One initial detect plus one tight-region recovery, not another full pass.
    assert len(detector.calls) == 2
    assert detector.calls[0][0] == detector.calls[0][1]


def test_cached_non_overlapping_detection_falls_back_to_region(tmp_path, monkeypatch):
    detector = FakeDetector()
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: fake_loaded(detector)
    )
    image = np.zeros((160, 160, 3), dtype=np.uint8)
    assert backend.detect(image) == [(10, 15, 50, 55)]
    vector = backend.embed(image, (120, 120, 24, 24))
    assert vector is not None
    assert len(detector.calls) == 2


class MissingKpsOnFullFrameDetector(FakeDetector):
    def detect(self, image, input_size=None, max_num=0, metric="default"):
        self.calls.append(tuple(input_size) if input_size else None)
        height, width = image.shape[:2]
        if width >= 100:
            boxes = np.array([[10, 15, 60, 70, 0.9]], dtype=np.float32)
            return boxes, None
        boxes = np.array([[5, 8, 35, 40, 0.92]], dtype=np.float32)
        kpss = np.array(
            [[[12, 22], [30, 22], [21, 30], [14, 36], [28, 36]]],
            dtype=np.float32,
        )
        return boxes, kpss


def test_cached_detection_without_keypoints_recovers_region_landmarks(
    tmp_path, monkeypatch
):
    detector = MissingKpsOnFullFrameDetector()
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: fake_loaded(detector)
    )
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    rects = backend.detect(image)
    assert rects == [(10, 15, 50, 55)]
    vector = backend.embed(image, rects[0])
    assert vector is not None
    assert len(detector.calls) == 2


def test_backend_reports_actual_cuda_provider_after_load(tmp_path, monkeypatch):
    loaded = fake_loaded()
    loaded.detector.session = FakeSession(
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
    )
    loaded.recognizer.session = FakeSession(
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
    )
    loaded.provider = "CUDAExecutionProvider"
    loaded.cuda = True
    status = BackendStatus(
        True,
        True,
        "insightface",
        "ready on GPU",
        provider="CUDAExecutionProvider",
        model="buffalo_s",
    )
    pack_dir = tmp_path / "insightface" / "buffalo_s"
    pack_dir.mkdir(parents=True)
    monkeypatch.setattr(ifb, "resolve_model_dir", lambda *a, **k: pack_dir)
    monkeypatch.setattr(ifb, "probe_insightface", lambda face, models_dir, device="auto": status)
    monkeypatch.setattr(
        ifb, "_runtime_modules", lambda: (object(), FakeOrt(("CUDAExecutionProvider",)))
    )
    monkeypatch.setattr(ifb, "_load_models", lambda *a, **k: loaded)
    monkeypatch.setattr(ifb, "_warmup", lambda *a, **k: None)
    backend = ifb.InsightFaceBackend(tmp_path, warmup=False)
    assert backend.status.provider == "CUDAExecutionProvider"
    assert backend.status.cuda is True


def test_factory_returns_insightface_backend_and_model_id(tmp_path, monkeypatch):
    assert backend_module.backend_model_id(FaceConfig()) == "dlib_resnet_v1"
    config = FaceConfig(detector="insightface", insightface_model="buffalo_l")
    assert backend_module.backend_model_id(config) == "insightface_buffalo_l"

    created = {}

    class FakeBackend:
        def __init__(self, *args, **kwargs):
            created["args"] = args
            created["kwargs"] = kwargs
            self.models_dir = args[0]
            self.status = BackendStatus(True, False, "insightface", "fake")
            self.model_id = "insightface_buffalo_l"
            self.can_embed = True

    monkeypatch.setattr(ifb, "InsightFaceBackend", FakeBackend)
    backend = backend_module.create_backend(
        config, tmp_path, device="cpu"
    )
    assert isinstance(backend, FakeBackend)
    assert created["args"][0] == tmp_path
    assert created["kwargs"]["model"] == "buffalo_l"


def test_probe_backend_dispatches_to_insightface(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ifb,
        "_runtime_modules",
        lambda: (object(), FakeOrt(("CPUExecutionProvider",))),
    )
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(tmp_path / "empty-home"))
    status = backend_module.probe_backend(
        FaceConfig(detector="insightface"), tmp_path / "models"
    )
    assert status.available is False
    assert status.detector == "none"


class RegionOnlyDetector(FakeDetector):
    """Finds no face on the full frame but succeeds on a tight crop."""

    def detect(self, image, input_size=None, max_num=0, metric="default"):
        self.calls.append(tuple(input_size) if input_size else None)
        height, width = image.shape[:2]
        if width >= 100:
            return np.zeros((0, 5), dtype=np.float32), np.zeros((0, 5, 2))
        boxes = np.array([[5, 8, 35, 40, 0.92]], dtype=np.float32)
        kpss = np.array(
            [[[12, 22], [30, 22], [21, 30], [14, 36], [28, 36]]],
            dtype=np.float32,
        )
        return boxes, kpss


def test_embedding_recovers_landmarks_from_a_tight_region(tmp_path, monkeypatch):
    detector = RegionOnlyDetector()
    backend = make_backend(
        tmp_path, monkeypatch, loader=lambda *a, **k: fake_loaded(detector)
    )
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    vector = backend.embed(image, (40, 40, 24, 24))
    assert vector is not None
    assert vector.shape == (512,)
    assert len(detector.calls) >= 2


class _FakeOrtModel:
    def __init__(self, filename, providers, ctx_id):
        self.filename = filename
        self.session = FakeSession(providers)
        self.input_size = (112, 112)
        self.ctx_id = ctx_id
        self.prepared = []

    def prepare(self, ctx_id, **kwargs):
        self.ctx_id = ctx_id
        self.prepared.append((ctx_id, kwargs))

    def detect(self, image, input_size=None, max_num=0, metric="default"):
        return np.zeros((0, 5), dtype=np.float32), np.zeros((0, 5, 2))

    def get_feat(self, crops):
        return np.ones((len(crops), 512), dtype=np.float32)


class _FakeModelZoo:
    def __init__(self, fail_cuda=(), fail_cpu=()):
        self.fail_cuda = tuple(fail_cuda)
        self.fail_cpu = tuple(fail_cpu)
        self.calls = []

    def get_model(self, path, providers=None, provider_options=None):
        filename = Path(path).name
        providers = list(providers or [])
        self.calls.append((filename, providers, provider_options))
        if "CUDAExecutionProvider" in providers and any(
            token in filename for token in self.fail_cuda
        ):
            raise RuntimeError("CUDA session initialization failed")
        if providers == ["CPUExecutionProvider"] and any(
            token in filename for token in self.fail_cpu
        ):
            raise RuntimeError("CPU session initialization failed")
        ctx_id = 0 if "CUDAExecutionProvider" in providers else -1
        return _FakeOrtModel(filename, providers, ctx_id)


def _install_fake_model_zoo(monkeypatch, zoo):
    import sys
    import types

    package = types.ModuleType("insightface")
    package.model_zoo = zoo
    monkeypatch.setitem(sys.modules, "insightface", package)


def test_load_models_retries_cpu_when_cuda_session_fails(tmp_path, monkeypatch):
    zoo = _FakeModelZoo(fail_cuda=("det_500m", "w600k_mbf"))
    _install_fake_model_zoo(monkeypatch, zoo)
    loaded = ifb._load_models(
        tmp_path,
        ifb.PACKS["buffalo_s"],
        providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        provider_options=[{"device_id": "0"}, {}],
        ctx_id=0,
        det_size=640,
        det_thresh=0.5,
    )
    assert loaded.cuda is False
    assert loaded.provider == "CPUExecutionProvider"
    assert loaded.detector.session.get_providers() == ["CPUExecutionProvider"]
    assert loaded.recognizer.session.get_providers() == ["CPUExecutionProvider"]
    assert loaded.detector.ctx_id == -1
    assert any("CUDA" in note and "CPU" in note for note in loaded.notes)
    assert len(zoo.calls) == 3


def test_load_models_reports_mixed_when_only_recognizer_falls_back(
    tmp_path, monkeypatch
):
    zoo = _FakeModelZoo(fail_cuda=("w600k_mbf",))
    _install_fake_model_zoo(monkeypatch, zoo)
    loaded = ifb._load_models(
        tmp_path,
        ifb.PACKS["buffalo_s"],
        providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        provider_options=[{"device_id": "0"}, {}],
        ctx_id=0,
        det_size=640,
        det_thresh=0.5,
    )
    assert loaded.cuda is False
    assert loaded.provider == "mixed"
    assert loaded.detector.session.get_providers()[0] == "CUDAExecutionProvider"
    assert loaded.recognizer.session.get_providers() == ["CPUExecutionProvider"]
    assert len(zoo.calls) == 3


def test_load_models_keeps_detection_when_recognizer_cpu_retry_also_fails(
    tmp_path, monkeypatch
):
    zoo = _FakeModelZoo(fail_cuda=("w600k_mbf",), fail_cpu=("w600k_mbf",))
    _install_fake_model_zoo(monkeypatch, zoo)
    loaded = ifb._load_models(
        tmp_path,
        ifb.PACKS["buffalo_s"],
        providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        provider_options=[{"device_id": "0"}, {}],
        ctx_id=0,
        det_size=640,
        det_thresh=0.5,
    )
    assert loaded.recognizer is None
    assert loaded.detector is not None
    assert loaded.cuda is True
    assert any("recognition model failed to load" in note for note in loaded.notes)


def test_probe_reports_cuda_and_cudnn_when_provider_is_available(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ifb,
        "_runtime_modules",
        lambda: (
            object(),
            FakeOrt(("CUDAExecutionProvider", "CPUExecutionProvider")),
        ),
    )
    monkeypatch.setenv("VIGIL_INSIGHTFACE_HOME", str(tmp_path / "empty-home"))
    make_pack(tmp_path / "models")
    status = ifb.probe_insightface(
        FaceConfig(detector="insightface"), tmp_path / "models", device="auto"
    )
    assert status.available is True
    assert status.cuda is True
    assert status.cudnn is True
    assert status.provider == "CUDAExecutionProvider"
    assert status.recognition is True


def test_backend_reports_mixed_provider_without_claiming_cpu_only(tmp_path, monkeypatch):
    loaded = fake_loaded()
    loaded.detector.session = FakeSession(
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
    )
    loaded.recognizer.session = FakeSession(["CPUExecutionProvider"])
    loaded.provider = "mixed"
    loaded.cuda = False
    loaded.notes = ["CUDA recognition load failed; retried on CPU: boom"]
    status = BackendStatus(
        True,
        True,
        "insightface",
        "ready on GPU",
        cudnn=True,
        provider="CUDAExecutionProvider",
        model="buffalo_s",
    )
    pack_dir = tmp_path / "insightface" / "buffalo_s"
    pack_dir.mkdir(parents=True)
    monkeypatch.setattr(ifb, "resolve_model_dir", lambda *a, **k: pack_dir)
    monkeypatch.setattr(
        ifb, "probe_insightface", lambda face, models_dir, device="auto": status
    )
    monkeypatch.setattr(
        ifb,
        "_runtime_modules",
        lambda: (object(), FakeOrt(("CUDAExecutionProvider", "CPUExecutionProvider"))),
    )
    monkeypatch.setattr(ifb, "_load_models", lambda *a, **k: loaded)
    monkeypatch.setattr(ifb, "_warmup", lambda *a, **k: None)
    backend = ifb.InsightFaceBackend(tmp_path, warmup=False)
    assert backend.status.provider == "mixed"
    assert backend.status.cuda is False
    assert backend.status.cudnn is False
    assert "mixed" in backend.status.reason
    assert "running on CPU" not in backend.status.reason
