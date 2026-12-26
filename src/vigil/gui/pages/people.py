"""People page: names, metadata, face avatars, photo import, and a gallery rebuild."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...storage.roles import DEFAULT_ROLES
from ..theme import palette
from ..widgets.avatar import avatar_icon, avatar_pixmap
from ..widgets.roles import RoleManagerDialog
from .base import Page

class PeoplePage(Page):
    def __init__(self, context, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            "People",
            "No people yet",
            "Add a person, then import one or more clear photos of their face.",
            "Add person",
            parent,
        )
        self.context = context
        self.store = getattr(context, "people_store", None)
        self._role_store = getattr(context, "roles", None)
        self.scheme = "dark"
        self._selected_id: Optional[int] = None

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(4)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter people")
        self.search_edit.setAccessibleName("Filter people")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        left_layout.addWidget(self.search_edit)
        self.list_widget = QListWidget()
        self.list_widget.setMinimumWidth(240)
        self.list_widget.setIconSize(QSize(40, 40))
        self.list_widget.setSpacing(2)
        self.list_widget.currentItemChanged.connect(self._on_selected)
        left_layout.addWidget(self.list_widget, 1)
        add_button = QPushButton("Add person")
        add_button.clicked.connect(self.add_person)
        left_layout.addWidget(add_button)
        splitter.addWidget(left)

        editor = QWidget()
        editor.setObjectName("Panel")
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(16, 16, 16, 16)
        editor_layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(12)
        self.avatar_label = QLabel()
        self.avatar_label.setFixedSize(104, 104)
        self.avatar_label.setAlignment(Qt.AlignCenter)
        self.avatar_label.setAccessibleName("Person avatar")
        header.addWidget(self.avatar_label, 0, Qt.AlignTop)

        identity = QVBoxLayout()
        identity.setSpacing(4)
        identity.addWidget(QLabel("Name"))
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("Name")
        identity.addWidget(self.name_edit)
        identity.addWidget(QLabel("Alias"))
        self.alias_edit = QLineEdit()
        self.alias_edit.setAccessibleName("Alias")
        self.alias_edit.setPlaceholderText("Optional nickname or old name")
        identity.addWidget(self.alias_edit)
        identity.addWidget(QLabel("Role"))
        role_row = QHBoxLayout()
        role_row.setSpacing(6)
        self.role_combo = QComboBox()
        self.role_combo.setAccessibleName("Role")
        self.role_combo.currentIndexChanged.connect(self._update_role_hint)
        role_row.addWidget(self.role_combo, 1)
        self.manage_roles_button = QPushButton("Manage roles...")
        self.manage_roles_button.setToolTip(
            "Add custom roles or change whether a role alerts on sighting"
        )
        self.manage_roles_button.setAccessibleName("Manage roles")
        self.manage_roles_button.clicked.connect(self.manage_roles)
        role_row.addWidget(self.manage_roles_button)
        identity.addLayout(role_row)
        self.role_hint = QLabel("")
        self.role_hint.setObjectName("Muted")
        self.role_hint.setWordWrap(True)
        identity.addWidget(self.role_hint)
        self._reload_roles()
        header.addLayout(identity, 1)
        editor_layout.addLayout(header)

        editor_layout.addWidget(QLabel("Notes"))
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setAccessibleName("Notes")
        self.notes_edit.setPlaceholderText("Optional notes about this person")
        self.notes_edit.setFixedHeight(64)
        editor_layout.addWidget(self.notes_edit)

        flags = QHBoxLayout()
        flags.setSpacing(14)
        self.enabled_box = QCheckBox("Include in matching")
        self.enabled_box.setChecked(True)
        self.enabled_box.setAccessibleName("Include in matching")
        self.notify_box = QCheckBox("Notify on sighting")
        self.notify_box.setChecked(True)
        self.notify_box.setAccessibleName("Notify on sighting")
        self.watchlist_box = QCheckBox("Watchlist alert")
        self.watchlist_box.setAccessibleName("Watchlist alert")
        flags.addWidget(self.enabled_box)
        flags.addWidget(self.notify_box)
        flags.addWidget(self.watchlist_box)
        flags.addStretch(1)
        editor_layout.addLayout(flags)

        threshold_row = QHBoxLayout()
        threshold_row.setSpacing(8)
        threshold_label = QLabel("Threshold override")
        threshold_label.setFixedWidth(140)
        threshold_row.addWidget(threshold_label)
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setAccessibleName("Threshold override")
        self.threshold_spin.setMinimumWidth(200)
        self.threshold_spin.setDecimals(3)
        self.threshold_spin.setRange(0.0, 2.0)
        self.threshold_spin.setSingleStep(0.01)
        self.threshold_spin.setSpecialValueText("Use global threshold")
        threshold_row.addWidget(self.threshold_spin)
        threshold_hint = QLabel("0 uses the global known threshold")
        threshold_hint.setObjectName("Muted")
        threshold_row.addWidget(threshold_hint)
        threshold_row.addStretch(1)
        editor_layout.addLayout(threshold_row)

        photos_header = QHBoxLayout()
        self.photos_label = QLabel("No photos yet")
        self.photos_label.setObjectName("Muted")
        photos_header.addWidget(self.photos_label)
        photos_header.addStretch(1)
        editor_layout.addLayout(photos_header)

        self.photos_list = QListWidget()
        self.photos_list.setViewMode(QListView.IconMode)
        self.photos_list.setIconSize(QSize(64, 64))
        self.photos_list.setGridSize(QSize(78, 78))
        self.photos_list.setResizeMode(QListView.Adjust)
        self.photos_list.setMovement(QListView.Static)
        self.photos_list.setSelectionMode(QListWidget.NoSelection)
        self.photos_list.setFixedHeight(88)
        self.photos_list.setAccessibleName("Imported face photos")
        editor_layout.addWidget(self.photos_list)

        editor_layout.addStretch(1)

        buttons = QHBoxLayout()
        self.import_button = QPushButton("Import photos")
        self.import_button.clicked.connect(self.import_photo)
        self.rebuild_button = QPushButton("Rebuild embeddings")
        self.rebuild_button.clicked.connect(self.rebuild_gallery)
        self.delete_button = QPushButton("Delete person")
        self.delete_button.setObjectName("Danger")
        self.delete_button.clicked.connect(self.delete_person)
        self.save_button = QPushButton("Save person")
        self.save_button.setObjectName("Primary")
        self.save_button.clicked.connect(self.save_person)
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.rebuild_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        buttons.addWidget(self.save_button)
        editor_layout.addLayout(buttons)
        splitter.addWidget(editor)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([300, 700])

        self.body_layout.addWidget(splitter, 1)
        self.view.set_retry(self.refresh)
        self.view.empty.action_clicked.connect(self.add_person)
        self._refresh_avatar(None, "")
        self.refresh()

    # -- list -----------------------------------------------------------

    def set_scheme(self, scheme: str) -> None:
        self.scheme = scheme
        self.refresh()

    def refresh(self) -> None:
        try:
            people = self.context.reader.people()
        except Exception as err:
            self.show_error("Could not read people: %s" % err)
            return
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for person in people:
            name = person.get("name") or ""
            item = QListWidgetItem(name)
            person_id = int(person["id"])
            item.setData(Qt.UserRole, person_id)
            item.setIcon(
                avatar_icon(
                    person.get("avatar_path"),
                    name,
                    size=40,
                    scheme=self.scheme,
                )
            )
            tooltip = name
            alias = (person.get("alias") or "").strip()
            if alias:
                tooltip += " (%s)" % alias
            role = person.get("role") or "resident"
            role_label = self._role_info(role).get("label") or role
            tooltip += "\nRole: %s" % role_label
            if not bool(person.get("enabled", 1)):
                tooltip += "\nDisabled"
                item.setForeground(QColor(palette(self.scheme)["muted"]))
            item.setToolTip(tooltip)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)
        if not people:
            self.show_empty()
            self._set_editor_enabled(False)
            return
        self.show_content()
        self._set_editor_enabled(True)
        self._apply_filter(self.search_edit.text())
        self._select(self._selected_id)

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        try:
            people = {
                int(row["id"]): row for row in self.context.reader.people()
            }
        except Exception:
            people = {}
        visible_selected = False
        first_visible = None
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            person_id = int(item.data(Qt.UserRole))
            row = people.get(person_id, {})
            haystack = " ".join(
                str(row.get(key) or "")
                for key in ("name", "alias", "role", "notes")
            ).lower()
            matches = not needle or needle in haystack
            item.setHidden(not matches)
            if matches:
                if first_visible is None:
                    first_visible = item
                if person_id == self._selected_id:
                    visible_selected = True
        if self._selected_id is not None and visible_selected:
            self._select(self._selected_id)
        elif first_visible is not None:
            self.list_widget.blockSignals(True)
            self.list_widget.setCurrentItem(first_visible)
            self.list_widget.blockSignals(False)
            self._on_selected(first_visible)
        elif self.list_widget.count():
            self.list_widget.blockSignals(True)
            self.list_widget.setCurrentItem(None)
            self.list_widget.blockSignals(False)
            self._selected_id = None
            self._set_editor_enabled(False)

    def _set_editor_enabled(self, enabled: bool) -> None:
        for widget in (
            self.name_edit,
            self.alias_edit,
            self.role_combo,
            self.notes_edit,
            self.enabled_box,
            self.notify_box,
            self.watchlist_box,
            self.threshold_spin,
            self.import_button,
            self.rebuild_button,
            self.delete_button,
            self.save_button,
        ):
            widget.setEnabled(enabled)

    def _role_choices(self):
        try:
            lister = getattr(self._role_store, "list", None)
            if callable(lister):
                roles = list(lister())
                if roles:
                    return roles
        except Exception:
            pass
        return [dict(item) for item in DEFAULT_ROLES]

    def _role_info(self, slug: Optional[str]) -> dict:
        try:
            getter = getattr(self._role_store, "get", None)
            if callable(getter) and slug:
                found = getter(slug)
                if found:
                    return dict(found)
        except Exception:
            pass
        for role in self._role_choices():
            if role.get("slug") == slug:
                return dict(role)
        return {"slug": slug or "resident", "label": slug or "resident", "alert": False}

    def _reload_roles(self, keep: Optional[str] = None) -> None:
        current = keep if keep is not None else self.role_combo.currentData()
        self.role_combo.blockSignals(True)
        self.role_combo.clear()
        for role in self._role_choices():
            slug = role.get("slug")
            label = role.get("label") or slug or ""
            self.role_combo.addItem(label, slug)
            index = self.role_combo.count() - 1
            tip = "Role id: %s" % slug
            if role.get("alert"):
                tip += " — sightings raise an alert"
            if role.get("builtin"):
                tip += " (built-in)"
            self.role_combo.setItemData(index, tip, Qt.ToolTipRole)
        if current and self.role_combo.findData(current) < 0:
            self.role_combo.addItem("%s (unknown role)" % current, current)
        if current:
            index = self.role_combo.findData(current)
            if index >= 0:
                self.role_combo.setCurrentIndex(index)
        if self.role_combo.currentIndex() < 0 and self.role_combo.count():
            self.role_combo.setCurrentIndex(0)
        self.role_combo.blockSignals(False)
        self._update_role_hint()

    def _update_role_hint(self, _index: int = -1) -> None:
        slug = self.role_combo.currentData()
        known = any(
            role.get("slug") == slug for role in self._role_choices()
        )
        if not known:
            self.role_hint.setText(
                "Unknown role: choose a valid role before saving."
            )
            return
        role = self._role_info(slug)
        if role.get("alert"):
            self.role_hint.setText("Role alert: sightings raise an alert.")
        else:
            self.role_hint.setText(
                "Standard role: sightings log without a role alert."
            )

    def _on_roles_changed(self) -> None:
        refresh = getattr(self.context, "refresh_people_state", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass
        self._reload_roles()
        self.refresh()
        self.report_action("Roles updated.")

    def manage_roles(self) -> None:
        if self._role_store is None or not hasattr(self._role_store, "list"):
            self._report(False, "Role management is not available.")
            return
        try:
            dialog = RoleManagerDialog(
                self._role_store,
                on_changed=self._on_roles_changed,
                parent=self.window() or self,
            )
            dialog.exec()
        except Exception as err:
            self._report(False, "Could not open role management: %s" % err)
            return
        self._reload_roles()
        self.refresh()

    def _images_for(self, person_id: int):
        try:
            if self.store is not None and hasattr(self.store, "images"):
                return list(self.store.images(person_id) or [])
        except Exception:
            pass
        try:
            images = getattr(self.context.reader, "person_images", None)
            if callable(images):
                return list(images(person_id) or [])
        except Exception:
            pass
        return []

    def _refresh_avatar(self, path: Optional[str], name: str) -> None:
        self.avatar_label.setPixmap(
            avatar_pixmap(path, name, size=104, scheme=self.scheme)
        )

    def _on_selected(self, current: Optional[QListWidgetItem], _previous=None) -> None:
        if current is None:
            self._selected_id = None
            return
        person_id = int(current.data(Qt.UserRole))
        self._selected_id = person_id
        try:
            people = {int(row["id"]): row for row in self.context.reader.people()}
        except Exception as err:
            self._report(False, "Could not read the person: %s" % err)
            return
        person = people.get(person_id)
        if person is None:
            return
        name = person.get("name") or ""
        self.name_edit.setText(name)
        self.alias_edit.setText(person.get("alias") or "")
        self.notes_edit.setPlainText(person.get("notes") or "")
        self.enabled_box.setChecked(bool(person.get("enabled", 1)))
        self.notify_box.setChecked(bool(person.get("notify_enabled", 1)))
        self.watchlist_box.setChecked(bool(person.get("watchlist", 0)))
        role = person.get("role") or "resident"
        role_index = self.role_combo.findData(role)
        if role_index < 0:
            self.role_combo.blockSignals(True)
            self.role_combo.addItem("%s (unknown role)" % role, role)
            role_index = self.role_combo.count() - 1
            self.role_combo.blockSignals(False)
        self.role_combo.setCurrentIndex(role_index)
        self._update_role_hint()
        threshold = person.get("threshold_override")
        self.threshold_spin.setValue(float(threshold) if threshold is not None else 0.0)

        images = self._images_for(person_id)
        avatar_path = person.get("avatar_path")
        if not avatar_path and images:
            avatar_path = images[0].get("path")
        self._refresh_avatar(avatar_path, name)

        self.photos_label.setText(
            "No photos yet" if not images else "%d photo(s) on file" % len(images)
        )
        self.photos_list.clear()
        for row in images:
            path = row.get("path")
            if not path:
                continue
            item = QListWidgetItem(
                QIcon(avatar_pixmap(path, "", size=64, scheme=self.scheme)),
                "",
            )
            item.setToolTip(Path(str(path)).name)
            self.photos_list.addItem(item)

    def _select(self, person_id: Optional[int]) -> None:
        if person_id is None:
            for index in range(self.list_widget.count()):
                item = self.list_widget.item(index)
                if not item.isHidden():
                    self.list_widget.setCurrentRow(index)
                    return
            return
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if int(item.data(Qt.UserRole)) == person_id and not item.isHidden():
                self.list_widget.setCurrentRow(index)
                return
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if not item.isHidden():
                self.list_widget.setCurrentRow(index)
                return

    # -- actions --------------------------------------------------------

    def add_person(self) -> None:
        if self.store is None:
            self._report(False, "The people store is not available.")
            return
        try:
            person_id = self.store.add("New person")
        except Exception as err:
            self._report(False, "Could not add the person: %s" % err)
            return
        self._selected_id = person_id
        self._remember(person_id, "New person")
        self.refresh()
        self._report(True, "Added a new person. Give them a name and a photo.")

    def delete_person(self) -> None:
        if self.store is None or self._selected_id is None:
            return
        person_id = self._selected_id
        answer = QMessageBox.question(
            self,
            "Delete person",
            "Delete this person and every photo and embedding stored for them?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            delete = getattr(self.context, "delete_person", None)
            if callable(delete):
                delete(person_id)
            else:
                self.store.delete(person_id)
        except Exception as err:
            self._report(False, "Could not delete the person: %s" % err)
            return
        self._selected_id = None
        self._remember(person_id, None)
        self._rebuild()
        self.refresh()
        self._report(True, "Person deleted.")

    def _update_store(self, person_id: int, name: str, notes, enabled: bool, meta: dict) -> None:
        kwargs = {
            "alias": meta.get("alias"),
            "role": meta.get("role") or "resident",
            "notify_enabled": bool(meta.get("notify_enabled", True)),
            "watchlist": bool(meta.get("watchlist", False)),
            "threshold_override": meta.get("threshold_override"),
        }
        try:
            parameters = inspect.signature(self.store.update).parameters
        except (TypeError, ValueError):
            parameters = {}
        if "alias" in parameters:
            self.store.update(person_id, name, notes, enabled, **kwargs)
        else:
            self.store.update(person_id, name, notes, enabled)

    def save_person(self) -> None:
        if self.store is None or self._selected_id is None:
            return
        name = self.name_edit.text().strip()
        if not name:
            self._report(False, "A person needs a name.")
            return
        person_id = self._selected_id
        notes = self.notes_edit.toPlainText().strip() or None
        enabled = self.enabled_box.isChecked()
        threshold = float(self.threshold_spin.value())
        meta = {
            "alias": self.alias_edit.text().strip() or None,
            "role": self.role_combo.currentData() or "resident",
            "notify_enabled": self.notify_box.isChecked(),
            "watchlist": self.watchlist_box.isChecked(),
            "threshold_override": threshold if threshold > 0.0 else None,
            "enabled": enabled,
        }
        try:
            self._update_store(person_id, name, notes, enabled, meta)
        except Exception as err:
            self._report(False, "Could not save the person: %s" % err)
            return
        existing = {}
        try:
            existing = dict(self.context.people_meta.get(person_id, {}) or {})
        except Exception:
            pass
        existing.update(meta)
        existing.setdefault("avatar_path", None)
        self._remember(person_id, name, existing)
        rebuilt = self._rebuild()
        self.refresh()
        self._report(
            True,
            "Saved. The gallery was rebuilt from the database."
            if rebuilt
            else "Saved.",
        )

    def _remember(self, person_id: int, name, meta=None) -> None:
        remember = getattr(self.context, "remember_person", None)
        if callable(remember):
            try:
                if meta is None:
                    remember(person_id, name)
                else:
                    remember(person_id, name, meta)
            except TypeError:
                remember(person_id, name)

    def _rebuild(self) -> bool:
        rebuild = getattr(self.context, "rebuild_gallery", None)
        if not callable(rebuild):
            return True
        try:
            rebuild()
        except Exception as err:
            self._report(False, "The gallery was not rebuilt: %s" % err)
            return False
        return True

    def import_photo(self) -> None:
        if self._selected_id is None:
            self._report(False, "Select a person before importing a photo.")
            return
        paths, _filter = QFileDialog.getOpenFileNames(
            self,
            "Import face photos",
            "",
            "Images (*.jpg *.jpeg *.png *.bmp *.webp)",
        )
        if not paths:
            self._report(True, "No photos selected.")
            return
        action = getattr(self.context, "add_person_photo", None)
        if action is None:
            self._report(False, "Photo import needs a running app context.")
            return
        imported = 0
        skipped = 0
        problems = []
        for path in paths:
            name = Path(path).name
            try:
                ok, message = action(self._selected_id, Path(path))
            except Exception as err:
                problems.append("%s: %s" % (name, err))
                continue
            if not ok:
                problems.append("%s: %s" % (name, message))
            elif "already" in message.lower():
                skipped += 1
            else:
                imported += 1
        self.refresh()
        if not problems:
            message = "Imported %d photo(s)." % imported
            if skipped:
                message += " %d already on file." % skipped
            self._report(True, message)
            return
        if imported or skipped:
            self._report(
                False,
                "Imported %d photo(s), %d already on file. %d failed. %s"
                % (imported, skipped, len(problems), problems[0]),
            )
            return
        self._report(False, "No photos imported. %s" % problems[0])

    def rebuild_gallery(self) -> None:
        action = getattr(self.context, "rebuild_embeddings", None)
        if action is None:
            action = getattr(self.context, "rebuild_gallery", None)
        if action is None:
            self._report(False, "Gallery rebuild needs a running app context.")
            return
        try:
            result = action()
        except Exception as err:
            self._report(False, "Could not rebuild the gallery: %s" % err)
            return
        if isinstance(result, dict):
            if result.get("reason"):
                self._report(False, str(result["reason"]))
                self.refresh()
                return
            self._report(
                True,
                "Embedded %d new photo(s), %d already indexed, %d failed. "
                "Gallery has %d person(s)."
                % (
                    int(result.get("embedded", 0)),
                    int(result.get("already", 0)),
                    int(result.get("failed", 0)),
                    int(result.get("people", 0)),
                ),
            )
        else:
            self._report(True, "Gallery rebuilt from %d person(s)." % int(result))
        self.refresh()

    def _report(self, ok: bool, message: str) -> None:
        self.report_action(message, "info" if ok else "error")
