"""Report installed inference providers and optional tiny inference smoke.

    python tools/provider_smoke.py --json --models-dir models
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

PROVIDER_REQUESTS = (
    "CPUExecutionProvider",
    "CUDAExecutionProvider",
    "OpenVINOExecutionProvider",
    "DmlExecutionProvider",
    "CoreMLExecutionProvider",
    "ROCMExecutionProvider",
    "XNNPACKExecutionProvider",
)


def _version(dist: str) -> str:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return ""


def _import_onnxruntime():
    try:
        from vigil.analysis.ort_runtime import import_onnxruntime

        return import_onnxruntime()
    except Exception:
        import importlib.util

        path = ROOT / "src" / "vigil" / "analysis" / "ort_runtime.py"
        spec = importlib.util.spec_from_file_location("vigil_ort_runtime", str(path))
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module.import_onnxruntime()


def collect(models_dir: Optional[Path] = None, onnx_model: Optional[Path] = None) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "versions": {
            "vigil": _version("vigil"),
            "onnxruntime": _version("onnxruntime"),
            "onnxruntime-gpu": _version("onnxruntime-gpu"),
            "onnxruntime-openvino": _version("onnxruntime-openvino"),
            "onnxruntime-directml": _version("onnxruntime-directml"),
            "openvino": _version("openvino"),
            "insightface": _version("insightface"),
            "dlib": _version("dlib"),
        },
        "providers": {
            "requested": list(PROVIDER_REQUESTS),
            "available": [],
            "status": {},
        },
        "onnx_smoke": None,
        "dlib": None,
        "notes": [],
    }
    try:
        ort = _import_onnxruntime()
        available = list(ort.get_available_providers())
        report["providers"]["available"] = available
        for name in PROVIDER_REQUESTS:
            report["providers"]["status"][name] = (
                "available" if name in available else "not_available"
            )
    except Exception as err:
        report["providers"]["error"] = str(err)
        for name in PROVIDER_REQUESTS:
            report["providers"]["status"][name] = "not_installed"

    models = Path(models_dir or ROOT / "models")
    try:
        from vigil.analysis.backend import probe_backend
        from vigil.config.models import FaceConfig

        status = probe_backend(FaceConfig(detector="dlib_cnn"), models)
        report["dlib"] = {
            "available": bool(status.available),
            "detector": status.detector,
            "cuda": bool(status.cuda),
            "cudnn": bool(status.cudnn),
            "reason": status.reason,
            "shape_model": getattr(status, "shape_model", ""),
        }
        if status.cuda:
            report["providers"]["status"]["CUDAExecutionProvider"] = (
                report["providers"]["status"].get("CUDAExecutionProvider", "not_available")
                if report["providers"]["status"].get("CUDAExecutionProvider") == "available"
                else "dlib_cuda_available"
            )
    except Exception as err:
        report["dlib"] = {"available": False, "reason": str(err)}

    if onnx_model is not None:
        report["onnx_smoke"] = _smoke_onnx(Path(onnx_model), report)
    else:
        report["notes"].append(
            "No --onnx-model supplied; provider list reports availability only."
        )
    return report


def _smoke_onnx(model: Path, report: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {"model": str(model), "attempts": []}
    if not model.is_file():
        result["error"] = "model file not found"
        return result
    try:
        import numpy as np

        ort = _import_onnxruntime()
    except Exception as err:
        result["error"] = str(err)
        return result
    available = list(ort.get_available_providers())
    for requested in PROVIDER_REQUESTS:
        attempt: Dict[str, Any] = {
            "requested": requested,
            "actual": "",
            "ok": False,
            "reason": "",
        }
        if requested not in available and requested != "CPUExecutionProvider":
            attempt["status"] = "not_available"
            attempt["actual_provider"] = None
            attempt["reason"] = "provider is not available in this ONNX Runtime build"
            result["attempts"].append(attempt)
            continue
        providers = [requested]
        if requested != "CPUExecutionProvider":
            providers.append("CPUExecutionProvider")
        try:
            session = ort.InferenceSession(str(model), providers=providers)
            actual = session.get_providers()
            inputs = session.get_inputs()
            feeds = {}
            for item in inputs:
                shape = []
                for dim in list(getattr(item, "shape", []) or []):
                    shape.append(1 if not isinstance(dim, int) or dim <= 0 else dim)
                if not shape:
                    shape = [1]
                dtype = getattr(item, "type", "tensor(float)")
                if "int64" in dtype:
                    feeds[item.name] = np.zeros(shape, dtype=np.int64)
                elif "int32" in dtype:
                    feeds[item.name] = np.zeros(shape, dtype=np.int32)
                else:
                    feeds[item.name] = np.zeros(shape, dtype=np.float32)
            session.run(None, feeds)
            attempt["status"] = (
                "ok" if requested in actual else "fallback"
            )
            attempt["actual_provider"] = actual[0] if actual else ""
            attempt["actual"] = actual[0] if actual else ""
            attempt["actual_providers"] = actual
            attempt["ok"] = bool(requested in actual)
            if requested not in actual:
                attempt["reason"] = "runtime selected %s instead" % (actual[0] if actual else "no provider")
        except Exception as err:
            attempt["status"] = "error"
            attempt["error"] = str(err)[:300]
            attempt["actual"] = ""
            attempt["ok"] = False
            attempt["reason"] = str(err)[:300]
        result["attempts"].append(attempt)
    return result


def _synthetic_model(path: Path) -> Path:
    try:
        import numpy as np  # noqa: F401
        import onnx
        from onnx import TensorProto, helper, numpy_helper
    except Exception as err:
        raise RuntimeError("the synthetic smoke needs the onnx package: %s" % err)
    weight = numpy_helper.from_array(
        __import__("numpy").ones((2, 2), dtype="float32"), name="W"
    )
    graph = helper.make_graph(
        [
            helper.make_node("MatMul", ["X", "W"], ["Y"]),
        ],
        "vigil_synthetic",
        [helper.make_tensor_value_info("X", TensorProto.FLOAT, [1, 2])],
        [helper.make_tensor_value_info("Y", TensorProto.FLOAT, [1, 2])],
        initializer=[weight],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.checker.check_model(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(path))
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", default=None)
    parser.add_argument("--onnx-model", default=None)
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="generate a tiny in-memory Add/MatMul ONNX graph; no model download",
    )
    parser.add_argument("--json", action="store_true", help="JSON output (default)")
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)
    synthetic_dir = None
    onnx_model = Path(args.onnx_model) if args.onnx_model else None
    try:
        if args.synthetic and onnx_model is None:
            import tempfile

            synthetic_dir = Path(tempfile.mkdtemp(prefix="vigil-synthetic-"))
            onnx_model = _synthetic_model(synthetic_dir / "synthetic.onnx")
        report = collect(
            Path(args.models_dir) if args.models_dir else None,
            onnx_model,
        )
        if args.synthetic:
            report["synthetic"] = True
    except Exception as err:
        report = {
            "error": str(err),
            "providers": {"requested": list(PROVIDER_REQUESTS), "available": []},
            "onnx_smoke": {"error": str(err), "attempts": []},
            "synthetic": bool(args.synthetic),
        }
    finally:
        if synthetic_dir is not None:
            import shutil

            shutil.rmtree(str(synthetic_dir), ignore_errors=True)
    text = json.dumps(report, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    cpu_ok = any(
        item.get("requested") == "CPUExecutionProvider" and item.get("status") == "ok"
        for item in (report.get("onnx_smoke") or {}).get("attempts", [])
    )
    return 0 if (not args.synthetic or cpu_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
