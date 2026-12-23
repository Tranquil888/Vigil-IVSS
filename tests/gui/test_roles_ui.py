from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from tests.gui.fakes import FakeContext, FakePeopleStore, FakeRoleStore
from vigil.config.models import CameraConfig, VigilConfig
from vigil.gui.pages.people import PeoplePage
from vigil.gui.shell import MainWindow
from vigil.gui.widgets.roles import RoleManagerDialog


def build_window(tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")]
    )
    context = FakeContext(config)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    window._quitting = True
    window.close()
    return window, context


def test_people_page_lists_custom_roles_and_saves_them(qapp, tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")]
    )
    context = FakeContext(config)
    context.roles.add("Night Escort", alert=True)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    try:
        page = window.people_page
        index = page.role_combo.findData("night-escort")
        assert index >= 0

        page.role_combo.setCurrentIndex(index)
        assert "alert" in page.role_hint.text().lower()
        page.save_person()

        assert page.store.rows()[0]["role"] == "night-escort"
        assert page.feedback.objectName() == "FeedbackInfo"
    finally:
        window._quitting = True
        window.close()


def test_people_page_refreshes_role_choices_after_management(qapp, tmp_path):
    window, context = build_window(tmp_path)
    try:
        page = window.people_page
        assert page.role_combo.findData("escort") < 0
        context.roles.add("Escort", alert=False)

        page._on_roles_changed()

        assert page.role_combo.findData("escort") >= 0
        assert page.manage_roles_button.text() == "Manage roles..."
        assert page.manage_roles_button.isEnabled()
    finally:
        window._quitting = True
        window.close()


def test_manage_roles_stays_enabled_when_no_person_matches(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    try:
        page = window.people_page
        page.search_edit.setText("no such person")
        assert not page.name_edit.isEnabled()
        assert page.manage_roles_button.isEnabled()
    finally:
        window._quitting = True
        window.close()


def test_people_page_does_not_overwrite_an_unknown_role(qapp, tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")]
    )
    context = FakeContext(config)
    context.people_store._rows[1]["role"] = "ghost"
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    try:
        page = window.people_page
        assert page.role_combo.currentData() == "ghost"
        assert "unknown role" in page.role_hint.text().lower()

        page.alias_edit.setText("Annie")
        page.save_person()

        assert context.people_store._rows[1]["role"] == "ghost"
        assert page.feedback.objectName() == "FeedbackError"
        assert "unknown role" in page.feedback.text().lower()
    finally:
        window._quitting = True
        window.close()


def test_role_dialog_renders_labels_as_plain_text(qapp):
    roles = FakeRoleStore()
    dialog = RoleManagerDialog(roles)
    try:
        dialog.new_role()
        dialog.label_edit.setText("<b>Bold</b>")
        dialog.slug_edit.setText("bold")
        assert dialog.add_role() is True
        assert "<b>Bold</b>" in dialog.feedback.text()
        assert dialog.feedback.textFormat() == Qt.PlainText
        assert dialog.hint_label.textFormat() == Qt.PlainText
    finally:
        dialog.close()


def test_role_dialog_adds_updates_and_deletes_custom_roles(qapp, monkeypatch):
    people = FakePeopleStore()
    roles = FakeRoleStore(people)
    people.roles = roles
    changed = []
    dialog = RoleManagerDialog(roles, on_changed=lambda: changed.append("changed"))
    try:
        assert dialog.list_widget.count() == 4
        dialog.list_widget.setCurrentRow(0)
        assert not dialog.save_button.isEnabled()
        assert not dialog.delete_button.isEnabled()
        assert not dialog.label_edit.isEnabled()

        dialog.new_role()
        dialog.label_edit.setText("Night Escort")
        dialog.slug_edit.setText("")
        dialog.alert_box.setChecked(True)
        assert dialog.add_role() is True

        added = roles.get("night-escort")
        assert added is not None
        assert added["label"] == "Night Escort"
        assert added["alert"] is True
        assert dialog.list_widget.count() == 5
        assert not dialog.feedback.isHidden()
        assert changed

        assert dialog.selected_slug() == "night-escort"
        assert dialog.slug_edit.isEnabled() is False
        dialog.label_edit.setText("Escort")
        dialog.alert_box.setChecked(False)
        assert dialog.save_role() is True
        assert roles.get("night-escort")["label"] == "Escort"
        assert roles.get("night-escort")["alert"] is False
        assert dialog.feedback.objectName() == "FeedbackInfo"

        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        assert dialog.delete_role() is True
        assert roles.get("night-escort") is None
        assert dialog.list_widget.count() == 4
        assert len(changed) == 3
    finally:
        dialog.close()


def test_role_dialog_selecting_an_existing_role_leaves_the_new_draft(qapp):
    roles = FakeRoleStore()
    roles.add("Escort", alert=False)
    dialog = RoleManagerDialog(roles)
    try:
        dialog.new_role()
        dialog.label_edit.setText("Draft role")
        for row in range(dialog.list_widget.count()):
            item = dialog.list_widget.item(row)
            if item.data(Qt.UserRole) == "escort":
                dialog.list_widget.setCurrentRow(row)
                break

        assert dialog.mode == "edit"
        assert dialog.selected_slug() == "escort"
        assert dialog.label_edit.text() == "Escort"
        assert not dialog.add_button.isEnabled()
        assert dialog.save_button.isEnabled()
        assert not dialog.slug_edit.isEnabled()
    finally:
        dialog.close()


def test_role_dialog_reports_invalid_and_duplicate_roles(qapp):
    roles = FakeRoleStore()
    dialog = RoleManagerDialog(roles)
    try:
        dialog.new_role()
        dialog.label_edit.setText("")
        assert dialog.add_role() is False
        assert dialog.feedback.objectName() == "FeedbackError"
        assert "label" in dialog.feedback.text().lower()

        dialog.new_role()
        dialog.label_edit.setText("Another escort")
        dialog.slug_edit.setText("resident")
        assert dialog.add_role() is False
        assert "already" in dialog.feedback.text().lower()
        assert len(roles.list()) == 4
    finally:
        dialog.close()


def test_role_dialog_delete_asks_and_cancel_keeps_role(qapp, monkeypatch):
    people = FakePeopleStore()
    roles = FakeRoleStore(people)
    people.roles = roles
    roles.add("Escort", alert=True)
    ann = people._rows[1]
    ann["role"] = "escort"
    dialog = RoleManagerDialog(roles)
    try:
        for row in range(dialog.list_widget.count()):
            item = dialog.list_widget.item(row)
            if item.data(Qt.UserRole) == "escort":
                dialog.list_widget.setCurrentRow(row)
                break
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
        assert dialog.delete_role() is False
        assert roles.get("escort") is not None
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        assert dialog.delete_role() is True
        assert people._rows[1]["role"] == "resident"
        assert "1 person" in dialog.feedback.text().lower()
    finally:
        dialog.close()
