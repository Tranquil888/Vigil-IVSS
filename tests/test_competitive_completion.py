import base64
import io
import json
import sqlite3
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np
import pytest

from tests.onvif import fixtures as onvif_fixtures
from tests.support import FakeBackend
from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.backup import (
    BackupScheduler,
    _backup_database,
    apply_pending_restore,
    create_backup,
    list_backups,
    stage_restore,
    validate_backup,
)
from vigil.cli import main
from vigil.config.loader import load_config
from vigil.config.models import CameraConfig, RestreamConfig, VigilConfig
from vigil.core.app_context import AppContext
from vigil.paths import db_path
from vigil.storage.db import Database
from vigil.storage.schema import (
    SCHEMA_VERSION,
    create_schema,
    make_engine,
    recording_segment,
)
from vigil.video.decode import (
    acceleration_open_params,
    acceleration_value,
    apply_hardware_acceleration,
    ffmpeg_hwaccels,
)
from vigil.video.restream import Go2RtcManager, render_go2rtc_config
from vigil.video.source import OpenCVSource


def make_video(path, frames=16, fps=8, size=(160, 120)):
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), size
    )
    assert writer.isOpened()
    for index in range(frames):
        writer.write(np.full((size[1], size[0], 3), (index * 17) % 255, dtype=np.uint8))
    writer.release()
    return path


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def test_decode_selection_reports_honest_status(tmp_path):
    assert acceleration_value("none") == cv2.VIDEO_ACCELERATION_NONE
    assert acceleration_value("auto") == cv2.VIDEO_ACCELERATION_ANY
    assert acceleration_value("vaapi") == cv2.VIDEO_ACCELERATION_VAAPI
    assert acceleration_value("bogus") is None
    assert acceleration_open_params("none") == [
        int(cv2.CAP_PROP_HW_ACCELERATION),
        int(cv2.VIDEO_ACCELERATION_NONE),
    ]
    assert acceleration_open_params("bogus") == []
    video = make_video(tmp_path / "decode.mp4", frames=3, fps=4)
    source = OpenCVSource(str(video), hw_accel="none")
    assert source.open() is True
    try:
        assert source.read() is not None
        status = source.hardware_acceleration()
        assert status["requested"] == "none"
        assert status["actual"] == "software"
    finally:
        source.close()

    capture = cv2.VideoCapture(str(video))
    try:
        status = apply_hardware_acceleration(capture, "auto")
        assert status["requested"] == "auto"
        assert "actual" in status
    finally:
        capture.release()
    assert isinstance(ffmpeg_hwaccels(), list)


def test_go2rtc_config_loopback_and_manager_lifecycle(tmp_path):
    cfg = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://10.0.0.5/sub")],
        restream={"enabled": True, "api_port": 1984, "rtsp_port": 8554, "webrtc_port": 8555},
    )
    text = render_go2rtc_config(cfg)
    assert 'listen: "127.0.0.1:1984"' in text
    assert 'listen: "127.0.0.1:8554"' in text
    assert 'listen: "127.0.0.1:8555"' in text
    assert 'rtsp://10.0.0.5/sub' in text
    assert "0.0.0.0" not in text

    public_cfg = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://10.0.0.5/sub")],
        restream={
            "enabled": True,
            "api_port": 1984,
            "rtsp_port": 8554,
            "webrtc_port": 8555,
            "public_host": "192.168.1.20",
        },
    )
    public_text = render_go2rtc_config(public_cfg)
    assert 'listen: "0.0.0.0:8555"' in public_text
    assert "candidates:" in public_text
    assert '- "192.168.1.20:8555"' in public_text
    assert 'listen: "127.0.0.1:1984"' in public_text

    windows_cfg = VigilConfig(
        cameras=[
            CameraConfig(id="front", name="Front", source=r"C:\videos\cam #1.mp4")
        ]
    )
    windows_text = render_go2rtc_config(windows_cfg)
    assert r'"C:\\videos\\cam #1.mp4"' in windows_text

    class FakeProcess:
        def __init__(self):
            self.pid = 4242
            self.terminated = False
            self.killed = False
            self.running = True

        def poll(self):
            return None if self.running else 0

        def terminate(self):
            self.terminated = True
            self.running = False

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True
            self.running = False

    process = FakeProcess()
    calls = []

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return process

    manager = Go2RtcManager(
        cfg,
        tmp_path,
        popen_factory=popen,
        binary_finder=lambda _cfg: "/usr/bin/go2rtc",
    )
    status = manager.start()
    assert status["running"] is True
    assert status["mode"] == "go2rtc"
    assert status["loopback_only"] is True
    assert calls and calls[0][0][0] == "/usr/bin/go2rtc"
    assert manager._config_path.is_file()
    assert "config_path" not in manager.status()
    assert Path(manager.status(include_paths=True)["config_path"]).is_file()
    camera_endpoint = manager.camera_endpoint("front")
    assert camera_endpoint
    assert camera_endpoint["mode"] == "go2rtc"
    assert camera_endpoint["fallback"] == "mjpeg"
    assert "stream.html?src=front" in camera_endpoint["stream_page_local"]
    # Calling start again while running must not deadlock on the lock.
    result = {}

    def second_start():
        result["status"] = manager.start()

    worker = threading.Thread(target=second_start, daemon=True)
    worker.start()
    worker.join(2.0)
    assert not worker.is_alive()
    assert result["status"]["running"] is True
    manager.stop()
    assert process.terminated is True
    assert not manager._config_path.exists()
    assert manager.status()["mode"] == "mjpeg"

    missing = Go2RtcManager(
        cfg, tmp_path / "missing", binary_finder=lambda _cfg: None
    )
    status = missing.start()
    assert status["running"] is False
    assert status["mode"] == "mjpeg"
    assert "not found" in status["reason"]

    failed_dir = tmp_path / "failed"
    failed = Go2RtcManager(
        cfg,
        failed_dir,
        popen_factory=lambda *a, **k: (_ for _ in ()).throw(OSError("no exec")),
        binary_finder=lambda _cfg: "/usr/bin/go2rtc",
    )
    failed_status = failed.start()
    assert failed_status["running"] is False
    assert "failed to start" in failed_status["reason"]
    assert not failed._config_path.exists()
    failed._config_path.parent.mkdir(parents=True, exist_ok=True)
    failed._config_path.write_text("stale", encoding="utf-8")
    failed.stop()
    assert not failed._config_path.exists()


def test_backup_restore_staging_applies_on_next_database_open(tmp_path):
    cfg = VigilConfig()
    data = tmp_path / "data"
    database = Database(db_path(cfg, data)).create()
    from vigil.storage.people import PeopleStore

    store = PeopleStore(database.engine)
    first_id = store.add("First")
    database.close()
    backup = create_backup(cfg, data)
    assert list_backups(cfg, data)
    assert validate_backup(Path(data) / "backups" / backup["name"])["ok"] is True

    database = Database(db_path(cfg, data)).create()
    try:
        PeopleStore(database.engine).add("Second")
    finally:
        database.close()

    staged = stage_restore(cfg, data, backup["name"])
    assert staged["restart_required"] is True
    assert "pending_path" not in staged
    assert (data / "vigil.db.restore-pending").is_file()

    # Opening a database from a CLI command must not swap the live DB.
    ordinary = Database(db_path(cfg, data)).create()
    try:
        assert ordinary.restore_result is None
        assert (data / "vigil.db.restore-pending").is_file()
        from vigil.storage.reader import Reader

        reader = Reader(ordinary.path)
        try:
            assert [row["name"] for row in reader.people()] == ["First", "Second"]
        finally:
            reader.close()
    finally:
        ordinary.close()

    applied = apply_pending_restore(db_path(cfg, data))
    assert applied and applied["applied"] is True
    reopened = Database(db_path(cfg, data)).create()
    try:
        from vigil.storage.reader import Reader

        reader = Reader(reopened.path)
        try:
            names = [row["name"] for row in reader.people()]
        finally:
            reader.close()
        assert names == ["First"]
    finally:
        reopened.close()
    assert list((data).glob("vigil.db.pre-restore-*.bak"))

    with pytest.raises(ValueError):
        stage_restore(cfg, data, "../evil.db")

    missing_cfg = VigilConfig()
    with pytest.raises(FileNotFoundError):
        create_backup(missing_cfg, tmp_path / "no-database")


def test_backup_scheduler_runs_prunes_and_stops(tmp_path):
    cfg = VigilConfig(backup={"enabled": True, "interval_hours": 1.0, "keep": 2})
    data = tmp_path / "data"
    database = Database(db_path(cfg, data)).create()
    try:
        from vigil.storage.people import PeopleStore

        PeopleStore(database.engine).add("Scheduled")
    finally:
        database.close()
    scheduler = BackupScheduler(cfg, data)
    for _ in range(3):
        result = scheduler.run_once()
        assert result["ok"] is True
    assert len(list_backups(cfg, data)) == 2
    status = scheduler.status()
    assert status["runs"] == 3
    assert status["removed"] >= 1
    assert status["last_error"] == ""
    assert status["last_backup"].startswith("vigil-")
    assert status["running"] is False
    scheduler.start()
    try:
        assert scheduler.is_alive()
        assert scheduler.status()["running"] is True
    finally:
        scheduler.stop(timeout=2.0)
    assert scheduler.status()["running"] is False


def test_pre_restore_backup_includes_uncheckpointed_wal(tmp_path):
    path = tmp_path / "live.db"
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT)")
        connection.execute("INSERT INTO person (name) VALUES ('Wal Person')")
        connection.commit()
        target = tmp_path / "safety.bak"
        _backup_database(path, target)
        check = sqlite3.connect(str(target))
        try:
            names = [row[0] for row in check.execute("SELECT name FROM person")]
        finally:
            check.close()
        assert names == ["Wal Person"]
    finally:
        connection.close()


def test_schema_migration_creates_private_backup_for_old_database(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE schema_meta (key VARCHAR(64) PRIMARY KEY, value VARCHAR(255) NOT NULL)"
        )
        connection.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', '4')"
        )
        connection.execute(
            "CREATE TABLE person (id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(128) NOT NULL, "
            "notes TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_at FLOAT NOT NULL, updated_at FLOAT NOT NULL)"
        )
        connection.commit()
    finally:
        connection.close()
    engine = make_engine(path)
    create_schema(engine)
    backups = list(tmp_path.glob("old.db.pre-migrate-v4-*.bak"))
    assert len(backups) == 1
    check = sqlite3.connect(str(backups[0]))
    try:
        assert check.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "4"
    finally:
        check.close()
    with engine.connect() as conn:
        version = conn.exec_driver_sql(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).scalar()
    assert version == SCHEMA_VERSION
    engine.dispose()


def test_web_completion_endpoints_pwa_timeline_calibration_clip_and_backup(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        # PWA assets and page hooks.
        manifest = client.get("/static/manifest.webmanifest")
        assert manifest[0] == 200
        assert b'"display": "standalone"' in manifest[2]
        sw_status, sw_headers, sw_body = client.get("/static/sw.js")
        assert sw_status == 200
        assert headers_dict(sw_headers).get("service-worker-allowed") == "/"
        assert b"offline" in sw_body.lower()
        assert b'scope: "/"' in client.get("/static/app.js")[2]
        assert client.get("/static/icon.svg")[0] == 200
        for asset in (
            "emblem.png",
            "wordmark.png",
            "icon-192.png",
            "icon-512.png",
        ):
            assert client.get("/static/" + asset)[0] == 200, asset
        live = client.get("/live")[2].decode("utf-8")
        assert "manifest.webmanifest" in live
        assert "theme-color" in live
        assert "/static/emblem.png" in live
        assert "/static/wordmark.png" in live
        assert "brand-badge" not in live
        version = __import__("vigil").__version__
        assert (
            '<img class="brand-emblem" src="/static/emblem.png?v=%s"' % version
        ) in live
        assert (
            '<img class="brand-wordmark" src="/static/wordmark.png?v=%s"' % version
        ) in live
        assert ("/static/app.css?v=%s" % version) in live
        assert ("/static/app.js?v=%s" % version) in live
        css_status, css_headers, _ = client.get("/static/app.css?v=%s" % version)
        assert css_status == 200
        assert headers_dict(css_headers).get("cache-control") == "no-cache"
        for route, script in (
            ("/zones", "zones.js"),
            ("/settings", "settings.js"),
            ("/models", "models.js"),
        ):
            page = client.get(route)[2].decode("utf-8")
            assert ("/static/%s?v=%s" % (script, version)) in page, route
        playback = client.get("/playback")[2].decode("utf-8")
        assert "data-playback-zoom" in playback
        assert "data-playback-scrub" in playback
        assert "data-playback-time" in playback
        assert "data-playback-timeline" in playback
        assert "data-playback-export" in playback
        restream = client.get("/api/restream")
        assert restream[0] == 200 and json.loads(restream[2])["mode"] == "mjpeg"
        cameras_page = client.get("/cameras")[2].decode("utf-8")
        assert "data-onvif-discover" in cameras_page
        assert "data-onvif-profiles" in cameras_page
        status, _, report_body = client.get("/api/calibration/report")
        assert status == 200
        report = json.loads(report_body)
        assert "thresholds" in report and "people" in report
        assert "embeddings" not in report_body.decode("utf-8").lower()[:25]

        # Event clip uses pre/post roll from config and returns a playable MP4.
        from vigil.storage.schema import event as event_table

        prefix = Path(context.data_path) / "recordings" / "front"
        segment = make_video(prefix / "clip.mp4", frames=16, fps=8)
        now = time.time()
        context.recording_store.add(
            "front",
            "front/clip.mp4",
            now - 5,
            now + 5,
            size_bytes=segment.stat().st_size,
        )
        with context.database.engine.begin() as conn:
            result = conn.execute(
                event_table.insert().values(
                    ts_start=now,
                    ts_end=now + 0.5,
                    camera_id="front",
                    type="motion",
                )
            )
            event_id = int(result.inserted_primary_key[0])
        status, headers, body = client.get("/api/events/%d/clip" % event_id)
        assert status == 200, body[:200]
        assert headers_dict(headers).get("content-type") == "video/mp4"
        assert len(body) > 100

        # Backup create/restore staging endpoint.
        status, _, body = client.post("/api/backups", headers={"X-CSRF-Token": csrf})
        assert status == 201
        backup_name = json.loads(body)["name"]
        status, _, body = client.post(
            "/api/backups/%s/restore" % backup_name,
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert json.loads(body)["restart_required"] is True
        status, _, _ = client.post(
            "/api/backups/not-a-backup/restore", headers={"X-CSRF-Token": csrf}
        )
        assert status == 400
        status, _, _ = client.post(
            "/api/backups/vigil-missing.db/restore", headers={"X-CSRF-Token": csrf}
        )
        assert status == 404
    finally:
        close_env(context, server)


def headers_dict(headers):
    return {key.lower(): value for key, value in headers}


def test_cli_backup_and_calibration_commands(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    context = AppContext(VigilConfig(), data_path=data, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Cal Person")
    finally:
        context.shutdown(timeout=2.0)
    base = ["--config", str(config), "--data-dir", str(data)]
    code, out, err = run_cli(["backup", "create", "--json"] + base)
    assert code == 0, err
    backup_name = json.loads(out)["name"]
    code, out, err = run_cli(["backup", "list", "--json"] + base)
    assert code == 0 and json.loads(out)[0]["name"] == backup_name
    code, out, err = run_cli(["backup", "verify", backup_name, "--json"] + base)
    assert code == 0, err
    code, out, err = run_cli(["backup", "restore", backup_name] + base)
    assert code == 2
    code, out, err = run_cli(["backup", "restore", backup_name, "--yes", "--json"] + base)
    assert code == 0, err
    assert json.loads(out)["restart_required"] is True
    code, out, err = run_cli(["people", "calibration", "--json"] + base)
    assert code == 0, err
    report = json.loads(out)
    assert report["totals"]["people"] >= 1
    assert any(item["name"] == "Cal Person" for item in report["people"])
    report_path = tmp_path / "reports" / "calibration.json"
    code, out, err = run_cli(
        ["people", "calibration", "--output", str(report_path)] + base
    )
    assert code == 0, err
    assert report_path.is_file()
    assert json.loads(report_path.read_text(encoding="utf-8"))["totals"]["people"] >= 1

    missing_base = ["--config", str(config), "--data-dir", str(tmp_path / "empty-data")]
    code, out, err = run_cli(["backup", "create", "--json"] + missing_base)
    assert code == 1


def test_nanodet_decoder_output_format_and_license_metadata(tmp_path):
    from vigil.analysis.objects import ObjectDetector
    from vigil.config.models import DetectionConfig
    from vigil.model_manager import list_models

    cfg = DetectionConfig(
        enabled=True,
        model="nanodet_plus_m_1_5x_416",
        input_size=416,
        objects=["person"],
        min_score=0.5,
    )
    model_file = tmp_path / "nanodet.onnx"
    model_file.write_bytes(b"fake-onnx")
    detector = ObjectDetector(
        cfg, model_file, session_factory=lambda *_: object()
    )
    detector._meta = {
        "size": 416.0,
        "width": 832.0,
        "height": 416.0,
        "scale": 2.0,
        "scale_x": 2.0,
        "scale_y": 1.0,
        "pad_x": 0.0,
        "pad_y": 0.0,
    }
    outputs = []
    for stride in (8, 16, 32, 64):
        feature = 416 // stride
        anchors = feature * feature
        cls = np.zeros((1, anchors, 80), dtype=np.float32)
        bbox = np.zeros((1, anchors, 32), dtype=np.float32)
        if stride == 8:
            cls[0, 20 * feature + 10, 0] = 0.9
        outputs.extend([cls, bbox])
    found = detector.decode(outputs)
    assert len(found) == 1
    assert found[0].label == "person"
    assert found[0].score == pytest.approx(0.9)
    assert found[0].rect[0] > 90 and found[0].rect[2] > 50

    # Real ONNX Runtime export order: cls8, cls16, cls32, bbox8, bbox16, bbox32.
    cls_maps = [np.zeros((1, (416 // s) ** 2, 80), dtype=np.float32) for s in (8, 16, 32)]
    bbox_maps = [np.zeros((1, (416 // s) ** 2, 32), dtype=np.float32) for s in (8, 16, 32)]
    cls_maps[0][0, 20 * 52 + 10, 0] = 0.8
    grouped = detector.decode(cls_maps + bbox_maps)
    assert len(grouped) == 1
    assert grouped[0].label == "person"

    from vigil.analysis.objects import nanodet_label

    assert nanodet_label(56) == "chair"
    assert nanodet_label(79) == "toothbrush"

    # Stride-64 head (36 anchors at 416) must not be dropped.
    stride64_cls = [np.zeros((1, (416 // s) ** 2, 80), dtype=np.float32) for s in (8, 16, 32)]
    stride64_bbox = [np.zeros((1, (416 // s) ** 2, 32), dtype=np.float32) for s in (8, 16, 32)]
    stride64_cls.append(np.zeros((1, 36, 80), dtype=np.float32))
    stride64_bbox.append(np.zeros((1, 36, 32), dtype=np.float32))
    stride64_cls[-1][0, 0, 0] = 0.7
    stride64 = detector.decode(stride64_cls + stride64_bbox)
    assert len(stride64) == 1 and stride64[0].label == "person"

    # Preprocessing metadata must map 416-space boxes back to the source frame.
    blob = detector._preprocess(np.zeros((240, 320, 3), dtype=np.uint8))
    assert blob.shape == (1, 3, 416, 416)
    scaled = detector.decode(cls_maps + bbox_maps)
    assert len(scaled) == 1
    # Anchor column 10/52 on a 320px-wide frame lands near x=61 in the source.
    assert 40 < scaled[0].rect[0] < 90
    assert scaled[0].rect[2] > 10

    assert detector.decode([{"unexpected": True}]) == []
    assert "do not match" in detector.status.reason

    registry = {item["name"]: item for item in list_models(tmp_path)}
    entry = registry["nanodet_plus_m_1_5x_416"]
    assert entry["sha256"] == "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186"
    assert "Apache-2.0" in entry["license"]


def test_two_virtual_onvif_devices_profiles_and_ptz(tmp_path):
    from vigil.onvif import OnvifClient

    class Handler(BaseHTTPRequestHandler):
        mode = "device"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8", "replace")
            auth = self.headers.get("Authorization", "")
            expected = "Basic " + base64.b64encode(b"admin:s3cret").decode()
            if auth != expected:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="onvif"')
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                return
            if "GetDeviceInformation" in body:
                payload = onvif_fixtures.DEVICE_INFO_XML
            elif "GetProfiles" in body:
                payload = onvif_fixtures.PROFILES_XML
            elif "GetVideoEncoderConfigurations" in body:
                payload = onvif_fixtures.ENCODER_CONFIGS_XML
            elif "GetStreamUri" in body:
                payload = onvif_fixtures.STREAM_URI_XML
            elif "ContinuousMove" in body or "Stop" in body or "AbsoluteMove" in body:
                payload = onvif_fixtures.PTZ_OK_XML
            else:
                # Empty services response; client falls back to device endpoint.
                payload = (
                    onvif_fixtures.ENVELOPE_OPEN
                    + "<tds:GetServicesResponse/>\n"
                    + onvif_fixtures.ENVELOPE_CLOSE
                )
            data = payload.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/soap+xml")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    devices = []
    try:
        for index in range(2):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            devices.append(server)
            client = OnvifClient(
                "127.0.0.1", "admin", "s3cret", port=server.server_address[1]
            )
            info = client.device_information()
            assert info["manufacturer"] == "Acme Cameras"
            profiles = client.profiles()
            assert [item.token for item in profiles[:2]] == ["Profile_1", "Profile_2"]
            uri = client.stream_uri("Profile_2")
            assert uri.startswith("rtsp://")
            client.continuous_move("Profile_1", pan=0.1, tilt=0.0, zoom=0.0)
            client.stop_ptz("Profile_1")
        assert len(devices) == 2
    finally:
        for server in devices:
            server.shutdown()
            server.server_close()
