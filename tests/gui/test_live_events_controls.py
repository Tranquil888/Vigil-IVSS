import time

from tests.gui.fakes import FakeContext, FakeManager
from vigil.config.models import CameraConfig, VigilConfig
from vigil.gui.shell import MainWindow


def build_window(tmp_path, camera_ids):
    config = VigilConfig(
        cameras=[
            CameraConfig(id=camera_id, name=camera_id.title(), source="0")
            for camera_id in camera_ids
        ]
    )
    context = FakeContext(config)
    context.manager = FakeManager(camera_ids)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    return window, context


def grid_positions(page, camera_ids):
    positions = []
    for camera_id in camera_ids:
        index = page.grid_layout.indexOf(page.tiles[camera_id])
        row, column, _, _ = page.grid_layout.getItemPosition(index)
        positions.append((row, column))
    return positions


def test_camera_rename_updates_live_tiles_without_a_rebuild(qapp, tmp_path):
    window, context = build_window(tmp_path, ["front"])
    try:
        page = window.live_page
        page.open_single("front")
        before_tile = page.tiles["front"]
        context.config.cameras[0].name = "Porch"
        context.config.display.single_fps = 20.0

        page.refresh()

        assert page.tiles["front"] is before_tile
        assert page.tiles["front"].label == "Porch"
        assert page.single_tiles["front"].label == "Porch"
        assert page.single_tiles["front"]._timer.interval() == 50
        assert "Porch" in page.single_hint.text()
        assert "20 fps" in page.single_hint.text()
        index = page.camera_combo.findData("front")
        assert page.camera_combo.itemText(index) == "Porch"
    finally:
        window._quitting = True
        window.close()


def test_events_camera_filter_follows_config_changes(qapp, tmp_path):
    from vigil.config.models import CameraConfig

    window, context = build_window(tmp_path, ["front"])
    try:
        page = window.events_page
        assert page.camera_combo.findData("front") >= 0
        context.config.cameras.append(
            CameraConfig(id="gate", name="Gate", source="0")
        )
        page.refresh()
        assert page.camera_combo.findData("gate") >= 0

        page.camera_combo.setCurrentIndex(page.camera_combo.findData("gate"))
        context.config.cameras[-1].name = "Side gate"
        page.refresh()
        assert page.camera_combo.currentData() == "gate"
        assert page.camera_combo.currentText() == "Side gate"

        context.config.cameras = [
            camera for camera in context.config.cameras if camera.id != "gate"
        ]
        page.refresh()
        assert page.camera_combo.findData("gate") < 0
        assert page.camera_combo.currentData() == ""
    finally:
        window._quitting = True
        window.close()


def test_live_grid_stays_visible_with_no_enabled_cameras(qapp, tmp_path):
    from PySide6.QtWidgets import QLabel

    config = VigilConfig(
        cameras=[
            CameraConfig(
                id="front", name="Front door", source="0", enabled=False
            )
        ]
    )
    context = FakeContext(config)
    context.manager = FakeManager([])
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    try:
        page = window.live_page
        assert page.view.mode == "content"
        assert page.grid_button.isChecked()
        assert page.modes.currentWidget() is page.grid_host
        assert page.grid_root is not None
        placeholders = page.grid_root.findChildren(QLabel, "TilePlaceholder")
        assert len(placeholders) == 4
        assert {label.text() for label in placeholders} == {"No camera enabled"}
        assert page.tiles == {}

        page.columns_combo.setCurrentIndex(page.columns_combo.findText("1"))
        placeholders = page.grid_root.findChildren(QLabel, "TilePlaceholder")
        assert len(placeholders) == 2
        assert page.modes.currentWidget() is page.grid_host
    finally:
        window._quitting = True
        window.close()


def test_display_fps_changes_apply_to_existing_tiles(qapp, tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")],
        display={"grid_fps": 15.0, "single_fps": 30.0},
    )
    context = FakeContext(config)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    try:
        page = window.live_page
        assert page.tiles["front"]._timer.interval() == 66
        assert page.single_tiles["front"]._timer.interval() == 33

        config.display.grid_fps = 10.0
        config.display.single_fps = 20.0
        page.refresh()

        assert page.tiles["front"]._timer.interval() == 100
        assert page.single_tiles["front"]._timer.interval() == 50
    finally:
        window._quitting = True
        window.close()


def test_live_columns_override_shape_and_preserve_single_view(qapp, tmp_path):
    camera_ids = ["cam0", "cam1", "cam2", "cam3"]
    window, _context = build_window(tmp_path, camera_ids)
    try:
        page = window.live_page
        assert [
            page.columns_combo.itemText(index)
            for index in range(page.columns_combo.count())
        ] == ["Auto", "1", "2", "3", "4"]
        assert page.columns_combo.accessibleName() == "Grid columns"
        assert "column" in page.columns_combo.toolTip().lower()

        page.columns_combo.setCurrentIndex(page.columns_combo.findText("3"))
        assert grid_positions(page, camera_ids) == [
            (0, 0),
            (0, 1),
            (0, 2),
            (1, 0),
        ]

        page.open_single("cam2")
        assert page.modes.currentWidget() is page.single_host
        page.columns_combo.setCurrentIndex(page.columns_combo.findText("1"))
        assert grid_positions(page, camera_ids) == [
            (0, 0),
            (1, 0),
            (2, 0),
            (3, 0),
        ]
        assert page.modes.currentWidget() is page.single_host
        assert page.camera_combo.currentData() == "cam2"

        page.columns_combo.setCurrentIndex(page.columns_combo.findText("Auto"))
        assert grid_positions(page, camera_ids) == [
            (0, 0),
            (0, 1),
            (1, 0),
            (1, 1),
        ]
    finally:
        window._quitting = True
        window.close()


def test_live_columns_do_not_create_empty_tiles_when_count_is_smaller(
    qapp, tmp_path
):
    window, _context = build_window(tmp_path, ["front", "gate"])
    try:
        page = window.live_page
        page.columns_combo.setCurrentIndex(page.columns_combo.findText("4"))
        assert grid_positions(page, ["front", "gate"]) == [(0, 0), (0, 1)]
    finally:
        window._quitting = True
        window.close()


def event(event_id, event_type, person_id=None, cluster_id=None):
    return {
        "id": event_id,
        "ts_start": time.time() - event_id,
        "ts_end": time.time() - event_id + 1,
        "camera_id": "front",
        "type": event_type,
        "person_id": person_id,
        "unknown_cluster_id": cluster_id,
        "score": 0.9,
        "snapshot_id": None,
    }


def test_events_alerts_only_filters_before_the_limit(qapp, tmp_path):
    window, context = build_window(tmp_path, ["front"])
    try:
        page = window.events_page
        context.names[2] = "Bob"
        context.people_meta[2] = {
            "id": 2,
            "name": "Bob",
            "role": "visitor",
            "role_label": "Visitor",
            "role_alert": False,
            "watchlist": False,
        }
        context.reader._events = [
            event(index, "motion") for index in range(1, 13)
        ] + [event(13, "stranger", cluster_id=9)]
        page.limit_spin.setValue(10)
        page.alerts_box.setChecked(True)

        assert page.refresh() == 1
        assert page.table.rowCount() == 1
        assert page.table.item(0, 2).text() == "Stranger"
    finally:
        window._quitting = True
        window.close()


def test_events_alerts_only_filter_keeps_strangers_uncertain_and_alert_roles(
    qapp, tmp_path
):
    window, context = build_window(tmp_path, ["front"])
    try:
        page = window.events_page
        context.names.update({2: "Bob", 3: "Cat"})
        context.people_meta[2] = {
            "id": 2,
            "name": "Bob",
            "role": "visitor",
            "role_label": "Visitor",
            "role_alert": False,
            "watchlist": False,
        }
        context.people_meta[3] = {
            "id": 3,
            "name": "Cat",
            "role": "escort",
            "role_label": "Night Escort",
            "role_alert": True,
            "watchlist": False,
        }
        context.reader._events = [
            event(1, "stranger", cluster_id=3),
            event(2, "motion"),
            event(3, "known_face", person_id=2),
            event(4, "known_face", person_id=3),
            event(5, "uncertain_face"),
        ]
        assert page.alerts_box.accessibleName() == "Alerts only"
        page.alerts_box.setChecked(True)
        count = page.refresh()

        assert count == 3
        assert page.table.rowCount() == 3
        types = [page.table.item(row, 2).text() for row in range(3)]
        assert types == ["Stranger", "Known face", "Uncertain"]
        assert page.table.item(1, 3).text() == "Cat"
        page.table.selectRow(1)
        qapp.processEvents()
        assert "Role: Night Escort" in page.detail.toPlainText()
        assert "Role: escort" not in page.detail.toPlainText()

        page.alerts_box.setChecked(False)
        assert page.refresh() == 5
        assert page.table.rowCount() == 5
    finally:
        window._quitting = True
        window.close()
