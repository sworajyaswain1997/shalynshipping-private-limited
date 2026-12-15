import pytest
from PySide6.QtWidgets import QMessageBox

from shipdocs.ui.main_window import MainWindow
from shipdocs.ui.records import RecordDialog
from tests.conftest import insert_vessel


@pytest.fixture
def window(qtbot, ctx, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.show()
    w.navigate("Vessel Management")
    return w


def make_dialog(panel, fill, monkeypatch):
    """Run panel.add() with an exec() that fills the form and presses Save."""
    def fake_exec(dlg):
        for k, v in fill.items():
            dlg.set_value(k, v)
        dlg.save()
        return dlg.result() == RecordDialog.DialogCode.Accepted
    monkeypatch.setattr(RecordDialog, "exec", fake_exec)
    return panel.add()


def test_add_vessel_through_form(window, ctx, monkeypatch):
    page = window.pages["Vessel Management"]
    make_dialog(page.vessels, {"name": "MV TEST OCEAN", "imo_number": "9999993", "grt": "32456.70"}, monkeypatch)
    rows = ctx.vessels.list()
    assert [(r["name"], r["grt"]) for r in rows] == [("MV TEST OCEAN", "32456.70")]
    assert page.vessels.table.rowCount() == 1 and page.vessels.selected_id() == rows[0]["id"]
    assert page.vessels.buttons["edit"].isEnabled() and not page.vessels.buttons["reactivate"].isEnabled()


def test_invalid_form_stays_open_and_highlights(window, ctx, monkeypatch):
    page = window.pages["Vessel Management"]
    dlg = make_dialog(page.vessels, {"name": "MV X", "imo_number": "9999990"}, monkeypatch)
    assert dlg.result() != RecordDialog.DialogCode.Accepted
    assert dlg.widgets["imo_number"].property("invalid") is True
    assert dlg.widgets["name"].property("invalid") is False
    assert ctx.vessels.list(state="all") == []


def test_warning_needs_confirmation(window, ctx, monkeypatch):
    page = window.pages["Vessel Management"]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    make_dialog(page.vessels, {"name": "MV NO IMO"}, monkeypatch)
    assert ctx.vessels.list() == []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    make_dialog(page.vessels, {"name": "MV NO IMO"}, monkeypatch)
    assert len(ctx.vessels.list()) == 1


def test_archive_from_panel(window, ctx, monkeypatch):
    vid = ctx.vessels.create({"name": "MV TEST OCEAN", "imo_number": "9999993"})
    page = window.pages["Vessel Management"]
    page.refresh()
    page.vessels.select_id(vid)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    page.vessels.deactivate()
    assert ctx.vessels.get(vid)["is_archived"] == 1
    assert page.vessels.table.rowCount() == 0


def test_voyage_and_cargo_panels(window, ctx, monkeypatch):
    vessel = ctx.vessels.create({"name": "MV TEST OCEAN", "imo_number": "9999993"})
    page = window.pages["Vessel Management"]
    page.tabs.setCurrentIndex(1)
    page.refresh()
    assert not page.cargo.buttons["add"].isEnabled()
    page.vessel_filter.setCurrentIndex(page.vessel_filter.findData(vessel))
    dlg = make_dialog(page.voyages, {"rotation_number": "R-001", "eta": "2026-12-20 06:00"}, monkeypatch)
    assert dlg.values()["vessel_id"] == vessel  # pre-selected from the vessel filter
    voyage = ctx.voyages.list()[0]
    assert voyage["status"] == "DRAFT" and voyage["eta"] == "2026-12-20 06:00"
    page.voyages.select_id(voyage["id"])
    assert page.cargo.parent_id == voyage["id"] and page.cargo.buttons["add"].isEnabled()
    make_dialog(page.cargo, {"description": "Steel coils", "quantity": "1500.250", "unit": "MT"}, monkeypatch)
    assert [(r["quantity"], r["unit"]) for r in ctx.cargo.list(parent_id=voyage["id"])] == [("1500.250", "MT")]
    assert page.cargo.table.rowCount() == 1


def test_dashboard_double_click_opens_vessel(window, ctx):
    vid = ctx.vessels.create({"name": "MV TEST OCEAN", "imo_number": "9999993"})
    window.navigate("Dashboard")
    dash = window.pages["Dashboard"]
    dash.refresh()
    dash._open_vessel(dash.vessel_table.model().index(0, 0))
    assert window.stack.currentWidget() is window.pages["Vessel Management"]
    assert window.pages["Vessel Management"].vessels.selected_id() == vid


def test_existing_invalid_imo_is_flagged_not_changed(window, ctx):
    vid = insert_vessel(ctx.db)  # fixture IMO 9999990 fails the check digit
    page = window.pages["Vessel Management"]
    page.refresh()
    headers = [page.vessels.table.horizontalHeaderItem(c).text() for c in range(page.vessels.table.columnCount())]
    check = page.vessels.table.item(0, headers.index("Data check")).text()
    assert "check digit fails" in check
    assert ctx.vessels.get(vid)["imo_number"] == "9999990"


def test_edit_form_keeps_link_missing_from_options(qtbot, ctx):
    from shipdocs.domain.fields import VOYAGE_FIELDS
    dlg = RecordDialog("Edit voyage", VOYAGE_FIELDS, {"vessel_id": 42, "agency_id": 7, "status": "DRAFT"},
                       ref_options={"vessel_id": [(1, "MV A")], "agency_id": [(2, "Agency B")]})
    qtbot.addWidget(dlg)
    values = dlg.values()
    assert values["vessel_id"] == 42 and values["agency_id"] == 7


def test_duplicate_named_options_are_distinguishable(window, ctx):
    a = ctx.agencies.create({"name": "Same Agency"})
    b = ctx.agencies.create({"name": "Same Agency"}, accept_warnings=True)
    v1 = ctx.vessels.create({"name": "MV TWIN"}, accept_warnings=True)
    v2 = ctx.vessels.create({"name": "MV TWIN"}, accept_warnings=True)
    refs = window.pages["Vessel Management"]._voyage_refs({})
    labels = dict(refs["agency_id"])
    assert labels[a] != labels[b] and f"#{b}" in labels[b]
    vlabels = dict(refs["vessel_id"])
    assert vlabels[v1] != vlabels[v2]


def test_closed_dialogs_are_released(window, ctx, monkeypatch, qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shipdocs.ui.records import HistoryDialog
    vid = ctx.vessels.create({"name": "MV TEST OCEAN", "imo_number": "9999993"})
    page = window.pages["Vessel Management"]
    page.refresh()
    page.vessels.select_id(vid)
    monkeypatch.setattr(RecordDialog, "exec", lambda self: 0)
    monkeypatch.setattr(HistoryDialog, "exec", lambda self: 0)
    for _ in range(3):
        page.vessels.view()
        page.vessels.edit()
        page.vessels.history()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert page.vessels.findChildren(RecordDialog) == [] and page.vessels.findChildren(HistoryDialog) == []
