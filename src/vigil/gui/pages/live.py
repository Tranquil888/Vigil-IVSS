"""Live page. Grid and single view, both fed only by LatestFrame.

The grid is built from nested splitters so every divider can be dragged to
resize tiles. The layout still fills the page and exposes the same camera-id
tile map as before.
"""

from __future__ import annotations

import math
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..widgets.video import VideoTile
from .base import Page


class _SplitGridAdapter:
    """Small read-only view of the splitter grid for callers that inspect it."""

    def __init__(self, page: "LivePage") -> None:
        self.page = page

    def indexOf(self, widget) -> int:
        for index, camera_id in enumerate(self.page._grid_order):
            if self.page.tiles.get(camera_id) is widget:
                return index
        return -1

    def count(self) -> int:
        return len(self.page._grid_order)

    def getItemPosition(self, index: int):
        if index < 0 or index >= len(self.page._grid_order):
            return (-1, -1, 0, 0)
        columns = max(1, int(self.page._active_columns))
        row, column = divmod(int(index), columns)
        return (row, column, 1, 1)


class LivePage(Page):
    def __init__(self, context, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            "Live",
            "No cameras enabled",
            "Enable a camera in Cameras. Live tiles appear here once capture starts.",
            None,
            parent,
        )
        self.context = context
        self.scheme = "dark"
        self.tiles: Dict[str, VideoTile] = {}
        self.single_tiles: Dict[str, VideoTile] = {}
        self._camera_ids = None
        self._grid_shape = (0, 0)
        self._grid_order = []
        self._active_columns = 1
        self._row_splitters = []
        self.grid_root: Optional[QSplitter] = None

        control = QHBoxLayout()
        control.setSpacing(8)
        self.grid_button = QPushButton("Grid")
        self.grid_button.setCheckable(True)
        self.grid_button.setChecked(True)
        self.grid_button.setAutoExclusive(True)
        self.grid_button.clicked.connect(self.show_grid)
        self.single_button = QPushButton("Single")
        self.single_button.setCheckable(True)
        self.single_button.setAutoExclusive(True)
        self.single_button.clicked.connect(self.show_single_mode)
        self.columns_combo = QComboBox()
        self.columns_combo.setAccessibleName("Grid columns")
        self.columns_combo.setToolTip(
            "Choose how many columns the camera grid uses; Auto picks a "
            "near-square layout"
        )
        self.columns_combo.addItem("Auto", 0)
        for count in (1, 2, 3, 4):
            self.columns_combo.addItem(str(count), count)
        self.columns_combo.currentIndexChanged.connect(self._on_columns_changed)
        self.camera_combo = QComboBox()
        self.camera_combo.setMinimumWidth(180)
        self.camera_combo.setAccessibleName("Single view camera")
        self.camera_combo.currentIndexChanged.connect(self._on_combo_changed)
        self.reset_button = QPushButton("Reset layout")
        self.reset_button.setToolTip("Reset the resizable grid to equal tiles")
        self.reset_button.clicked.connect(self.reset_grid_layout)
        control.addWidget(self.grid_button)
        control.addWidget(self.single_button)
        control.addSpacing(12)
        control.addWidget(QLabel("Columns"))
        control.addWidget(self.columns_combo)
        control.addSpacing(12)
        control.addWidget(QLabel("Camera"))
        control.addWidget(self.camera_combo)
        control.addStretch(1)
        control.addWidget(self.reset_button)
        self.header.addLayout(control)

        self.modes = QStackedWidget()
        self.grid_host = QWidget()
        self.grid_box = QVBoxLayout(self.grid_host)
        self.grid_box.setContentsMargins(0, 0, 0, 0)
        self.grid_box.setSpacing(0)
        self.grid_layout = _SplitGridAdapter(self)
        self.single_host = QWidget()
        single_layout = QVBoxLayout(self.single_host)
        single_layout.setContentsMargins(0, 0, 0, 0)
        single_layout.setSpacing(8)
        self.single_hint = QLabel("")
        self.single_hint.setObjectName("Muted")
        single_layout.addWidget(self.single_hint)
        self.single_slot = QVBoxLayout()
        single_layout.addLayout(self.single_slot, 1)
        self.modes.addWidget(self.grid_host)
        self.modes.addWidget(self.single_host)
        self.body_layout.addWidget(self.modes, 1)

        self.view.set_retry(self.refresh)
        self.refresh()

    def set_scheme(self, scheme: str) -> None:
        self.scheme = scheme
        for tile in list(self.tiles.values()) + list(self.single_tiles.values()):
            tile.set_scheme(scheme)

    def show_grid(self) -> None:
        self.set_mode("grid")
        self.report_action("Showing the camera grid.")

    def show_single_mode(self) -> None:
        self.set_mode("single")
        camera = self.camera_combo.currentText()
        self.report_action(
            "Showing %s." % camera if camera else "No camera to show."
        )

    def set_mode(self, mode: str) -> None:
        if mode == "grid":
            self.grid_button.setChecked(True)
            self.modes.setCurrentWidget(self.grid_host)
        else:
            self.single_button.setChecked(True)
            self.modes.setCurrentWidget(self.single_host)
            self._show_single(self._current_camera_id())

    def reset_grid_layout(self) -> None:
        for splitter in self._row_splitters:
            count = max(1, splitter.count())
            splitter.setSizes([1000] * count)
        if self.grid_root is not None:
            count = max(1, self.grid_root.count())
            self.grid_root.setSizes([1000] * count)
        self.report_action("Grid layout reset to equal tiles.")

    def refresh(self) -> None:
        try:
            camera_ids = list(self.context.manager.camera_ids)
        except Exception as err:
            self.show_error("Could not read the camera list: %s" % err)
            return
        if camera_ids != self._camera_ids:
            self._rebuild(camera_ids)
        self._sync_labels()
        self._sync_tile_rates()
        self.show_content()

    def _sync_labels(self) -> None:
        names = {
            camera.id: camera.name for camera in self.context.config.cameras
        }
        for camera_id, tile in self.tiles.items():
            label = names.get(camera_id, camera_id)
            if tile.label != label:
                tile.label = label
                tile.setToolTip("%s — double-click for single view" % label)
                tile.update()
        for camera_id, tile in self.single_tiles.items():
            label = names.get(camera_id, camera_id)
            if tile.label != label:
                tile.label = label
                tile.update()
        self.camera_combo.blockSignals(True)
        for index in range(self.camera_combo.count()):
            camera_id = self.camera_combo.itemData(index)
            label = names.get(camera_id)
            if label is not None and self.camera_combo.itemText(index) != label:
                self.camera_combo.setItemText(index, label)
        self.camera_combo.blockSignals(False)
        if self.single_tiles:
            self._update_single_hint()

    def _sync_tile_rates(self) -> None:
        display = self.context.config.display
        for tile in self.tiles.values():
            tile.set_fps(display.grid_fps)
        for tile in self.single_tiles.values():
            tile.set_fps(display.single_fps)
        if self.single_tiles:
            self._update_single_hint()

    def _rebuild(self, camera_ids) -> None:
        for tile in list(self.tiles.values()) + list(self.single_tiles.values()):
            tile.stop()
            tile.deleteLater()
        self.tiles.clear()
        self.single_tiles.clear()
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.blockSignals(False)

        # Clear any tile left in the single slot before replacing the map.
        while self.single_slot.count():
            item = self.single_slot.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)

        if self.grid_root is not None:
            self.grid_root.setParent(None)
            self.grid_root.deleteLater()
            self.grid_root = None
        while self.grid_box.count():
            item = self.grid_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._row_splitters = []

        self._camera_ids = list(camera_ids)
        self._grid_order = list(self._camera_ids)
        names = {camera.id: camera.name for camera in self.context.config.cameras}
        if self._camera_ids:
            columns = self._resolve_columns(len(self._camera_ids))
            rows = int(math.ceil(len(self._camera_ids) / float(columns)))
        else:
            preferred = self._preferred_columns()
            columns = max(1, min(preferred, 4)) if preferred > 0 else 2
            rows = 2
        self._active_columns = columns
        self._grid_shape = (rows, columns)

        root = QSplitter(Qt.Vertical, self.grid_host)
        root.setChildrenCollapsible(False)
        root.setHandleWidth(4)
        self.grid_box.addWidget(root)
        self.grid_root = root

        for row_index in range(rows):
            row_splitter = QSplitter(Qt.Horizontal, root)
            row_splitter.setChildrenCollapsible(False)
            row_splitter.setHandleWidth(4)
            for column in range(columns):
                tile_index = row_index * columns + column
                if not self._camera_ids:
                    row_splitter.addWidget(
                        self._placeholder(row_splitter, "No camera enabled")
                    )
                    continue
                if tile_index >= len(self._camera_ids):
                    row_splitter.addWidget(self._placeholder(row_splitter))
                    continue
                camera_id = self._camera_ids[tile_index]
                try:
                    latest = self.context.manager.display_queue(camera_id)
                except Exception:
                    continue
                label = names.get(camera_id, camera_id)
                tile = VideoTile(
                    latest,
                    self.context.overlays,
                    camera_id,
                    fps=self.context.config.display.grid_fps,
                    scheme=self.scheme,
                    label=label,
                )
                tile.setToolTip("%s — double-click for single view" % label)
                tile.doubleClicked.connect(
                    lambda camera_id=camera_id: self.open_single(camera_id)
                )
                self.tiles[camera_id] = tile
                row_splitter.addWidget(tile)
                single = VideoTile(
                    latest,
                    self.context.overlays,
                    camera_id,
                    fps=self.context.config.display.single_fps,
                    scheme=self.scheme,
                    label=label,
                )
                single.setToolTip("Double-click to return to the grid")
                single.doubleClicked.connect(self.show_grid)
                self.single_tiles[camera_id] = single
            row_splitter.setSizes([1000] * columns)
            root.addWidget(row_splitter)
            self._row_splitters.append(row_splitter)
        if rows:
            root.setSizes([1000] * rows)

        self.camera_combo.blockSignals(True)
        for camera_id in self._camera_ids:
            self.camera_combo.addItem(names.get(camera_id, camera_id), camera_id)
        self.camera_combo.blockSignals(False)
        self._show_single(self._current_camera_id())

    @staticmethod
    def _placeholder(parent: QWidget, text: str = "") -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("TilePlaceholder")
        label.setAlignment(Qt.AlignCenter)
        label.setMinimumSize(20, 20)
        return label

    @staticmethod
    def _grid_columns(count: int) -> int:
        """Pick a near-square grid.

        One column made each 4:3 tile full width and short; a near-square
        grid keeps every tile large in a 16:9 window.
        """
        if count < 1:
            return 1
        return max(1, int(math.ceil(math.sqrt(count))))

    def _preferred_columns(self) -> int:
        preferred = self.columns_combo.currentData()
        try:
            return int(preferred or 0)
        except (TypeError, ValueError):
            return 0

    def _resolve_columns(self, count: int) -> int:
        if count < 1:
            return 1
        preferred = self._preferred_columns()
        if preferred > 0:
            return max(1, min(preferred, count))
        return self._grid_columns(count)

    def _on_columns_changed(self, _index: int = -1) -> None:
        mode = "single" if self.modes.currentWidget() is self.single_host else "grid"
        selected = self._current_camera_id()
        self._rebuild(list(self._camera_ids or []))
        index = self.camera_combo.findData(selected)
        if index >= 0:
            self.camera_combo.blockSignals(True)
            self.camera_combo.setCurrentIndex(index)
            self.camera_combo.blockSignals(False)
        self._show_single(selected or self._current_camera_id())
        if mode == "single":
            self.set_mode("single")
        else:
            self.modes.setCurrentWidget(self.grid_host)

    def _current_camera_id(self) -> str:
        data = self.camera_combo.currentData()
        if data:
            return str(data)
        text = self.camera_combo.currentText()
        if text in self.single_tiles:
            return text
        for camera_id in self._camera_ids:
            if self.single_tiles.get(camera_id) is not None:
                if self.single_tiles[camera_id].label == text:
                    return camera_id
        return text

    def _on_combo_changed(self, _index: int) -> None:
        self._show_single(self._current_camera_id())

    def open_single(self, camera_id: str) -> None:
        index = self.camera_combo.findData(camera_id)
        if index >= 0:
            self.camera_combo.blockSignals(True)
            self.camera_combo.setCurrentIndex(index)
            self.camera_combo.blockSignals(False)
        self.set_mode("single")
        label = self.camera_combo.currentText()
        self.report_action("Showing %s." % label if label else "No camera to show.")

    def _single_tile_for(self, camera_id: str):
        tile = self.single_tiles.get(camera_id)
        if tile is None and camera_id:
            for candidate in self._camera_ids or []:
                candidate_tile = self.single_tiles.get(candidate)
                if candidate_tile is not None and candidate_tile.label == camera_id:
                    return candidate_tile
        return tile

    def _update_single_hint(self, camera_id: Optional[str] = None):
        if camera_id is None:
            camera_id = self._current_camera_id()
        tile = self._single_tile_for(camera_id)
        if tile is None:
            self.single_hint.setText("No camera selected.")
            return None
        self.single_hint.setText(
            "%s. Single view refreshes at %d fps."
            % (
                tile.label,
                int(self.context.config.display.single_fps),
            )
        )
        return tile

    def _show_single(self, camera_id: str) -> None:
        while self.single_slot.count():
            item = self.single_slot.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
        tile = self._update_single_hint(camera_id)
        if tile is None:
            return
        self.single_slot.addWidget(tile)
