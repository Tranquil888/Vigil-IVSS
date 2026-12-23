"""Role manager dialog: built-ins plus operator-defined roles."""

from __future__ import annotations

from html import escape
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class RoleManagerDialog(QDialog):
    def __init__(
        self,
        role_store,
        on_changed: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.role_store = role_store
        self.on_changed = on_changed
        self._current_slug: Optional[str] = None
        self.mode = "view"

        self.setWindowTitle("Manage roles")
        self.setModal(True)
        self.resize(640, 420)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        title = QLabel("Roles")
        title.setObjectName("PageTitle")
        outer.addWidget(title)
        description = QLabel(
            "Built-in roles stay fixed. Add site roles, then choose whether "
            "sightings of people in a role raise an alert."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        outer.addWidget(description)

        body = QHBoxLayout()
        body.setSpacing(12)

        self.list_widget = QListWidget()
        self.list_widget.setMinimumWidth(250)
        self.list_widget.setAccessibleName("Roles")
        self.list_widget.currentItemChanged.connect(self._on_selected)
        body.addWidget(self.list_widget, 1)

        editor = QWidget()
        editor.setObjectName("Panel")
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(12, 12, 12, 12)
        editor_layout.setSpacing(6)

        editor_layout.addWidget(QLabel("Role label"))
        self.label_edit = QLineEdit()
        self.label_edit.setAccessibleName("Role label")
        self.label_edit.setPlaceholderText("For example: Night Escort")
        editor_layout.addWidget(self.label_edit)

        editor_layout.addWidget(QLabel("Role id"))
        self.slug_edit = QLineEdit()
        self.slug_edit.setAccessibleName("Role id")
        self.slug_edit.setPlaceholderText("Generated from the label when blank")
        editor_layout.addWidget(self.slug_edit)

        self.alert_box = QCheckBox("Alert on sighting")
        self.alert_box.setToolTip(
            "Treat sightings as alerts, like watchlist or blocked people."
        )
        self.alert_box.setAccessibleName("Alert on sighting")
        editor_layout.addWidget(self.alert_box)

        self.hint_label = QLabel("")
        self.hint_label.setObjectName("Muted")
        self.hint_label.setWordWrap(True)
        self.hint_label.setTextFormat(Qt.PlainText)
        editor_layout.addWidget(self.hint_label)

        self.feedback = QLabel("")
        self.feedback.setObjectName("FeedbackInfo")
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setVisible(False)
        self.feedback.setAccessibleName("Role action status")
        editor_layout.addWidget(self.feedback)

        editor_buttons = QHBoxLayout()
        editor_buttons.setSpacing(6)
        self.new_button = QPushButton("New role")
        self.new_button.clicked.connect(self.new_role)
        self.add_button = QPushButton("Add role")
        self.add_button.setObjectName("Primary")
        self.add_button.clicked.connect(self.add_role)
        self.save_button = QPushButton("Save role")
        self.save_button.clicked.connect(self.save_role)
        self.delete_button = QPushButton("Delete role")
        self.delete_button.setObjectName("Danger")
        self.delete_button.clicked.connect(self.delete_role)
        editor_buttons.addWidget(self.new_button)
        editor_buttons.addWidget(self.add_button)
        editor_buttons.addWidget(self.save_button)
        editor_buttons.addWidget(self.delete_button)
        editor_buttons.addStretch(1)
        editor_layout.addLayout(editor_buttons)
        editor_layout.addStretch(1)

        body.addWidget(editor, 2)
        outer.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        outer.addLayout(footer)

        self.refresh()

    # -- list and editor state -----------------------------------------

    def selected_slug(self) -> Optional[str]:
        return self._current_slug

    def refresh(self, select: Optional[str] = None) -> None:
        target = select if select is not None else self._current_slug
        try:
            roles = self.role_store.list()
        except Exception as err:
            roles = []
            self._report(False, "Could not read roles: %s" % err)
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        row_to_select = -1
        for index, role in enumerate(roles):
            label = role["label"]
            suffix = " · alerts" if role.get("alert") else ""
            item = QListWidgetItem(
                "%s (%s)%s" % (label, role["slug"], suffix)
            )
            item.setData(Qt.UserRole, role["slug"])
            origin = "Built-in role" if role.get("builtin") else "Custom role"
            item.setToolTip("%s — %s%s" % (label, origin, suffix))
            self.list_widget.addItem(item)
            if role["slug"] == target:
                row_to_select = index
        if row_to_select < 0 and self.list_widget.count():
            row_to_select = 0
        self.list_widget.blockSignals(False)
        self.list_widget.blockSignals(True)
        try:
            if row_to_select >= 0:
                self.list_widget.setCurrentRow(row_to_select)
        finally:
            self.list_widget.blockSignals(False)
        if row_to_select >= 0:
            item = self.list_widget.item(row_to_select)
            self._current_slug = str(item.data(Qt.UserRole))
            self.mode = "edit"
        else:
            self._current_slug = None
            self.mode = "view"
        self._sync_editor()

    def _on_selected(self, current=None, _previous=None) -> None:
        if current is None:
            self._current_slug = None
            self.mode = "view"
        else:
            self._current_slug = str(current.data(Qt.UserRole))
            self.mode = "edit"
        self.feedback.setVisible(False)
        self._sync_editor()

    def _sync_editor(self) -> None:
        slug = self._current_slug
        try:
            role = self.role_store.get(slug) if slug else None
        except Exception as err:
            role = None
            self._report(False, "Could not read the role: %s" % err)
        if role is None:
            self.label_edit.clear()
            self.slug_edit.clear()
            self.alert_box.setChecked(False)
            self._set_editable(False, False, False)
            self._set_actions(add=False, save=False, delete=False)
            self.hint_label.setText(
                "Select a role, or choose New role to add a custom one."
            )
            return
        self.label_edit.setText(role["label"])
        self.slug_edit.setText(role["slug"])
        self.alert_box.setChecked(bool(role.get("alert")))
        if role.get("builtin"):
            self._set_editable(False, False, False)
            self._set_actions(add=False, save=False, delete=False)
            self.hint_label.setText(
                "Built-in role. It cannot be renamed or removed."
            )
        else:
            self._set_editable(True, False, True)
            self._set_actions(add=False, save=True, delete=True)
            self.hint_label.setText(
                "Custom role. Changes apply to every person assigned to it."
            )

    def _set_editable(self, label: bool, slug: bool, alert: bool) -> None:
        self.label_edit.setEnabled(label)
        self.slug_edit.setEnabled(slug)
        self.alert_box.setEnabled(alert)

    def _set_actions(self, add: bool, save: bool, delete: bool) -> None:
        self.add_button.setEnabled(add)
        self.save_button.setEnabled(save)
        self.delete_button.setEnabled(delete)
        self.new_button.setEnabled(True)

    def new_role(self) -> None:
        self.list_widget.blockSignals(True)
        self.list_widget.setCurrentItem(None)
        self.list_widget.clearSelection()
        self.list_widget.blockSignals(False)
        self._current_slug = None
        self.mode = "new"
        self.label_edit.clear()
        self.slug_edit.clear()
        self.alert_box.setChecked(False)
        self._set_editable(True, True, True)
        self._set_actions(add=True, save=False, delete=False)
        self.hint_label.setText(
            "New custom role. Leave the id blank to generate it from the "
            "label. Select an existing role to cancel."
        )
        self.feedback.setVisible(False)
        self.label_edit.setFocus()

    # -- actions -------------------------------------------------------

    def _report(self, ok: bool, message: str) -> None:
        self.feedback.setObjectName("FeedbackInfo" if ok else "FeedbackError")
        self.feedback.style().unpolish(self.feedback)
        self.feedback.style().polish(self.feedback)
        self.feedback.setText(message)
        self.feedback.setVisible(True)

    def _notify_changed(self) -> None:
        if callable(self.on_changed):
            try:
                self.on_changed()
            except Exception:
                pass

    def add_role(self) -> bool:
        slug = self.slug_edit.text().strip() or None
        try:
            role = self.role_store.add(
                self.label_edit.text(),
                slug=slug,
                alert=self.alert_box.isChecked(),
            )
        except Exception as err:
            self._report(False, "Could not add the role: %s" % err)
            return False
        self.mode = "edit"
        self._current_slug = role["slug"]
        self._report(True, "Added role %s." % role["label"])
        self.refresh(select=role["slug"])
        self._notify_changed()
        return True

    def save_role(self) -> bool:
        slug = self._current_slug
        if not slug:
            self._report(False, "Select a custom role before saving.")
            return False
        try:
            role = self.role_store.update(
                slug,
                label=self.label_edit.text(),
                alert=self.alert_box.isChecked(),
            )
        except Exception as err:
            self._report(False, "Could not save the role: %s" % err)
            return False
        self._current_slug = role["slug"]
        self._report(True, "Saved role %s." % role["label"])
        self.refresh(select=role["slug"])
        self._notify_changed()
        return True

    def delete_role(self) -> bool:
        slug = self._current_slug
        if not slug:
            return False
        role = self.role_store.get(slug)
        if role is None:
            self._report(False, "That role no longer exists.")
            return False
        if role.get("builtin"):
            self._report(False, "Built-in roles cannot be removed.")
            return False
        answer = QMessageBox.question(
            self,
            "Delete role",
            "Delete role %s? Any person assigned to it will be moved to "
            "Resident." % escape(str(role["label"])),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        try:
            result = self.role_store.delete(slug)
        except Exception as err:
            self._report(False, "Could not delete the role: %s" % err)
            return False
        reassigned = int(result.get("reassigned", 0)) if isinstance(result, dict) else 0
        message = "Deleted role %s." % role["label"]
        if reassigned:
            message += " %d person(s) moved to Resident." % reassigned
        self._current_slug = None
        self._report(True, message)
        self.refresh()
        self._notify_changed()
        return True
