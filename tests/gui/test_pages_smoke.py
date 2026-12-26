import pytest

from tests.gui.fakes import FakeContext, FakeManager
from vigil.config.models import CameraConfig, VigilConfig
from vigil.gui.shell import MainWindow


@pytest.fixture
def window(qapp, tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")]
    )
    context = FakeContext(config)
    built = MainWindow(context, config, config_path=tmp_path / "config.toml")
    yield built
    built._quitting = True
    built.close()


def test_every_page_reaches_empty_loading_and_error(window):
    for page in window.pages:
        page.show_empty()
        assert page.view.mode == "empty", page.title
        page.show_loading()
        assert page.view.mode == "loading", page.title
        page.show_error("something failed")
        assert page.view.mode == "error", page.title
        page.show_content()
        assert page.view.mode == "content", page.title


def test_cameras_page_lists_the_configured_camera(window):
    page = window.cameras_page
    assert page.list_widget.count() == 1
    assert page.list_widget.item(0).text().startswith("Front door")


def test_events_page_lists_a_row(window):
    page = window.events_page
    assert page.table.rowCount() == 1
    assert page.table.item(0, 1).text() == "front"


def test_events_page_has_gallery_cards_and_metric_pills(window):
    page = window.events_page
    assert len(page.gallery_cards) == 1
    assert "Alerts" in page.metric_alerts.text()
    assert "Detections" in page.metric_detections.text()
    assert "Motion" in page.metric_motion.text()


def test_people_page_lists_a_person(window):
    page = window.people_page
    assert page.list_widget.count() == 1
    assert page.list_widget.item(0).text() == "Ann"


def test_live_page_builds_a_tile_per_camera(window):
    page = window.live_page
    assert list(page.tiles) == ["front"]
    assert page.view.mode == "content"


@pytest.mark.parametrize(
    "count, expected",
    [
        (1, [(0, 0)]),
        (2, [(0, 0), (0, 1)]),
        (3, [(0, 0), (0, 1), (1, 0)]),
        (4, [(0, 0), (0, 1), (1, 0), (1, 1)]),
    ],
)
def test_live_page_places_tiles_in_a_grid(qapp, tmp_path, count, expected):
    camera_ids = ["cam%d" % index for index in range(count)]
    config = VigilConfig(
        cameras=[
            CameraConfig(id=camera_id, name=camera_id.title(), source="0")
            for camera_id in camera_ids
        ]
    )
    context = FakeContext(config)
    context.manager = FakeManager(camera_ids)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    try:
        page = window.live_page
        positions = []
        for camera_id in camera_ids:
            index = page.grid_layout.indexOf(page.tiles[camera_id])
            row, column, _, _ = page.grid_layout.getItemPosition(index)
            positions.append((row, column))
        assert positions == expected
    finally:
        window._quitting = True
        window.close()


def test_settings_page_has_a_reset_row_and_advanced_toggle(window):
    page = window.settings_page
    assert page.rows
    page.advanced_box.setChecked(True)
    assert any(row.advanced and not row.isHidden() for row in page.rows)
    page.advanced_box.setChecked(False)
    assert page.view.mode == "content"


def test_settings_page_exposes_min_tracklet_observations(window):
    page = window.settings_page
    bindings = {
        (section, attribute): row
        for section, attribute, row in page._bindings
    }
    assert ("face", "min_tracklet_observations") in bindings
    row = bindings[("face", "min_tracklet_observations")]
    assert row.value() == 1


def test_settings_save_rejects_invalid_values_without_partial_changes(
    window, tmp_path
):
    page = window.settings_page
    bindings = {
        (section, attribute): row
        for section, attribute, row in page._bindings
    }
    bindings[("face", "known_threshold")].set_value(0.35)
    bindings[("face", "unknown_threshold")].set_value(0.34)
    before = window.config.face.known_threshold

    page.save()

    assert window.config.face.known_threshold == before
    assert page.feedback.objectName() == "FeedbackError"
    assert not (tmp_path / "config.toml").exists()


def test_settings_save_writes_file_and_applies_new_sections(window, tmp_path):
    page = window.settings_page
    bindings = {
        (section, attribute): row
        for section, attribute, row in page._bindings
    }
    bindings[("face", "min_face_px")].set_value(44)
    bindings[("display", "grid_fps")].set_value(12.0)

    page.save()

    assert page.feedback.objectName() == "FeedbackInfo"
    assert window.config.face.min_face_px == 44
    assert window.config.display.grid_fps == 12.0
    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert "min_face_px = 44" in text
    assert "grid_fps = 12" in text


def test_settings_save_restores_sections_when_the_file_write_fails(
    window, monkeypatch
):
    page = window.settings_page
    bindings = {
        (section, attribute): row
        for section, attribute, row in page._bindings
    }
    bindings[("face", "min_face_px")].set_value(44)
    before_face = window.config.face

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("vigil.gui.pages.settings.save_config", fail)

    page.save()

    assert page.feedback.objectName() == "FeedbackError"
    assert window.config.face is before_face
    assert window.config.face.min_face_px == 48


def test_diagnostics_refresh_preserves_scroll_position(window, qapp):
    page = window.diagnostics_page
    window.resize(1024, 680)
    window.show()
    window.set_page(5)
    qapp.processEvents()
    bar = page.text.verticalScrollBar()
    page.text.setPlainText("\n".join("line %d" % i for i in range(400)))
    qapp.processEvents()
    assert bar.maximum() > 200
    bar.setValue(120)
    qapp.processEvents()
    before = bar.value()
    page.report = lambda: "\n".join("line %d" % i for i in range(420))
    assert page.refresh() is True
    qapp.processEvents()
    assert bar.value() == before

    bar.setValue(bar.maximum())
    qapp.processEvents()
    page.report = lambda: "\n".join("line %d" % i for i in range(440))
    assert page.refresh() is True
    qapp.processEvents()
    assert bar.value() == bar.maximum()


def test_page_feedback_reaches_the_status_bar(window):
    page = window.people_page

    page.report_action("Saved.", "warning")

    assert page.feedback.text() == "Saved."
    assert not page.feedback.isHidden()
    assert window.statusBar().currentMessage() == "Saved."


def test_events_page_export_neutralizes_formula_cells(
    window, monkeypatch, tmp_path
):
    import csv

    page = window.events_page
    page.context.reader._events[0]["zone"] = "=1+1"
    page.refresh()
    target = tmp_path / "events.csv"

    class Dialog:
        @staticmethod
        def getSaveFileName(*args, **kwargs):
            return str(target), "CSV (*.csv)"

    monkeypatch.setattr("vigil.gui.pages.events.QFileDialog", Dialog)
    page.export_csv()
    with target.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["zone"] == "'=1+1"


def test_cameras_page_keeps_a_multiline_source(window):
    page = window.cameras_page

    page.source_field.set_value("C:\\clips\\one.mp4\nC:\\clips\\two.mp4")

    assert page.source_field.value().splitlines() == [
        "C:\\clips\\one.mp4",
        "C:\\clips\\two.mp4",
    ]


def test_people_page_imports_several_photos_at_once(
    window, monkeypatch, tmp_path
):
    page = window.people_page
    paths = []
    for name in ("one.jpg", "two.jpg", "three.jpg"):
        path = tmp_path / name
        path.write_bytes(b"photo")
        paths.append(str(path))

    class Dialog:
        @staticmethod
        def getOpenFileNames(*args, **kwargs):
            return paths, "Images"

    monkeypatch.setattr("vigil.gui.pages.people.QFileDialog", Dialog)
    seen = []

    def record(person_id, path):
        seen.append(path.name)
        return True, "Photo saved."

    window.context.add_person_photo = record

    page.import_photo()

    assert seen == ["one.jpg", "two.jpg", "three.jpg"]
    assert page.feedback.text() == "Imported 3 photo(s)."


def test_people_page_reports_a_failed_photo(window, monkeypatch, tmp_path):
    page = window.people_page
    good = tmp_path / "good.jpg"
    bad = tmp_path / "bad.jpg"
    good.write_bytes(b"photo")
    bad.write_bytes(b"photo")

    class Dialog:
        @staticmethod
        def getOpenFileNames(*args, **kwargs):
            return [str(good), str(bad)], "Images"

    monkeypatch.setattr("vigil.gui.pages.people.QFileDialog", Dialog)

    def record(person_id, path):
        if path.name == "bad.jpg":
            return False, "no face found"
        return True, "Photo saved."

    window.context.add_person_photo = record

    page.import_photo()

    assert page.feedback.text() == (
        "Imported 1 photo(s), 0 already on file. 1 failed. bad.jpg: no face found"
    )
    assert page.feedback.objectName() == "FeedbackError"


def test_events_page_marks_stranger_rows_for_the_green_bar(window):
    from vigil.gui.pages.events import STRANGER_ROLE

    page = window.events_page
    assert page.table.item(0, 0).data(STRANGER_ROLE) is True
    assert page.table.item(0, 3).text() == "Unknown #3"

    page.context.reader._events[0]["type"] = "known_face"
    page.refresh()
    assert not page.table.item(0, 0).data(STRANGER_ROLE)


def test_events_page_filters_by_time_range_and_exports_csv(
    window, monkeypatch, tmp_path
):
    page = window.events_page
    old_event = page.context.reader._events[0].copy()
    old_event["ts_start"] = 1.0
    page.context.reader._events.append(old_event)

    page.since_combo.setCurrentIndex(page.since_combo.findText("Last hour"))
    assert page.refresh() == 1
    assert page.summary_label.text().startswith("1 events")

    target = tmp_path / "events.csv"

    class Dialog:
        @staticmethod
        def getSaveFileName(*args, **kwargs):
            return str(target), "CSV (*.csv)"

    monkeypatch.setattr("vigil.gui.pages.events.QFileDialog", Dialog)
    page.export_csv()
    assert target.exists()
    text = target.read_text(encoding="utf-8")
    assert "stranger" in text or "Stranger" in text
    assert "front" in text


def test_live_grid_is_built_from_resizable_splitters_and_double_click_opens_single(
    window,
):
    from PySide6.QtWidgets import QSplitter

    page = window.live_page
    assert isinstance(page.grid_root, QSplitter)
    assert page._row_splitters
    assert page.grid_root.handleWidth() > 0
    assert page._row_splitters[0].handleWidth() > 0

    page.tiles["front"].doubleClicked.emit()

    assert page.modes.currentWidget() is page.single_host
    assert page.camera_combo.currentData() == "front"


def test_people_page_edits_extended_fields_and_shows_avatar(
    window, tmp_path
):
    from PySide6.QtGui import QColor, QPixmap

    page = window.people_page
    avatar_path = tmp_path / "avatar.png"
    pixmap = QPixmap(48, 48)
    pixmap.fill(QColor("#34D058"))
    assert pixmap.save(str(avatar_path))
    page.store.set_avatar(1, str(avatar_path))
    page.refresh()

    assert not page.list_widget.item(0).icon().isNull()
    assert page.avatar_label.pixmap() is not None

    page.name_edit.setText("Ann")
    page.alias_edit.setText("Annie")
    page.role_combo.setCurrentIndex(page.role_combo.findData("visitor"))
    page.notify_box.setChecked(False)
    page.watchlist_box.setChecked(True)
    page.threshold_spin.setValue(0.22)
    page.save_person()

    row = page.store.rows()[0]
    assert row["alias"] == "Annie"
    assert row["role"] == "visitor"
    assert row["notify_enabled"] == 0
    assert row["watchlist"] == 1
    assert row["threshold_override"] == 0.22
    assert page.feedback.text().startswith("Saved")


def test_settings_spec_covers_every_section_field():
    from vigil.config.models import (
        AppConfig,
        CaptureConfig,
        DisplayConfig,
        FaceConfig,
        InferenceConfig,
        MotionConfig,
        NotifyConfig,
        StorageConfig,
    )
    from vigil.gui.pages.settings import SPEC

    sections = {
        "app": AppConfig,
        "inference": InferenceConfig,
        "face": FaceConfig,
        "motion": MotionConfig,
        "display": DisplayConfig,
        "notify": NotifyConfig,
        "capture": CaptureConfig,
        "storage": StorageConfig,
    }
    covered = {
        (section_name, attribute)
        for _title, section_name, fields in SPEC
        for _label, attribute, *_rest in fields
    }
    expected = {
        (section_name, name)
        for section_name, model in sections.items()
        for name in model.model_fields
    }
    assert expected <= covered


def test_settings_backend_reload_runs_outside_gui_thread(window, qapp):
    import threading
    import time

    page = window.settings_page
    started = threading.Event()
    release = threading.Event()
    seen = []

    def apply_config():
        seen.append(threading.current_thread() is threading.main_thread())
        started.set()
        release.wait(2.0)
        return {"backend_rebuilt": True, "cameras_rebuilt": False}

    window.context.backend_will_rebuild = lambda: True
    window.context.apply_config = apply_config
    page.save()

    assert started.wait(1.0)
    assert seen == [False]
    assert not page.save_button.isEnabled()
    release.set()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not page.save_button.isEnabled():
        qapp.processEvents()
        time.sleep(0.01)
    assert page.save_button.isEnabled()
    assert "applied" in page.feedback.text().lower()
    assert "face backend was reloaded" in page.feedback.text()


def test_settings_page_shows_the_insightface_model_license_note(window):
    from PySide6.QtWidgets import QLabel

    labels = [
        label.text()
        for label in window.settings_page.findChildren(QLabel)
    ]
    assert any(
        "non-commercial research" in text.lower() for text in labels
    )
