"""Events page. One bounded reader query per refresh, never in the worker path."""

from __future__ import annotations

import csv
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRect, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.records import EventType
from ...export import csv_cell
from ..theme import palette
from ..widgets.avatar import avatar_icon
from .base import Page

STRANGER_ROLE = Qt.UserRole + 1

SINCE_CHOICES = (
    ("Any time", None),
    ("Last 15 minutes", 15 * 60),
    ("Last hour", 60 * 60),
    ("Last 24 hours", 24 * 60 * 60),
    ("Last 7 days", 7 * 24 * 60 * 60),
)


class StrangerStripeDelegate(QStyledItemDelegate):
    """Draw the green left edge that marks a stranger row.

    The stripe is painted over the first cell instead of adding a column, so
    the table keeps its layout and every value stays in the same place.
    """

    def __init__(self, scheme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.scheme = scheme

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        if index.column() != 0 or not index.data(STRANGER_ROLE):
            return
        stripe = QRect(
            option.rect.left(), option.rect.top(), 3, option.rect.height()
        )
        painter.fillRect(stripe, QColor(palette(self.scheme)["accent"]))


TYPE_LABELS = {
    EventType.MOTION: "Motion",
    EventType.KNOWN_FACE: "Known face",
    EventType.STRANGER: "Stranger",
    EventType.UNCERTAIN_FACE: "Uncertain",
    EventType.CAMERA_OFFLINE: "Camera offline",
    EventType.CAMERA_ONLINE: "Camera online",
}


class EventCard(QFrame):
    """Clickable Frigate-style snapshot card for the event gallery."""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("EventCard")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()
        super().mousePressEvent(event)


class EventsPage(Page):
    def __init__(self, context, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            "Events",
            "No events match",
            "Change the filters, or wait for motion on a camera.",
            None,
            parent,
        )
        self.context = context
        self._rows = []
        self._snapshot_path: Optional[str] = None
        self.scheme = "dark"

        self.toolbar.addWidget(QLabel("Camera"))
        self.camera_combo = QComboBox()
        self.camera_combo.setAccessibleName("Camera filter")
        self.camera_combo.addItem("All cameras", "")
        for camera in context.config.cameras:
            self.camera_combo.addItem(camera.name, camera.id)
        self._camera_signature = [
            (camera.id, camera.name) for camera in context.config.cameras
        ]
        self.toolbar.addWidget(self.camera_combo)

        self.toolbar.addWidget(QLabel("Type"))
        self.type_combo = QComboBox()
        self.type_combo.setAccessibleName("Event type filter")
        self.type_combo.addItem("All types", "")
        for event_type, label in TYPE_LABELS.items():
            self.type_combo.addItem(label, event_type)
        self.toolbar.addWidget(self.type_combo)

        self.toolbar.addWidget(QLabel("Show"))
        self.since_combo = QComboBox()
        self.since_combo.setAccessibleName("Time range filter")
        for label, seconds in SINCE_CHOICES:
            self.since_combo.addItem(label, seconds)
        self.toolbar.addWidget(self.since_combo)

        self.toolbar.addWidget(QLabel("Limit"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setAccessibleName("Maximum rows")
        self.limit_spin.setRange(10, 1000)
        self.limit_spin.setValue(200)
        self.toolbar.addWidget(self.limit_spin)

        self.alerts_box = QCheckBox("Alerts only")
        self.alerts_box.setToolTip(
            "Show strangers, uncertain faces, watchlist people, and roles "
            "with alerts enabled"
        )
        self.alerts_box.setAccessibleName("Alerts only")
        self.toolbar.addWidget(self.alerts_box)

        self.auto_box = QCheckBox("Auto")
        self.auto_box.setToolTip("Refresh the event list every 3 seconds")
        self.auto_box.setAccessibleName("Auto refresh events")
        self.auto_box.setChecked(True)
        self.toolbar.addWidget(self.auto_box)

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_from_button)
        self.toolbar.addWidget(self.refresh_button)

        self.export_button = QPushButton("Export CSV")
        self.export_button.clicked.connect(self.export_csv)
        self.toolbar.addWidget(self.export_button)
        self.toolbar.addStretch(1)
        self.metric_alerts = QLabel("Alerts · 0")
        self.metric_alerts.setObjectName("MetricPill")
        self.metric_detections = QLabel("Detections · 0")
        self.metric_detections.setObjectName("MetricPill")
        self.metric_motion = QLabel("Motion · 0")
        self.metric_motion.setObjectName("MetricPill")
        self.header.addWidget(self.metric_alerts)
        self.header.addWidget(self.metric_detections)
        self.header.addWidget(self.metric_motion)
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("Muted")
        self.header.addWidget(self.summary_label)

        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)

        # The table remains the accessible data model and is exercised by the
        # unit tests, while the visible Events view is a Frigate-style card
        # gallery of snapshots and time pills.
        self.table = QTableWidget(0, 5, self)
        self.table.setVisible(False)
        self.gallery_scroll = QScrollArea()
        self.gallery_scroll.setObjectName("EventGallery")
        self.gallery_scroll.setWidgetResizable(True)
        self.gallery_scroll.setFrameShape(QFrame.NoFrame)
        self.gallery_host = QWidget()
        self.gallery_grid = QGridLayout(self.gallery_host)
        self.gallery_grid.setContentsMargins(2, 2, 2, 2)
        self.gallery_grid.setHorizontalSpacing(12)
        self.gallery_grid.setVerticalSpacing(12)
        self.gallery_grid.setAlignment(Qt.AlignTop)
        self.gallery_cards = []
        self.gallery_scroll.setWidget(self.gallery_host)
        self.table.setHorizontalHeaderLabels(
            ["Time", "Camera", "Type", "Person", "Score"]
        )
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setItemDelegate(StrangerStripeDelegate(self.scheme, self.table))
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        header.setMinimumSectionSize(50)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 120)
        self.table.setColumnWidth(3, 220)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        splitter.addWidget(self.gallery_scroll)

        preview = QWidget()
        preview.setObjectName("Panel")
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(12, 10, 12, 10)
        preview_layout.setSpacing(8)
        heading = QLabel("Event detail")
        heading.setObjectName("SectionTitle")
        preview_layout.addWidget(heading)

        preview_body = QHBoxLayout()
        preview_body.setSpacing(12)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select an event to see its details.")
        self.detail.setAccessibleName("Event detail")
        preview_body.addWidget(self.detail, 1)

        snapshot_column = QVBoxLayout()
        snapshot_column.setSpacing(4)
        self.preview_label = QLabel("No snapshot")
        self.preview_label.setObjectName("SnapshotPreview")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setFixedSize(220, 124)
        self.preview_label.setAccessibleName("Event snapshot preview")
        snapshot_column.addWidget(self.preview_label)
        self.snapshot_path_label = QLabel("")
        self.snapshot_path_label.setObjectName("Muted")
        self.snapshot_path_label.setWordWrap(True)
        snapshot_column.addWidget(self.snapshot_path_label)
        self.open_button = QPushButton("Open snapshot")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_snapshot)
        snapshot_column.addWidget(self.open_button)
        snapshot_column.addStretch(1)
        preview_body.addLayout(snapshot_column)
        preview_layout.addLayout(preview_body, 1)
        splitter.addWidget(preview)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([430, 180])
        self.body_layout.addWidget(splitter, 1)

        self.alerts_box.toggled.connect(self._on_alerts_toggled)

        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._auto_tick)
        self._timer.start()

        self.view.set_retry(self.refresh)
        self.refresh()

    def set_scheme(self, scheme: str) -> None:
        self.scheme = scheme
        delegate = self.table.itemDelegate()
        if isinstance(delegate, StrangerStripeDelegate):
            delegate.scheme = scheme
        self.table.viewport().update()

    def _auto_tick(self) -> None:
        if self.isVisible() and self.auto_box.isChecked():
            self.refresh()

    def _on_alerts_toggled(self, _checked: bool = False) -> None:
        if self.isVisible():
            self.refresh()

    def _sync_camera_filter(self) -> None:
        cameras = [
            (camera.id, camera.name) for camera in self.context.config.cameras
        ]
        if cameras == self._camera_signature:
            return
        previous = self.camera_combo.currentData()
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem("All cameras", "")
        for camera_id, name in cameras:
            self.camera_combo.addItem(name, camera_id)
        index = self.camera_combo.findData(previous) if previous else -1
        self.camera_combo.setCurrentIndex(index if index >= 0 else 0)
        self.camera_combo.blockSignals(False)
        self._camera_signature = cameras

    def _alert_person_ids(self):
        people_meta = getattr(self.context, "people_meta", {}) or {}
        ids = []
        for person_id, meta in people_meta.items():
            role = str(meta.get("role") or "").strip().lower()
            if (
                bool(meta.get("watchlist"))
                or bool(meta.get("role_alert"))
                or role == "blocked"
            ):
                try:
                    ids.append(int(person_id))
                except (TypeError, ValueError):
                    continue
        return sorted(ids)

    def _is_alert(self, row) -> bool:
        event_type = row.get("type")
        if event_type in (EventType.STRANGER, EventType.UNCERTAIN_FACE):
            return True
        if event_type == EventType.KNOWN_FACE and row.get("person_id") is not None:
            try:
                person_id = int(row["person_id"])
            except (TypeError, ValueError):
                return False
            return person_id in self._alert_person_ids()
        return False

    def refresh_from_button(self) -> None:
        count = self.refresh()
        if count is None:
            return
        if count:
            self.report_action("Loaded %d event(s)." % count)
        else:
            self.report_action("No events match the current filters.")

    def refresh(self) -> Optional[int]:
        self._sync_camera_filter()
        camera_id = self.camera_combo.currentData() or None
        event_type = self.type_combo.currentData() or None
        limit = int(self.limit_spin.value())
        since_seconds = self.since_combo.currentData()
        since = time.time() - float(since_seconds) if since_seconds else None
        previous_id = None
        current_row = self.table.currentRow()
        if 0 <= current_row < len(self._rows):
            previous_id = self._rows[current_row].get("id")
        alerts_only = self.alerts_box.isChecked()
        base_kwargs = {
            "limit": limit,
            "camera_id": camera_id,
            "event_type": event_type,
        }
        kwargs = dict(base_kwargs)
        if alerts_only:
            kwargs["alerts_only"] = True
            kwargs["alert_person_ids"] = self._alert_person_ids()
        try:
            if since is not None:
                try:
                    rows = self.context.reader.events(since=since, **kwargs)
                except TypeError:
                    try:
                        rows = self.context.reader.events(**kwargs)
                    except TypeError:
                        if not alerts_only:
                            raise
                        rows = self.context.reader.events(
                            since=since, **base_kwargs
                        )
                        rows = [row for row in rows if self._is_alert(row)]
            else:
                try:
                    rows = self.context.reader.events(**kwargs)
                except TypeError:
                    if not alerts_only:
                        raise
                    rows = self.context.reader.events(**base_kwargs)
                    rows = [row for row in rows if self._is_alert(row)]
        except Exception as err:
            self.show_error("Could not read events: %s" % err)
            return None
        self._rows = rows
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        mono = QFont("Cascadia Mono", 9)
        colors = palette(self.scheme)
        for row_index, row in enumerate(rows):
            values = [
                self._format_time(row.get("ts_start")),
                row.get("camera_id") or "",
                TYPE_LABELS.get(row.get("type"), row.get("type") or ""),
                self._person_label(row),
                self._score(row.get("score")),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setFont(mono)
                    stranger = row.get("type") == EventType.STRANGER
                    item.setData(STRANGER_ROLE, bool(stranger))
                elif column == 2:
                    if row.get("type") == EventType.KNOWN_FACE:
                        item.setForeground(QColor(colors["accent"]))
                    elif row.get("type") == EventType.UNCERTAIN_FACE:
                        item.setForeground(QColor(colors["muted"]))
                elif column == 3 and row.get("person_id") is not None:
                    meta = (
                        getattr(self.context, "people_meta", {}) or {}
                    ).get(int(row["person_id"])) or {}
                    item.setIcon(
                        avatar_icon(
                            meta.get("avatar_path"),
                            self._person_label(row),
                            size=22,
                            scheme=self.scheme,
                        )
                    )
                self.table.setItem(row_index, column, item)
        select_row = -1
        if previous_id is not None:
            for index, row in enumerate(rows):
                if row.get("id") == previous_id:
                    select_row = index
                    break
        if select_row >= 0:
            self.table.setCurrentCell(select_row, 0)
            self.table.selectRow(select_row)
        self.table.blockSignals(False)
        self._render_gallery(rows)
        self._update_summary(rows)
        if not rows:
            self.detail.clear()
            self._clear_preview()
            self.show_empty()
        else:
            self.show_content()
            if select_row >= 0:
                self._on_selection()
            else:
                self.detail.clear()
                self._clear_preview()
        return len(rows)

    def _render_gallery(self, rows) -> None:
        while self.gallery_grid.count():
            item = self.gallery_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.gallery_cards = []
        if not rows:
            return
        # Bound card creation so a 200-row refresh every 3 s stays cheap.
        visible_rows = rows[:60]
        columns = 3
        for index, row in enumerate(visible_rows):
            card = EventCard()
            card.setAccessibleName(
                "%s at %s"
                % (
                    TYPE_LABELS.get(row.get("type"), row.get("type") or "event"),
                    self._format_time(row.get("ts_start")),
                )
            )
            layout = QVBoxLayout(card)
            layout.setContentsMargins(8, 8, 8, 8)
            layout.setSpacing(7)

            preview = QLabel("No snapshot")
            preview.setObjectName("SnapshotPreview")
            preview.setAlignment(Qt.AlignCenter)
            preview.setFixedHeight(132)
            preview.setWordWrap(True)
            snapshot = self._snapshot_for(row)
            if snapshot and Path(snapshot).is_file():
                pixmap = QPixmap(snapshot)
                if not pixmap.isNull():
                    preview.setText("")
                    preview.setPixmap(
                        pixmap.scaled(
                            360,
                            132,
                            Qt.KeepAspectRatioByExpanding,
                            Qt.SmoothTransformation,
                        )
                    )
            else:
                preview.setText((row.get("camera_id") or "camera").title())
            layout.addWidget(preview)

            footer = QHBoxLayout()
            footer.setSpacing(6)
            type_text = TYPE_LABELS.get(
                row.get("type"), row.get("type") or "event"
            )
            type_pill = QLabel(type_text)
            type_pill.setObjectName("CardChip")
            time_pill = QLabel(self._format_short_time(row.get("ts_start")))
            time_pill.setObjectName("CardChip")
            footer.addWidget(type_pill)
            footer.addStretch(1)
            footer.addWidget(time_pill)
            layout.addLayout(footer)

            title = QLabel(
                " · ".join(
                    part
                    for part in (
                        row.get("camera_id") or "",
                        self._person_label(row),
                    )
                    if part
                )
                or "Event"
            )
            title.setObjectName("CardTitle")
            layout.addWidget(title)
            card.clicked.connect(
                lambda row_index=index: self._select_gallery_row(row_index)
            )
            self.gallery_grid.addWidget(card, index // columns, index % columns)
            self.gallery_cards.append(card)
        for column in range(columns):
            self.gallery_grid.setColumnStretch(column, 1)

    def _select_gallery_row(self, index: int) -> None:
        if index < 0 or index >= self.table.rowCount():
            return
        self.table.selectRow(index)
        self.table.setCurrentCell(index, 0)
        self._on_selection()

    def _highlight_gallery(self, selected: int) -> None:
        for index, card in enumerate(self.gallery_cards):
            if bool(card.property("selected")) != (index == selected):
                card.setProperty("selected", index == selected)
                card.style().unpolish(card)
                card.style().polish(card)

    @staticmethod
    def _format_short_time(value) -> str:
        if not value:
            return "--:--"
        try:
            return time.strftime("%H:%M", time.localtime(float(value)))
        except (TypeError, ValueError, OSError):
            return str(value)

    def _update_summary(self, rows) -> None:
        strangers = sum(1 for row in rows if row.get("type") == EventType.STRANGER)
        known = sum(1 for row in rows if row.get("type") == EventType.KNOWN_FACE)
        alerts = sum(1 for row in rows if self._is_alert(row))
        motion = sum(1 for row in rows if row.get("type") == EventType.MOTION)
        detections = sum(
            1
            for row in rows
            if row.get("type")
            in (
                EventType.STRANGER,
                EventType.KNOWN_FACE,
                EventType.UNCERTAIN_FACE,
            )
        )
        self.metric_alerts.setText("Alerts · %d" % alerts)
        self.metric_detections.setText("Detections · %d" % detections)
        self.metric_motion.setText("Motion · %d" % motion)
        self.summary_label.setText(
            "%d events · %d known · %d stranger" % (len(rows), known, strangers)
        )

    def _on_double_click(self, _row: int, _column: int) -> None:
        self.open_snapshot()

    def _on_selection(self) -> None:
        selected = self.table.currentRow()
        self._highlight_gallery(selected)
        if selected < 0 or selected >= len(self._rows):
            self.detail.clear()
            self._clear_preview()
            return
        row = self._rows[selected]
        event_type = row.get("type")
        lines = [
            "Camera: %s" % (row.get("camera_id") or ""),
            "Type: %s" % TYPE_LABELS.get(event_type, event_type or ""),
            "Started: %s" % self._format_time(row.get("ts_start")),
            "Ended: %s" % self._format_time(row.get("ts_end")),
            "Zone: %s" % (row.get("zone") or "—"),
            "Person: %s" % (self._person_label(row) or "—"),
            "Unknown cluster: %s" % (row.get("unknown_cluster_id") or "none"),
            "Score: %s" % (self._score(row.get("score")) or "—"),
        ]
        person_id = row.get("person_id")
        if person_id is not None:
            meta = getattr(self.context, "people_meta", {}).get(int(person_id)) or {}
            alias = (meta.get("alias") or "").strip()
            role = (
                meta.get("role_label") or meta.get("role") or ""
            ).strip()
            if alias:
                lines.append("Alias: %s" % alias)
            if role:
                lines.append("Role: %s" % role)
        snapshot_path = self._snapshot_for(row)
        if snapshot_path:
            lines.append("Snapshot: %s" % snapshot_path)
        self.detail.setPlainText("\n".join(lines))
        self._show_snapshot(snapshot_path)

    def _snapshot_for(self, row) -> Optional[str]:
        snapshot_id = row.get("snapshot_id")
        if snapshot_id is None:
            return None
        reader = self.context.reader
        getter = getattr(reader, "snapshot", None)
        snap = None
        if callable(getter):
            try:
                snap = getter(int(snapshot_id))
            except Exception:
                snap = None
        if snap is None:
            lister = getattr(reader, "snapshots", None)
            if callable(lister):
                try:
                    for item in lister(limit=500):
                        if int(item.get("id", -1)) == int(snapshot_id):
                            snap = item
                            break
                except Exception:
                    snap = None
        if snap is None:
            return None
        path = snap.get("path")
        return str(path) if path else None

    def _clear_preview(self) -> None:
        self._snapshot_path = None
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("No snapshot")
        self.snapshot_path_label.setText("")
        self.open_button.setEnabled(False)

    def _show_snapshot(self, path: Optional[str]) -> None:
        self._snapshot_path = path if path and Path(path).is_file() else None
        if self._snapshot_path is None:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText(
                "Snapshot file missing" if path else "No snapshot"
            )
            self.snapshot_path_label.setText(Path(path).name if path else "")
            self.open_button.setEnabled(False)
            return
        pixmap = QPixmap(self._snapshot_path)
        if pixmap.isNull():
            self.preview_label.setText("Snapshot unreadable")
            self.open_button.setEnabled(False)
            return
        self.preview_label.setText("")
        self.preview_label.setPixmap(
            pixmap.scaled(
                self.preview_label.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )
        self.snapshot_path_label.setText(Path(self._snapshot_path).name)
        self.open_button.setEnabled(True)

    def open_snapshot(self) -> None:
        if not self._snapshot_path:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._snapshot_path))

    def export_csv(self) -> None:
        if not self._rows:
            self.report_action("There are no events to export.")
            return
        filename, _filter = QFileDialog.getSaveFileName(
            self, "Export events", "events.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        try:
            with open(filename, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "id",
                        "time",
                        "camera",
                        "type",
                        "person",
                        "score",
                        "zone",
                        "unknown_cluster",
                    ]
                )
                for row in self._rows:
                    writer.writerow(
                        [
                            row.get("id"),
                            csv_cell(self._format_time(row.get("ts_start"))),
                            csv_cell(row.get("camera_id") or ""),
                            csv_cell(
                                TYPE_LABELS.get(
                                    row.get("type"), row.get("type") or ""
                                )
                            ),
                            csv_cell(self._person_label(row)),
                            self._score(row.get("score")),
                            csv_cell(row.get("zone") or ""),
                            csv_cell(row.get("unknown_cluster_id") or ""),
                        ]
                    )
        except Exception as err:
            self.report_action("Could not export events: %s" % err, "error")
            return
        self.report_action("Exported %d event(s) to %s." % (len(self._rows), filename))

    @staticmethod
    def _format_time(value) -> str:
        if not value:
            return ""
        try:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(value)))
        except (TypeError, ValueError, OSError):
            return str(value)

    def _person_label(self, row) -> str:
        person_id = row.get("person_id")
        if person_id is not None:
            names = getattr(self.context, "names", {}) or {}
            return names.get(int(person_id), "#%d" % int(person_id))
        event_type = row.get("type")
        if event_type == EventType.STRANGER:
            cluster_id = row.get("unknown_cluster_id")
            return "Unknown #%s" % cluster_id if cluster_id else "Unknown"
        if event_type == EventType.UNCERTAIN_FACE:
            return "Uncertain"
        return ""

    @staticmethod
    def _score(value) -> str:
        if value is None:
            return ""
        try:
            return "%.3f" % float(value)
        except (TypeError, ValueError):
            return str(value)
