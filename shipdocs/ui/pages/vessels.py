"""Vessel Management: vessels, voyages with their cargo, and agencies with their contacts."""

from __future__ import annotations

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSplitter, QTabWidget, QVBoxLayout, QWidget

from shipdocs.app import AppContext
from shipdocs.domain.fields import imo_checksum_ok
from shipdocs.ui.records import EntityPanel, PanelConfig
from shipdocs.ui.widgets import page_header


def _vessel_check(row) -> str:
    if not row["imo_number"]:
        return "No IMO number"
    if not imo_checksum_ok(row["imo_number"]):
        return "IMO check digit fails – correct before use"
    return "OK"


def _distinct(options: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Add the record number to labels that would otherwise look identical."""
    counts = Counter(label for _, label in options)
    return [(oid, f"{label} · record #{oid}" if counts[label] > 1 else label) for oid, label in options]


class VesselManagementPage(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header(
            "Vessel Management",
            "Permanent vessel particulars, voyage (port call) details, cargo and agency information. "
            "Records are archived or closed, never deleted; every change is versioned and audited."))
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self.vessels = EntityPanel(ctx.vessels, PanelConfig(
            "Vessels", "vessel",
            [("Vessel", lambda r: r["name"]), ("IMO", lambda r: r["imo_number"]),
             ("MMSI", lambda r: r["mmsi_number"]), ("Call sign", lambda r: r["call_sign"]),
             ("Flag", lambda r: r["flag"]), ("Type", lambda r: r["vessel_type"]),
             ("Shipping line", lambda r: r["shipping_line"]),
             ("Status", lambda r: "Archived" if r["is_archived"] else "Active"),
             ("Data check", _vessel_check), ("Updated (UTC)", lambda r: r["updated_at"])],
            describe=lambda r: r["name"],
            deactivate_warning="It will be hidden from vessel lists and cannot be used for new voyages. "
                               "Its history, voyages and documents are kept."))
        self.tabs.addTab(self.vessels, "Vessels")

        voy_tab = QWidget()
        vl = QVBoxLayout(voy_tab)
        filt = QHBoxLayout()
        filt.addWidget(QLabel("Vessel:"))
        self.vessel_filter = QComboBox()
        self.vessel_filter.setMinimumWidth(280)
        self.vessel_filter.currentIndexChanged.connect(self._vessel_filter_changed)
        filt.addWidget(self.vessel_filter)
        filt.addStretch(1)
        vl.addLayout(filt)
        split = QSplitter(Qt.Orientation.Vertical)
        self.voyages = EntityPanel(ctx.voyages, PanelConfig(
            "Voyages", "voyage",
            [("Vessel", lambda r: r["vessel_name"]), ("Rotation", lambda r: r["rotation_number"]),
             ("Rotation date", lambda r: r["rotation_date"]), ("Arrival port", lambda r: r["arrival_port"]),
             ("ETA", lambda r: r["eta"]), ("ETB", lambda r: r["etb"]), ("ETD", lambda r: r["etd"]),
             ("Agent", lambda r: r["agency_name"]), ("Status", lambda r: r["status"])],
            deactivate_label="Close voyage", reactivate_label="Reopen voyage",
            states=(("active", "Open"), ("inactive", "Closed / cancelled"), ("all", "All")),
            ref_options=self._voyage_refs, describe=ctx.voyages.label,
            deactivate_warning="A closed voyage and its cargo cannot be edited until it is reopened."))
        self.cargo = EntityPanel(ctx.cargo, PanelConfig(
            "Cargo for the selected voyage", "cargo entry",
            [("#", lambda r: r["sequence"]), ("Description", lambda r: r["description"]),
             ("Quantity", lambda r: r["quantity"]), ("Unit", lambda r: r["unit"]),
             ("Loading port", lambda r: r["loading_port"]), ("Discharging port", lambda r: r["discharging_port"]),
             ("Shipper", lambda r: r["shipper"]), ("Consignee", lambda r: r["consignee"]),
             ("Status", lambda r: "Active" if r["is_active"] else "Removed")],
            deactivate_label="Remove", reactivate_label="Restore",
            states=(("active", "Active"), ("inactive", "Removed"), ("all", "All")),
            hidden=("voyage_id",), describe=lambda r: f"#{r['sequence']} {r['description']}",
            deactivate_warning="It will no longer be used for document generation. It is kept in history."))
        self.voyages.selection_changed.connect(self.cargo.set_parent_id)
        split.addWidget(self.voyages)
        split.addWidget(self.cargo)
        vl.addWidget(split, 1)
        self.tabs.addTab(voy_tab, "Voyages && Cargo")

        ag_tab = QSplitter(Qt.Orientation.Vertical)
        self.agencies = EntityPanel(ctx.agencies, PanelConfig(
            "Agencies", "agency",
            [("Company", lambda r: r["name"]), ("Telephone", lambda r: r["telephone"]),
             ("Email", lambda r: r["email"]), ("GSTIN", lambda r: r["gst_number"]),
             ("CIN", lambda r: r["cin_number"]), ("Status", lambda r: "Active" if r["is_active"] else "Archived")],
            describe=lambda r: r["name"],
            deactivate_warning="It can no longer be selected for new voyages. Existing voyages keep it."))
        self.contacts = EntityPanel(ctx.contacts, PanelConfig(
            "Contact persons for the selected agency", "contact",
            [("Name", lambda r: r["name"]), ("Designation", lambda r: r["designation"]),
             ("Telephone", lambda r: r["telephone"]), ("Email", lambda r: r["email"]),
             ("Status", lambda r: "Active" if r["is_active"] else "Removed")],
            deactivate_label="Remove", reactivate_label="Restore",
            states=(("active", "Active"), ("inactive", "Removed"), ("all", "All")),
            hidden=("agency_id",), describe=lambda r: r["name"]))
        self.agencies.selection_changed.connect(self.contacts.set_parent_id)
        ag_tab.addWidget(self.agencies)
        ag_tab.addWidget(self.contacts)
        self.tabs.addTab(ag_tab, "Agencies")
        self.tabs.currentChanged.connect(lambda _: self.refresh())
        self._fill_vessel_filter()

    def _voyage_refs(self, values: dict) -> dict:
        def rows(service, current_id, usable):
            found = [r for r in service.list(state="all", limit=100_000) if usable(r) or r["id"] == current_id]
            if current_id is not None and all(r["id"] != current_id for r in found):
                found.append(service.get(current_id))
            return found

        vessels = [(r["id"], f"{r['name']} ({r['imo_number'] or 'no IMO'})")
                   for r in rows(self.ctx.vessels, values.get("vessel_id"), lambda r: not r["is_archived"])]
        agencies = [(r["id"], r["name"] + (f" (GSTIN {r['gst_number']})" if r["gst_number"] else ""))
                    for r in rows(self.ctx.agencies, values.get("agency_id"), lambda r: r["is_active"])]
        return {"vessel_id": _distinct(vessels), "agency_id": _distinct(agencies)}

    def _fill_vessel_filter(self) -> None:
        current = self.vessel_filter.currentData()
        self.vessel_filter.blockSignals(True)
        self.vessel_filter.clear()
        self.vessel_filter.addItem("All vessels", None)
        for r in self.ctx.vessels.list(state="all"):
            self.vessel_filter.addItem(r["name"] + (" (archived)" if r["is_archived"] else ""), r["id"])
        self.vessel_filter.setCurrentIndex(max(self.vessel_filter.findData(current), 0))
        self.vessel_filter.blockSignals(False)

    def _vessel_filter_changed(self) -> None:
        self.voyages.set_parent_id(self.vessel_filter.currentData())

    def refresh(self) -> None:
        self._fill_vessel_filter()
        self.voyages.parent_id = self.vessel_filter.currentData()
        for panel in (self.vessels, self.voyages, self.agencies):
            panel.reload()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def show_vessel(self, vessel_id: int) -> None:
        self.tabs.setCurrentWidget(self.vessels)
        self.vessels.state.setCurrentIndex(self.vessels.state.findData("all"))
        self.vessels.search.clear()
        self.vessels.select_id(vessel_id)
