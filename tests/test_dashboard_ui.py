from shipdocs.services.environment import find_libreoffice
from shipdocs.ui.main_window import NAV_ORDER, MainWindow
from shipdocs.ui.pages.placeholder import PlaceholderPage
from tests.conftest import insert_vessel


def test_stats_and_search(ctx):
    insert_vessel(ctx.db)
    insert_vessel(ctx.db, name="MV 100%_SAFE", imo_number="9999991", call_sign="XTST2")
    s = ctx.dashboard.stats()
    assert s.vessels == 2 and s.templates_total == 0 and s.documents_red == 0
    assert [r["name"] for r in ctx.dashboard.search_vessels("9999990")] == ["MV TEST OCEAN"]
    assert [r["name"] for r in ctx.dashboard.search_vessels("%_")] == ["MV 100%_SAFE"]
    assert ctx.dashboard.search_vessels("nothing-matches") == []


def test_main_window_navigation(qtbot, ctx):
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.show()
    assert w.nav.count() == len(NAV_ORDER) == 8
    for name in NAV_ORDER:
        w.navigate(name)
        assert w.stack.currentWidget() is w.pages[name]
    unfinished = [n for n, p in w.pages.items() if isinstance(p, PlaceholderPage)]
    assert set(unfinished) == set(NAV_ORDER) - {"Dashboard", "Settings", "Vessel Management"}


def test_dashboard_reflects_data(qtbot, ctx):
    insert_vessel(ctx.db)
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    page = w.pages["Dashboard"]
    page.refresh()
    assert page.card_vessels.value_label.text() == "1"
    assert page.vessel_table.rowCount() == 1
    assert page.pill_db.status == "GREEN"
    assert page.pill_audit.status == "GREEN"
    page.search_box.setText("no-such-vessel")
    assert page.vessel_table.rowCount() == 0


def test_invalid_libreoffice_path_is_flagged_not_replaced(qtbot, ctx, tmp_path):
    bogus = str(tmp_path / "not-soffice")
    assert find_libreoffice(bogus) is None
    ctx.settings.set("libreoffice_path", bogus)
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    assert w.pages["Dashboard"].pill_lo.status == "RED"


def test_settings_page_save(qtbot, ctx, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    page = w.pages["Settings"]
    page.retention.setValue(7)
    assert page.save()
    assert ctx.settings.get("backup_retention_count") == 7
    page.output_root.setText("relative")
    assert not page.save()
    page.backup_now()
    assert ctx.backups.latest() is not None


def test_backup_now_keeps_unsaved_edits(qtbot, ctx, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    page = w.pages["Settings"]
    page.retention.setValue(9)
    page.backup_now()
    assert page.retention.value() == 9
    assert ctx.settings.get("backup_retention_count") == 30


def test_sidebar_keyboard_navigation(qtbot, ctx):
    from PySide6.QtCore import Qt
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.show()
    assert w.nav.focusPolicy() != Qt.FocusPolicy.NoFocus
    w.nav.setFocus()
    qtbot.keyClick(w.nav, Qt.Key.Key_End)
    assert w.stack.currentWidget() is w.pages["Settings"]
