"""Main analytics window: sidebar, toolbar, charts, and tables."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import objc
from AppKit import (
    NSAlert,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSBox,
    NSBoxCustom,
    NSBoxSeparator,
    NSColor,
    NSCursor,
    NSEvent,
    NSEventMaskMouseMoved,
    NSFont,
    NSImageView,
    NSMakeRect,
    NSPasteboard,
    NSPasteboardTypeString,
    NSScrollView,
    NSTableColumn,
    NSTableView,
    NSTableViewStyleFullWidth,
    NSTableViewStyleSourceList,
    NSTextField,
    NSToolbar,
    NSToolbarItem,
    NSView,
    NSViewHeightSizable,
    NSViewWidthSizable,
    NSVisualEffectBlendingModeBehindWindow,
    NSVisualEffectMaterialSidebar,
    NSVisualEffectStateActive,
    NSVisualEffectView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled,
    NSWindowToolbarStyleUnified,
    NSWorkspace,
)
from Foundation import NSURL, NSIndexSet, NSObject, NSTimer
from PyObjCTools import AppHelper

from . import db
from .briefing import load_analysis, write_briefing
from .charts import ChartView, HoverBubble, calendar_heatmap
from .exporting import export_csv, export_json
from .formatters import (
    TIMEZONE_CHOICES,
    cwv_rating,
    format_bytes,
    format_cls,
    format_delta,
    format_int,
    format_ms_from_us,
    format_percent,
    local_display,
    range_bounds,
    set_display_timezone,
    timezone_label,
    timezone_short,
    to_display,
)
from .geo import country_label, country_name
from .keychain import get_api_token
from .maps import TrafficMapView
from .probes import detail_for, run_probes
from .settings_sheet import SettingsController
from .store import ANALYSIS_PATH, load_settings, save_settings
from .sync import sync_all
from .ui_helpers import (
    MARGIN,
    SIDEBAR_WIDTH,
    SPACING,
    SPACING_TIGHT,
    STATUS_HEIGHT,
    hstack,
    icon_button,
    label,
    pin,
    popup,
    progress_bar,
    rounded_button,
    segmented,
    symbol_image,
    text_field,
    vstack,
    wrapping_label,
)

SECTIONS = [
    ("Overview", "chart.xyaxis.line"),
    ("Traffic", "waveform.path.ecg"),
    ("Pages", "doc.text"),
    ("Hosts", "globe"),
    ("Audience", "person.2"),
    ("Map", "map"),
    ("Investigate", "magnifyingglass"),
    ("Referrers", "arrow.turn.up.right"),
    ("Performance", "speedometer"),
    ("Cache", "internaldrive"),
    ("Security", "lock.shield"),
    ("DNS", "network"),
    ("Workers", "hammer"),
    ("Compare", "rectangle.split.2x1"),
    ("Insights", "lightbulb"),
    ("Library", "tray.full"),
]

RANGE_KEYS = ["24h", "7d", "30d", "custom"]


class FlippedView(NSView):
    def isFlipped(self) -> bool:
        return True


class SidebarSource(NSObject):
    def initWithOwner_(self, owner):
        self = objc.super(SidebarSource, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def numberOfRowsInTableView_(self, _table) -> int:
        return len(SECTIONS)

    def tableView_viewForTableColumn_row_(self, table, _column, row):
        title, symbol = SECTIONS[row]
        view = table.makeViewWithIdentifier_owner_("SideCell", self)
        if view is None:
            view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 176, 28))
            view.setIdentifier_("SideCell")
            icon = NSImageView.alloc().initWithFrame_(NSMakeRect(4, 5, 18, 18))
            icon.setIdentifier_("icon")
            text = NSTextField.labelWithString_("")
            text.setIdentifier_("title")
            text.setFrame_(NSMakeRect(28, 4, 140, 20))
            view.addSubview_(icon)
            view.addSubview_(text)
        icon_view = None
        title_view = None
        for sub in view.subviews():
            if sub.identifier() == "icon":
                icon_view = sub
            elif sub.identifier() == "title":
                title_view = sub
        if icon_view is not None:
            icon_view.setImage_(symbol_image(symbol, title))
        if title_view is not None:
            title_view.setStringValue_(title)
            selected = row == self.owner.section
            title_view.setFont_(
                NSFont.boldSystemFontOfSize_(13) if selected else NSFont.systemFontOfSize_(13)
            )
            title_view.setTextColor_(NSColor.labelColor() if selected else NSColor.secondaryLabelColor())
        return view

    def tableViewSelectionDidChange_(self, notification) -> None:
        row = int(notification.object().selectedRow())
        if row >= 0 and row != self.owner.section:
            self.owner.show_section(row)


class DictTableSource(NSObject):
    def initWithColumns_(self, columns):
        self = objc.super(DictTableSource, self).init()
        if self is None:
            return None
        self.columns = list(columns)
        self.rows = []
        self.kind = ""
        self.owner = None
        return self

    def setRows_(self, rows) -> None:
        self.rows = list(rows or [])

    def numberOfRowsInTableView_(self, _table) -> int:
        return len(self.rows)

    def tableView_objectValueForTableColumn_row_(self, _table, column, row):
        item = self.rows[int(row)]
        return str(item.get(str(column.identifier()), ""))

    def tableViewSelectionDidChange_(self, notification) -> None:
        if self.owner is None:
            return
        row = int(notification.object().selectedRow())
        if 0 <= row < len(self.rows):
            self.owner.show_detail(self.kind, self.rows[row])


def make_table(columns: list[tuple[str, str, float]]) -> tuple:
    table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 640, 240))
    source = DictTableSource.alloc().initWithColumns_([item[0] for item in columns])
    for identifier, title, width in columns:
        column = NSTableColumn.alloc().initWithIdentifier_(identifier)
        column.setTitle_(title)
        column.setWidth_(width)
        table.addTableColumn_(column)
    table.setDelegate_(source)
    table.setDataSource_(source)
    table.setStyle_(NSTableViewStyleFullWidth)
    table.setUsesAlternatingRowBackgroundColors_(True)
    table.setRowHeight_(22)
    table.setAllowsMultipleSelection_(False)
    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, 640, 240))
    scroll.setDocumentView_(table)
    scroll.setHasVerticalScroller_(True)
    scroll.setHasHorizontalScroller_(True)
    scroll.setBorderType_(1)
    scroll.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return scroll, table, source


class ResizeHandle(NSView):
    def initWithHost_(self, host):
        self = objc.super(ResizeHandle, self).initWithFrame_(NSMakeRect(0, 0, 640, 8))
        if self is None:
            return None
        self.host = host
        self._drag_start = None
        self._start_height = 0.0
        self.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return self

    def isFlipped(self) -> bool:
        return True

    def resetCursorRects(self) -> None:
        self.addCursorRect_cursor_(self.bounds(), NSCursor.resizeUpDownCursor())

    def mouseDown_(self, event) -> None:
        self._drag_start = event.locationInWindow()
        self._start_height = float(self.host.current_height)

    def mouseDragged_(self, event) -> None:
        if self._drag_start is None:
            return
        delta = float(self._drag_start.y) - float(event.locationInWindow().y)
        self.host.setHeight_user_(self._start_height + delta, True)

    def mouseUp_(self, _event) -> None:
        self._drag_start = None
        if self.host.owner is not None:
            self.host.owner.persist_table_height(self.host)

    def drawRect_(self, _rect) -> None:
        bounds = self.bounds()
        NSColor.separatorColor().setFill()
        NSBezierPath.fillRect_(NSMakeRect(bounds.size.width / 2 - 18, 3, 36, 2))


class TableHost(NSView):
    def initWithScroll_height_key_owner_(self, scroll, height, key, owner):
        self = objc.super(TableHost, self).initWithFrame_(NSMakeRect(0, 0, 640, height + 8))
        if self is None:
            return None
        self.scroll = scroll
        self.key = key
        self.owner = owner
        self.base_height = float(height)
        self.current_height = float(height)
        self.user_resized = False
        self.setTranslatesAutoresizingMaskIntoConstraints_(False)
        handle = ResizeHandle.alloc().initWithHost_(self)
        self.handle = handle
        self.addSubview_(scroll)
        self.addSubview_(handle)
        scroll.leadingAnchor().constraintEqualToAnchor_(self.leadingAnchor()).setActive_(True)
        scroll.trailingAnchor().constraintEqualToAnchor_(self.trailingAnchor()).setActive_(True)
        scroll.topAnchor().constraintEqualToAnchor_(self.topAnchor()).setActive_(True)
        scroll.bottomAnchor().constraintEqualToAnchor_(handle.topAnchor()).setActive_(True)
        handle.leadingAnchor().constraintEqualToAnchor_(self.leadingAnchor()).setActive_(True)
        handle.trailingAnchor().constraintEqualToAnchor_(self.trailingAnchor()).setActive_(True)
        handle.bottomAnchor().constraintEqualToAnchor_(self.bottomAnchor()).setActive_(True)
        handle.heightAnchor().constraintEqualToConstant_(8).setActive_(True)
        self.height_constraint = self.heightAnchor().constraintEqualToConstant_(height + 8)
        self.height_constraint.setActive_(True)
        return self

    def setHeight_user_(self, height, user) -> None:
        value = max(120.0, min(900.0, float(height)))
        self.current_height = value
        if user:
            self.user_resized = True
            self.base_height = value
        self.height_constraint.setConstant_(value + 8)
        self.setNeedsLayout_(True)



def kpi_tile(title: str, value: str, delta: str = "") -> NSView:
    box = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, 150, 78))
    box.setBoxType_(NSBoxCustom)
    box.setTitlePosition_(0)
    box.setTransparent_(False)
    box.setBorderWidth_(0)
    box.setCornerRadius_(8)
    box.setFillColor_(NSColor.controlBackgroundColor())
    box.setTranslatesAutoresizingMaskIntoConstraints_(False)
    box.widthAnchor().constraintGreaterThanOrEqualToConstant_(112).setActive_(True)
    box.heightAnchor().constraintEqualToConstant_(78).setActive_(True)
    caption = label(title, size=11, secondary=True)
    metric = label(value, size=20, bold=True)
    change = label(delta or " ", size=11, secondary=True)
    stack = vstack([caption, metric, change], spacing=2)
    host = box.contentView() or box
    host.addSubview_(stack)
    stack.leadingAnchor().constraintEqualToAnchor_constant_(host.leadingAnchor(), 10).setActive_(True)
    stack.trailingAnchor().constraintEqualToAnchor_constant_(host.trailingAnchor(), -10).setActive_(True)
    stack.centerYAnchor().constraintEqualToAnchor_(host.centerYAnchor()).setActive_(True)
    return box


class MainWindowController(NSObject):
    def init(self):
        self = objc.super(MainWindowController, self).init()
        if self is None:
            return None
        self.settings = load_settings()
        self.section = 0
        self.busy = False
        self.settings_controller = None
        self.window = None
        self.table_sources = []
        self.table_hosts = []
        self.analysis_mtime = ANALYSIS_PATH.stat().st_mtime if ANALYSIS_PATH.exists() else 0.0
        self._reloading_filters = False
        self._hover_monitor = None
        self._hovering = False
        self._detail_snapshot = None
        set_display_timezone(self.settings.get("timezone") or "local")
        self._build_window()
        self._install_hover_monitor()
        self.reload_filters()
        start = os.environ.get("CFSTATS_SECTION", "0")
        self.show_section(int(start) if start.isdigit() else 0)
        self._watch_analysis()
        if os.environ.get("CFSTATS_SETTINGS") == "1" or not get_api_token() or not db.latest_sync():
            self.openSettings_(None)
        return self

    def show(self) -> None:
        self.window.makeKeyAndOrderFront_(None)
        self.window.setAcceptsMouseMovedEvents_(True)
        self._restore_window_geometry()
        self._scroll_pane_top()
        self._install_hover_monitor()

    def _install_hover_monitor(self) -> None:
        if self._hover_monitor is not None:
            return
        self._hover_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            NSEventMaskMouseMoved,
            self._handle_hover_event,
        )

    def _hover_views(self, view) -> list:
        found = []
        if view is None:
            return found
        if hasattr(view, "hoverAtWindowPoint_") and hasattr(view, "hoverPayload"):
            found.append(view)
        for sub in list(view.subviews() or []):
            found.extend(self._hover_views(sub))
        return found

    def _handle_hover_event(self, event):
        try:
            if self.window is None or not self.window.isVisible():
                return event
            # Local mouse-moved monitors often deliver events with no window.
            point = self.window.mouseLocationOutsideOfEventStream()
            payload = None
            for view in self._hover_views(self.window.contentView()):
                local = view.convertPoint_fromView_(point, None)
                bounds = view.bounds()
                inside = (
                    bounds.origin.x <= local.x <= bounds.origin.x + bounds.size.width
                    and bounds.origin.y <= local.y <= bounds.origin.y + bounds.size.height
                )
                if inside:
                    view.hoverAtWindowPoint_(point)
                    current = view.hoverPayload()
                    if current:
                        payload = current
                elif getattr(view, "hover_index", None) is not None or getattr(view, "hover", None) is not None or getattr(view, "hover_code", None) is not None:
                    view.mouseExited_(event)
            if payload:
                self._show_hover(payload, point)
            else:
                self._clear_hover()
        except Exception:
            pass
        return event

    def _show_hover(self, payload, point) -> None:
        title = str(payload.get("title") or "Hover")
        lines = [str(item) for item in (payload.get("lines") or [])]
        if not self._hovering:
            self._detail_snapshot = (
                str(self.detail_title.stringValue() or "Details"),
                str(self.detail_body.stringValue() or ""),
                str(self.detail_related.stringValue() or ""),
            )
        self._hovering = True
        self.detail_title.setStringValue_(title)
        self.detail_body.setStringValue_("\n".join(lines) or "No extra fields.")
        self.detail_related.setStringValue_("Hover readout")
        if getattr(self, "hover_bubble", None) is not None:
            self.hover_bubble.showText_atWindowPoint_("\n".join([title] + lines), point)

    def _clear_hover(self) -> None:
        if getattr(self, "hover_bubble", None) is not None:
            self.hover_bubble.hideBubble()
        if not self._hovering:
            return
        self._hovering = False
        snapshot = self._detail_snapshot or ("Details", "Select a row, country, or probe to inspect it.", "")
        self.detail_title.setStringValue_(snapshot[0])
        self.detail_body.setStringValue_(snapshot[1])
        self.detail_related.setStringValue_(snapshot[2])

    def _restore_window_geometry(self) -> None:
        if getattr(self, "window", None) is None:
            return
        frame = self.settings.get("window_frame") or {}
        content = self.settings.get("window_content_size") or {}
        width = float(content.get("width") or frame.get("width") or 1180)
        height = float(content.get("height") or 0)
        if height < 380 or (not content and float(frame.get("height") or 0) <= 600):
            # Repair frames that previously got stuck near the fitting height.
            height = 760.0
        width = max(860.0, width)
        height = max(380.0, min(1400.0, height))
        self.window.setContentSize_((width, height))
        if isinstance(frame, dict) and frame.get("x") is not None and frame.get("y") is not None:
            self.window.setFrameOrigin_((float(frame.get("x") or 80), float(frame.get("y") or 80)))
        elif not content:
            self.window.center()

    def _build_window(self) -> None:
        style = (
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable
            | NSWindowStyleMaskResizable
        )
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1180, 760),
            style,
            NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("CF Domain Stats")
        window.setMinSize_((860, 380))
        window.setContentMinSize_((860, 380))
        window.setContentMaxSize_((10000, 10000))
        window.setMaxSize_((10000, 10000))
        window.center()
        window.setReleasedWhenClosed_(False)
        window.setRestorable_(False)
        window.setDelegate_(self)
        window.setToolbarStyle_(NSWindowToolbarStyleUnified)

        toolbar = NSToolbar.alloc().initWithIdentifier_("CFDomainStatsToolbar")
        toolbar.setDelegate_(self)
        toolbar.setDisplayMode_(1)
        toolbar.setAllowsUserCustomization_(False)
        window.setToolbar_(toolbar)

        content = window.contentView()
        root = NSView.alloc().initWithFrame_(content.bounds())
        root.setTranslatesAutoresizingMaskIntoConstraints_(False)
        content.addSubview_(root)
        pin(root, content, 0)
        root.widthAnchor().constraintGreaterThanOrEqualToConstant_(860).setActive_(True)
        root.heightAnchor().constraintGreaterThanOrEqualToConstant_(320).setActive_(True)

        sidebar = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, SIDEBAR_WIDTH, 760))
        sidebar.setMaterial_(NSVisualEffectMaterialSidebar)
        sidebar.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
        sidebar.setState_(NSVisualEffectStateActive)
        sidebar.setTranslatesAutoresizingMaskIntoConstraints_(False)

        self.sidebar_source = SidebarSource.alloc().initWithOwner_(self)
        self.sidebar = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 180, 420))
        column = NSTableColumn.alloc().initWithIdentifier_("section")
        column.setWidth_(176)
        self.sidebar.addTableColumn_(column)
        self.sidebar.setHeaderView_(None)
        self.sidebar.setStyle_(NSTableViewStyleSourceList)
        self.sidebar.setBackgroundColor_(NSColor.clearColor())
        self.sidebar.setRowHeight_(28)
        self.sidebar.setDelegate_(self.sidebar_source)
        self.sidebar.setDataSource_(self.sidebar_source)
        self.sidebar.setTranslatesAutoresizingMaskIntoConstraints_(True)
        self.sidebar.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        sidebar_scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, 180, 420))
        sidebar_scroll.setHasVerticalScroller_(True)
        sidebar_scroll.setHasHorizontalScroller_(False)
        sidebar_scroll.setAutohidesScrollers_(True)
        sidebar_scroll.setBorderType_(0)
        sidebar_scroll.setDrawsBackground_(False)
        sidebar_scroll.setTranslatesAutoresizingMaskIntoConstraints_(False)
        sidebar_scroll.setDocumentView_(self.sidebar)
        sidebar.addSubview_(sidebar_scroll)
        self.sidebar_scroll = sidebar_scroll

        self.sync_status = wrapping_label("Not synced yet", size=11, secondary=True)
        sidebar.addSubview_(self.sync_status)

        workspace = NSView.alloc().initWithFrame_(NSMakeRect(SIDEBAR_WIDTH, 0, 980, 736))
        workspace.setTranslatesAutoresizingMaskIntoConstraints_(False)

        self.path_field = text_field("", "Path prefix, e.g. /blog/")
        self.path_field.setTarget_(self)
        self.path_field.setAction_("filtersChanged:")
        save_view = rounded_button("Save View", self, "saveView:")
        filter_bar = hstack(
            [label("Path", size=11, secondary=True), self.path_field, save_view],
            spacing=SPACING_TIGHT,
        )
        self.path_field.widthAnchor().constraintGreaterThanOrEqualToConstant_(220).setActive_(True)

        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, 960, 680))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setHasHorizontalScroller_(False)
        self.scroll.setBorderType_(0)
        self.scroll.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.scroll.setContentHuggingPriority_forOrientation_(1, 0)
        self.scroll.setContentHuggingPriority_forOrientation_(1, 1)
        self.scroll.setContentCompressionResistancePriority_forOrientation_(1, 0)
        self.scroll.setContentCompressionResistancePriority_forOrientation_(1, 1)
        self.pane_host = FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, 960, 680))
        self.pane_host.setTranslatesAutoresizingMaskIntoConstraints_(True)
        self.scroll.setDocumentView_(self.pane_host)

        inspector = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 260, 680))
        inspector.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.detail_title = label("Details", size=15, bold=True)
        self.detail_body = wrapping_label("Select a row, country, or probe to inspect it.", size=12, secondary=True)
        self.detail_body.setPreferredMaxLayoutWidth_(220)
        self.detail_related = wrapping_label("", size=11, secondary=True)
        self.detail_related.setPreferredMaxLayoutWidth_(220)
        inspector.addSubview_(self.detail_title)
        inspector.addSubview_(self.detail_body)
        inspector.addSubview_(self.detail_related)
        self.inspector = inspector

        self.hover_bubble = HoverBubble.alloc().initWithFrame_(NSMakeRect(0, 0, 180, 48))
        content.addSubview_(self.hover_bubble)

        workspace.addSubview_(filter_bar)
        workspace.addSubview_(self.scroll)
        workspace.addSubview_(inspector)
        filter_bar.leadingAnchor().constraintEqualToAnchor_constant_(workspace.leadingAnchor(), MARGIN).setActive_(True)
        filter_bar.trailingAnchor().constraintLessThanOrEqualToAnchor_constant_(workspace.trailingAnchor(), -MARGIN).setActive_(True)
        filter_bar.topAnchor().constraintEqualToAnchor_constant_(workspace.topAnchor(), 10).setActive_(True)
        inspector.trailingAnchor().constraintEqualToAnchor_(workspace.trailingAnchor()).setActive_(True)
        inspector.topAnchor().constraintEqualToAnchor_constant_(filter_bar.bottomAnchor(), 8).setActive_(True)
        inspector.bottomAnchor().constraintEqualToAnchor_(workspace.bottomAnchor()).setActive_(True)
        inspector.widthAnchor().constraintEqualToConstant_(250).setActive_(True)
        self.detail_title.leadingAnchor().constraintEqualToAnchor_constant_(inspector.leadingAnchor(), 12).setActive_(True)
        self.detail_title.trailingAnchor().constraintEqualToAnchor_constant_(inspector.trailingAnchor(), -12).setActive_(True)
        self.detail_title.topAnchor().constraintEqualToAnchor_constant_(inspector.topAnchor(), 8).setActive_(True)
        self.detail_body.leadingAnchor().constraintEqualToAnchor_(self.detail_title.leadingAnchor()).setActive_(True)
        self.detail_body.trailingAnchor().constraintEqualToAnchor_(self.detail_title.trailingAnchor()).setActive_(True)
        self.detail_body.topAnchor().constraintEqualToAnchor_constant_(self.detail_title.bottomAnchor(), 8).setActive_(True)
        self.detail_related.leadingAnchor().constraintEqualToAnchor_(self.detail_title.leadingAnchor()).setActive_(True)
        self.detail_related.trailingAnchor().constraintEqualToAnchor_(self.detail_title.trailingAnchor()).setActive_(True)
        self.detail_related.topAnchor().constraintEqualToAnchor_constant_(self.detail_body.bottomAnchor(), 10).setActive_(True)
        self.scroll.leadingAnchor().constraintEqualToAnchor_(workspace.leadingAnchor()).setActive_(True)
        self.scroll.trailingAnchor().constraintEqualToAnchor_(inspector.leadingAnchor()).setActive_(True)
        self.scroll.topAnchor().constraintEqualToAnchor_constant_(filter_bar.bottomAnchor(), 8).setActive_(True)
        self.scroll.bottomAnchor().constraintEqualToAnchor_(workspace.bottomAnchor()).setActive_(True)

        status_bar = self._build_status_bar()
        root.addSubview_(sidebar)
        root.addSubview_(workspace)
        root.addSubview_(status_bar)

        sidebar.leadingAnchor().constraintEqualToAnchor_(root.leadingAnchor()).setActive_(True)
        sidebar.topAnchor().constraintEqualToAnchor_(root.topAnchor()).setActive_(True)
        sidebar.bottomAnchor().constraintEqualToAnchor_(status_bar.topAnchor()).setActive_(True)
        sidebar.widthAnchor().constraintEqualToConstant_(SIDEBAR_WIDTH).setActive_(True)
        self.sidebar_scroll.leadingAnchor().constraintEqualToAnchor_constant_(sidebar.leadingAnchor(), 6).setActive_(True)
        self.sidebar_scroll.trailingAnchor().constraintEqualToAnchor_constant_(sidebar.trailingAnchor(), -6).setActive_(True)
        self.sidebar_scroll.topAnchor().constraintEqualToAnchor_constant_(sidebar.topAnchor(), 10).setActive_(True)
        self.sidebar_scroll.bottomAnchor().constraintEqualToAnchor_constant_(self.sync_status.topAnchor(), -8).setActive_(True)
        self.sync_status.leadingAnchor().constraintEqualToAnchor_constant_(sidebar.leadingAnchor(), 16).setActive_(True)
        self.sync_status.trailingAnchor().constraintEqualToAnchor_constant_(sidebar.trailingAnchor(), -12).setActive_(True)
        self.sync_status.bottomAnchor().constraintEqualToAnchor_constant_(sidebar.bottomAnchor(), -12).setActive_(True)

        workspace.leadingAnchor().constraintEqualToAnchor_(sidebar.trailingAnchor()).setActive_(True)
        workspace.trailingAnchor().constraintEqualToAnchor_(root.trailingAnchor()).setActive_(True)
        workspace.topAnchor().constraintEqualToAnchor_(root.topAnchor()).setActive_(True)
        workspace.bottomAnchor().constraintEqualToAnchor_(status_bar.topAnchor()).setActive_(True)

        status_bar.leadingAnchor().constraintEqualToAnchor_(root.leadingAnchor()).setActive_(True)
        status_bar.trailingAnchor().constraintEqualToAnchor_(root.trailingAnchor()).setActive_(True)
        status_bar.bottomAnchor().constraintEqualToAnchor_(root.bottomAnchor()).setActive_(True)
        status_bar.heightAnchor().constraintEqualToConstant_(STATUS_HEIGHT).setActive_(True)

        self.window = window
        self._restore_window_geometry()
        self.sidebar.selectRowIndexes_byExtendingSelection_(NSIndexSet.indexSetWithIndex_(0), False)

    def _build_status_bar(self):
        bar = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 1180, STATUS_HEIGHT))
        bar.setTranslatesAutoresizingMaskIntoConstraints_(False)
        line = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 1))
        line.setBoxType_(NSBoxSeparator)
        line.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.status_label = label("Ready.", size=11, secondary=True)
        self.progress = progress_bar()
        self.progress.setHidden_(True)
        bar.addSubview_(line)
        bar.addSubview_(self.status_label)
        bar.addSubview_(self.progress)
        line.leadingAnchor().constraintEqualToAnchor_(bar.leadingAnchor()).setActive_(True)
        line.trailingAnchor().constraintEqualToAnchor_(bar.trailingAnchor()).setActive_(True)
        line.topAnchor().constraintEqualToAnchor_(bar.topAnchor()).setActive_(True)
        self.status_label.leadingAnchor().constraintEqualToAnchor_constant_(bar.leadingAnchor(), 12).setActive_(True)
        self.status_label.centerYAnchor().constraintEqualToAnchor_(bar.centerYAnchor()).setActive_(True)
        self.progress.trailingAnchor().constraintEqualToAnchor_constant_(bar.trailingAnchor(), -12).setActive_(True)
        self.progress.centerYAnchor().constraintEqualToAnchor_(bar.centerYAnchor()).setActive_(True)
        self.progress.widthAnchor().constraintEqualToConstant_(120).setActive_(True)
        return bar

    def toolbarAllowedItemIdentifiers_(self, _toolbar):
        return [
            "Zone",
            "Host",
            "Range",
            "TimeZone",
            "NSToolbarFlexibleSpaceItem",
            "Refresh",
            "Export",
            "Settings",
        ]

    def toolbarDefaultItemIdentifiers_(self, toolbar):
        return self.toolbarAllowedItemIdentifiers_(toolbar)

    def toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(self, _toolbar, identifier, _flag):
        item = NSToolbarItem.alloc().initWithItemIdentifier_(identifier)
        if identifier == "Zone":
            self.zone_popup = popup(["All zones"])
            self.zone_popup.setTarget_(self)
            self.zone_popup.setAction_("filtersChanged:")
            item.setView_(self.zone_popup)
            item.setLabel_("Zone")
            self.zone_popup.widthAnchor().constraintEqualToConstant_(148).setActive_(True)
        elif identifier == "Host":
            self.host_popup = popup(["All hosts"])
            self.host_popup.setTarget_(self)
            self.host_popup.setAction_("filtersChanged:")
            item.setView_(self.host_popup)
            item.setLabel_("Host")
            self.host_popup.widthAnchor().constraintEqualToConstant_(148).setActive_(True)
        elif identifier == "Range":
            self.range_control = segmented(["24h", "7d", "30d", "Custom"], self, "rangeChanged:")
            item.setView_(self.range_control)
            item.setLabel_("Range")
        elif identifier == "TimeZone":
            self.timezone_popup = popup([label for _key, label in TIMEZONE_CHOICES])
            self.timezone_popup.setTarget_(self)
            self.timezone_popup.setAction_("timezoneChanged:")
            item.setView_(self.timezone_popup)
            item.setLabel_("Time zone")
            self.timezone_popup.widthAnchor().constraintEqualToConstant_(118).setActive_(True)
        elif identifier == "Refresh":
            item.setLabel_("Refresh")
            item.setImage_(symbol_image("arrow.clockwise", "Refresh"))
            item.setTarget_(self)
            item.setAction_("refresh:")
        elif identifier == "Export":
            item.setLabel_("Export")
            item.setImage_(symbol_image("square.and.arrow.up", "Export"))
            item.setTarget_(self)
            item.setAction_("export:")
        elif identifier == "Settings":
            item.setLabel_("Settings")
            item.setImage_(symbol_image("gearshape", "Settings"))
            item.setTarget_(self)
            item.setAction_("openSettings:")
        return item

    def reload_filters(self) -> None:
        self._reloading_filters = True
        self.settings = load_settings()
        zones = db.list_zones()
        self.zone_popup.removeAllItems()
        if not zones:
            self.zone_popup.addItemWithTitle_("No zones")
        else:
            self.zone_popup.addItemsWithTitles_([zone["name"] for zone in zones])
            selected = self.settings.get("selected_zone_id") or zones[0]["id"]
            match = next((zone["name"] for zone in zones if zone["id"] == selected), zones[0]["name"])
            self.zone_popup.selectItemWithTitle_(match)
            if not self.settings.get("selected_zone_id"):
                self.settings["selected_zone_id"] = zones[0]["id"]
                save_settings(self.settings)
        self._reload_hosts()
        range_key = self.settings.get("range_key") or "7d"
        index = RANGE_KEYS.index(range_key) if range_key in RANGE_KEYS else 1
        self.range_control.setSelectedSegment_(index)
        self.path_field.setStringValue_(self.settings.get("path_prefix") or "")
        set_display_timezone(self.settings.get("timezone") or "local")
        wanted = timezone_label(self.settings.get("timezone") or "local")
        if getattr(self, "timezone_popup", None) is not None:
            self.timezone_popup.selectItemWithTitle_(wanted)
        self._refresh_sync_labels()
        self._reloading_filters = False

    def _reload_hosts(self) -> None:
        zone_id = self.settings.get("selected_zone_id") or ""
        hosts = db.list_hosts(zone_id)
        self.host_popup.removeAllItems()
        self.host_popup.addItemWithTitle_("All hosts")
        if hosts:
            self.host_popup.addItemsWithTitles_(hosts)
        selected = self.settings.get("selected_host") or ""
        if selected and selected in hosts:
            self.host_popup.selectItemWithTitle_(selected)
        else:
            self.host_popup.selectItemWithTitle_("All hosts")

    def _current_zone(self) -> dict | None:
        zones = db.list_zones()
        zone_id = self.settings.get("selected_zone_id") or ""
        return next((zone for zone in zones if zone["id"] == zone_id), zones[0] if zones else None)

    def _range_key(self) -> str:
        key = self.settings.get("range_key") or "7d"
        return key if key in ("24h", "7d", "30d") else "7d"

    def _refresh_sync_labels(self) -> None:
        latest = db.latest_sync()
        if not latest:
            self.sync_status.setStringValue_("Not synced yet")
            return
        stamp = local_display(latest.get("finished_at") or latest.get("started_at"))
        self.sync_status.setStringValue_(f"{latest.get('status') or 'sync'} · {stamp}")

    def show_section(self, index: int) -> None:
        self.section = index
        self.sidebar.reloadData()
        self.sidebar.selectRowIndexes_byExtendingSelection_(NSIndexSet.indexSetWithIndex_(index), False)
        self.window.setTitle_(f"CF Domain Stats — {SECTIONS[index][0]}")
        self.render_pane()

    def render_pane(self) -> None:
        for sub in list(self.pane_host.subviews()):
            sub.removeFromSuperview()
        self.table_sources = []
        self.table_hosts = []
        self._clear_hover()
        builder = [
            self._pane_overview,
            self._pane_traffic,
            self._pane_pages,
            self._pane_hosts,
            self._pane_audience,
            self._pane_map,
            self._pane_investigate,
            self._pane_referrers,
            self._pane_performance,
            self._pane_cache,
            self._pane_security,
            self._pane_dns,
            self._pane_workers,
            self._pane_compare,
            self._pane_insights,
            self._pane_library,
        ][self.section]
        content = builder()
        self.pane_content = content
        self.pane_host.addSubview_(content)
        content.leadingAnchor().constraintEqualToAnchor_constant_(self.pane_host.leadingAnchor(), MARGIN).setActive_(True)
        content.trailingAnchor().constraintEqualToAnchor_constant_(self.pane_host.trailingAnchor(), -MARGIN).setActive_(True)
        content.topAnchor().constraintEqualToAnchor_constant_(self.pane_host.topAnchor(), MARGIN).setActive_(True)
        self.layout_pane()
        self._scroll_pane_top()
        self._refresh_sync_labels()

    def _scroll_pane_top(self) -> None:
        if getattr(self, "scroll", None) is None:
            return
        clip = self.scroll.contentView()
        clip.scrollToPoint_((0, 0))
        self.scroll.reflectScrolledClipView_(clip)

    def layout_pane(self) -> None:
        if getattr(self, "scroll", None) is None:
            return
        content = getattr(self, "pane_content", None)
        width = max(560.0, float(self.scroll.contentSize().width) - 8)
        visible = float(self.scroll.contentSize().height)
        fitted = float(content.fittingSize().height) + MARGIN * 2 if content is not None else 0.0
        extra = visible - fitted
        if self.table_hosts:
            host = self.table_hosts[-1]
            if not host.user_resized:
                target = host.base_height + extra if extra > 12 else host.base_height
                host.setHeight_user_(target, False)
                fitted = float(content.fittingSize().height) + MARGIN * 2 if content is not None else fitted
        height = max(visible, fitted)
        self.pane_host.setFrame_(NSMakeRect(0, 0, width, height))

    def persist_table_height(self, host) -> None:
        heights = dict(self.settings.get("table_heights") or {})
        heights[str(host.key)] = float(host.current_height)
        self.settings["table_heights"] = heights
        save_settings(self.settings)
        self.layout_pane()

    def chart_height(self, base: float = 180) -> float:
        visible = float(self.scroll.contentSize().height) if getattr(self, "scroll", None) is not None else 640.0
        return max(base, min(base + 80.0, visible * 0.32))

    def empty_state(self, title: str, detail: str) -> NSView:
        button = icon_button("Open Settings", "gearshape", self, "openSettings:")
        stack = vstack(
            [
                label(title, size=22, bold=True),
                wrapping_label(detail, size=13, secondary=True),
                button,
            ],
            spacing=SPACING,
        )
        return stack

    def heading_views(self, title: str, detail: str) -> list:
        head = label(title, size=22, bold=True)
        note = wrapping_label(detail, size=12, secondary=True)
        return [head, note]

    def make_chart(self, values, labels, kind, title, height=180, unit="") -> ChartView:
        chart = ChartView.alloc().initWithFrame_(NSMakeRect(0, 0, 800, height))
        chart.setSeries_labels_kind_title_unit_(values, labels, kind, title, unit)
        chart.heightAnchor().constraintEqualToConstant_(self.chart_height(height) if height >= 140 else height).setActive_(True)
        chart.widthAnchor().constraintGreaterThanOrEqualToConstant_(480).setActive_(True)
        chart.setContentHuggingPriority_forOrientation_(1, 0)
        return chart

    def make_data_table(self, columns, rows, kind: str = "") -> NSView:
        scroll, _table, source = make_table(columns)
        source.setRows_(rows)
        source.kind = kind
        source.owner = self
        _table.reloadData()
        self.table_sources.append(source)
        preferred = min(360.0, max(148.0, 32.0 + 22.0 * max(len(rows or []), 4)))
        key = f"{SECTIONS[self.section][0]}:{len(self.table_hosts)}"
        saved = (self.settings.get("table_heights") or {}).get(key)
        height = float(saved) if saved else preferred
        host = TableHost.alloc().initWithScroll_height_key_owner_(scroll, height, key, self)
        if saved:
            host.user_resized = True
        host.widthAnchor().constraintGreaterThanOrEqualToConstant_(480).setActive_(True)
        self.table_hosts.append(host)
        return host

    def show_detail(self, kind: str, row: dict) -> None:
        zone = self._current_zone() or {}
        payload = detail_for(
            kind or "row",
            row,
            str(zone.get("id") or ""),
            self.settings.get("selected_host") or "",
            self._range_key(),
        )
        self.detail_title.setStringValue_(str(payload.get("title") or "Details"))
        self.detail_body.setStringValue_("\n".join(payload.get("lines") or []) or "No extra fields.")
        related = payload.get("related") or []
        self.detail_related.setStringValue_("Related firewall events\n" + "\n".join(related) if related else "")

    def show_country_detail(self, code: str, name: str) -> None:
        self.show_detail("country", {"country": code, "name": name})

    def windowDidResize_(self, _notification) -> None:
        if getattr(self, "window", None) is None or getattr(self, "scroll", None) is None:
            return
        self.layout_pane()
        frame = self.window.frame()
        content = self.window.contentView().bounds()
        self.settings["window_frame"] = {
            "x": float(frame.origin.x),
            "y": float(frame.origin.y),
            "width": float(frame.size.width),
            "height": float(frame.size.height),
        }
        self.settings["window_content_size"] = {
            "width": float(content.size.width),
            "height": float(content.size.height),
        }
        save_settings(self.settings)

    def windowWillClose_(self, _notification) -> None:
        if self._hover_monitor is not None:
            try:
                NSEvent.removeMonitor_(self._hover_monitor)
            except Exception:
                pass
            self._hover_monitor = None
        self.windowDidResize_(None)

    def _need_data(self) -> NSView | None:
        if not db.list_zones():
            if not get_api_token():
                return self.empty_state("Connect Cloudflare", "Add an API token in Settings, then refresh to load zone analytics.")
            return self.empty_state("No analytics yet", "Verify the token in Settings, then click Refresh to download stats.")
        if not self._current_zone():
            return self.empty_state("Choose a zone", "Select a zone in the toolbar after the first sync.")
        return None

    def _pane_overview(self):
        empty = self._need_data()
        if empty:
            return empty
        payload = db.overview_payload(self.settings)
        http = payload.get("http") or {}
        rum = payload.get("rum") or {}
        tiles = hstack(
            [
                kpi_tile("Requests", format_int(http.get("requests")), format_delta(http.get("requests"), (payload.get("http_prev") or {}).get("requests"))),
                kpi_tile("Bandwidth", format_bytes(http.get("bytes")), format_delta(http.get("bytes"), (payload.get("http_prev") or {}).get("bytes"))),
                kpi_tile("Pageviews", format_int(rum.get("pageviews")), format_delta(rum.get("pageviews"), (payload.get("rum_prev") or {}).get("pageviews"))),
                kpi_tile("Visits", format_int(rum.get("visits") or http.get("visits")), format_delta(rum.get("visits"), (payload.get("rum_prev") or {}).get("visits"))),
                kpi_tile("5xx", format_int(http.get("status_5xx")), format_delta(http.get("status_5xx"), (payload.get("http_prev") or {}).get("status_5xx"))),
            ],
            spacing=SPACING,
        )
        series = payload.get("http_series") or []
        chart = self.make_chart(
            [row.get("requests") or 0 for row in series],
            [local_display(row.get("bucket")) for row in series],
            "line",
            "HTTP requests",
            self.chart_height(200),
        )
        rum_series = payload.get("rum_series") or []
        rum_chart = self.make_chart(
            [row.get("pageviews") or 0 for row in rum_series],
            [local_display(row.get("bucket")) for row in rum_series],
            "line",
            "RUM pageviews",
            140,
        )
        note = "Adaptive datasets are sampled. Daily HTTP rollups are exact when Cloudflare provides them."
        return vstack(self.heading_views("Overview", note) + [tiles, chart, rum_chart], spacing=SPACING)

    def _pane_traffic(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        start, end = range_bounds(self.settings.get("range_key") or "7d", self.settings.get("custom_start") or "", self.settings.get("custom_end") or "")
        series = db.http_series(zone["id"], host, start, end, "hour") or db.http_series(zone["id"], host, start, end, "day")
        hourly = [0.0] * 24
        for row in db.http_series(zone["id"], host, start, end, "hour"):
            stamp = to_display(row.get("bucket"))
            if stamp is None:
                continue
            hourly[stamp.hour] += float(row.get("requests") or 0)
        zone_label = timezone_label()
        heat = self.make_chart(hourly, [str(i) for i in range(24)], "heat", f"Hour-of-day heatmap ({zone_label})", 124)
        calendar = calendar_heatmap(
            db.weekday_hour_matrix(zone["id"], host, start, end),
            f"Weekday × hour heatmap ({zone_label})",
            max(220.0, self.chart_height(220)),
        )
        labels = [local_display(row.get("bucket")) for row in series]
        chart = self.make_chart([row.get("requests") or 0 for row in series], labels, "line", "Requests over time", 160)
        bytes_chart = self.make_chart([row.get("bytes") or 0 for row in series], labels, "bar", "Bandwidth", 120, "bytes")
        rows = [
            {
                "bucket": local_display(row.get("bucket")),
                "requests": format_int(row.get("requests")),
                "bytes": format_bytes(row.get("bytes")),
                "visits": format_int(row.get("visits")),
                "uniques": format_int(row.get("uniques")),
            }
            for row in series[-48:]
        ]
        table = self.make_data_table(
            [("bucket", "Time", 180), ("requests", "Requests", 100), ("bytes", "Bytes", 100), ("visits", "Visits", 90), ("uniques", "Uniques", 90)],
            rows,
        )
        return vstack(self.heading_views("Traffic", f"Heatmaps and charts use a green-to-red scale in {zone_label if zone_label == timezone_short() else f'{zone_label} ({timezone_short()})'}. Hover for a cursor bubble and inspector readout.") + [heat, calendar, chart, bytes_chart, table], spacing=SPACING)

    def _pane_pages(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        prefix = self.settings.get("path_prefix") or ""
        range_key = self._range_key()
        rum = db.rum_pages(zone["id"], host, range_key, prefix)
        http = db.breakdowns("http_breakdowns", zone["id"], host, range_key, "path", prefix)
        rum_rows = [{"path": row.get("path"), "pageviews": format_int(row.get("pageviews")), "visits": format_int(row.get("visits"))} for row in rum[:40]]
        http_rows = [{"path": row.get("key"), "requests": format_int(row.get("requests")), "bytes": format_bytes(row.get("bytes"))} for row in http[:40]]
        status = db.breakdowns("http_breakdowns", zone["id"], host, range_key, "status")
        status_chart = self.make_chart([row.get("requests") or 0 for row in status[:12]], [str(row.get("key")) for row in status[:12]], "bar", "Status codes", 140)
        rising = self.rising_pages(zone["id"], host, prefix)
        return vstack(
            self.heading_views("Pages", "RUM paths are visitor pageviews. HTTP paths include every edge request.")
            + [
                label("Top pages", size=15, bold=True),
                self.make_data_table([("path", "Path", 360), ("pageviews", "Pageviews", 100), ("visits", "Visits", 90)], rum_rows, "path"),
                label("Top HTTP paths", size=15, bold=True),
                self.make_data_table([("path", "Path", 360), ("requests", "Requests", 100), ("bytes", "Bytes", 100)], http_rows, "path"),
                status_chart,
                label("Rising and falling pages", size=15, bold=True),
                self.make_data_table([("path", "Path", 320), ("now", "This period", 100), ("before", "Previous", 100), ("delta", "Change", 90)], rising),
            ],
            spacing=SPACING,
        )

    def rising_pages(self, zone_id: str, host: str, prefix: str) -> list[dict]:
        current = {row.get("path"): float(row.get("pageviews") or 0) for row in db.rum_pages(zone_id, host, "7d", prefix)}
        previous = {row.get("path"): float(row.get("pageviews") or 0) for row in db.rum_pages(zone_id, host, "30d", prefix)}
        rows = []
        for path, now in current.items():
            before = previous.get(path, 0) / 4.0
            rows.append(
                {
                    "path": path,
                    "now": format_int(now),
                    "before": format_int(before),
                    "delta": format_delta(now, before),
                    "_sort": now - before,
                }
            )
        rows.sort(key=lambda item: item["_sort"], reverse=True)
        for row in rows:
            row.pop("_sort", None)
        return rows[:20]

    def _pane_hosts(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        start, end = range_bounds(self.settings.get("range_key") or "7d")
        rows = []
        for item in db.host_totals(zone["id"], self._range_key(), start, end):
            rows.append(
                {
                    "hostname": item["hostname"],
                    "requests": format_int(item["requests"]),
                    "bytes": format_bytes(item["bytes"]),
                    "pageviews": format_int(item["pageviews"]),
                    "visits": format_int(item["visits"]),
                }
            )
        chart = self.make_chart(
            [float(str(row["requests"]).replace(",", "") or 0) for row in rows[:12]],
            [row["hostname"] for row in rows[:12]],
            "bar",
            "Requests by host",
        )
        return vstack(
            self.heading_views("Hosts", "Compare the apex domain with subdomains discovered from HTTP and RUM.")
            + [chart, self.make_data_table([("hostname", "Host", 240), ("requests", "Requests", 100), ("bytes", "Bytes", 100), ("pageviews", "Pageviews", 100), ("visits", "Visits", 90)], rows, "host")],
            spacing=SPACING,
        )

    def _pane_audience(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        range_key = self._range_key()
        blocks = self.heading_views("Audience", "Country, device, browser, and OS from Web Analytics, with HTTP fallbacks.")
        for title, dim, _source in (
            ("Countries", "country", "rum"),
            ("Devices", "device", "rum"),
            ("Browsers", "browser", "rum"),
            ("Operating systems", "os", "rum"),
        ):
            rows = db.breakdowns("rum_breakdowns", zone["id"], host, range_key, dim)
            if not rows and dim in ("country", "device"):
                http_dim = "country" if dim == "country" else "device"
                http_rows = db.breakdowns("http_breakdowns", zone["id"], host, range_key, http_dim)
                table_rows = [
                    {
                        "name": country_label(row.get("key")) if dim == "country" else row.get("key"),
                        "value": format_int(row.get("requests")),
                    }
                    for row in http_rows[:20]
                ]
            else:
                table_rows = [
                    {
                        "name": country_label(row.get("key")) if dim == "country" else row.get("key"),
                        "value": format_int(row.get("pageviews")),
                    }
                    for row in rows[:20]
                ]
            blocks.append(label(title, size=15, bold=True))
            blocks.append(self.make_data_table([("name", "Name", 280), ("value", "Count", 100)], table_rows, "country" if dim == "country" else dim))
        return vstack(blocks, spacing=SPACING)

    def _pane_map(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        range_key = self._range_key()
        countries = db.breakdowns("http_breakdowns", zone["id"], host, range_key, "country")
        probes = run_probes(zone["id"], host, range_key)
        board = TrafficMapView.alloc().initWithFrame_(NSMakeRect(0, 0, 800, 420))
        board.setOwner_(self)
        board.setCountries_alert_(countries, probes.get("alert_countries") or [])
        pane_width = max(560.0, float(self.scroll.contentSize().width) - 8) if getattr(self, "scroll", None) is not None else 800.0
        # Keep the map tall enough for a full-width 2:1 world, without stretching it.
        board.heightAnchor().constraintEqualToConstant_(max(300.0, min(520.0, pane_width * 0.52))).setActive_(True)
        rows = [
            {
                "code": row.get("key"),
                "country": country_name(row.get("key")),
                "requests": format_int(row.get("requests")),
                "bytes": format_bytes(row.get("bytes")),
            }
            for row in countries[:40]
        ]
        return vstack(
            self.heading_views("Map", "World map with country borders and reference lines. Fill uses a green-to-red scale. A soft outline marks firewall countries. Hover a country for details.")
            + [board, self.make_data_table([("code", "Code", 60), ("country", "Country", 220), ("requests", "Requests", 100), ("bytes", "Bytes", 100)], rows, "country")],
            spacing=SPACING,
        )

    def _pane_investigate(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        probes = run_probes(zone["id"], host, self._range_key())
        findings = probes.get("findings") or [{"severity": "low", "probe": "No high-signal probes", "detail": "No scanner, origin-error, or secret-path cluster stood out in this range."}]
        return vstack(
            self.heading_views("Investigate", "Probes for scanners, secret paths, origin errors, methods, colo mix, firewall clusters, heavy bandwidth, and odd DNS names. Select a row for details.")
            + [
                self.make_data_table([("severity", "Severity", 80), ("probe", "Probe", 200), ("detail", "Detail", 420)], findings, "probe"),
                label("Secret and admin paths", size=15, bold=True),
                self.make_data_table([("path", "Path", 320), ("requests", "Requests", 90), ("bytes", "Bytes", 90), ("share", "Share", 70)], probes.get("probe_paths") or [], "probe"),
                label("Error and origin status", size=15, bold=True),
                self.make_data_table([("status", "Status", 80), ("requests", "Requests", 90), ("bytes", "Bytes", 90), ("share", "Share", 70)], probes.get("errors") or [], "status"),
                label("ASN, colo, method, and protocol", size=15, bold=True),
                self.make_data_table([("asn", "ASN", 140), ("requests", "Requests", 90), ("bytes", "Bytes", 90)], probes.get("asns") or [], "asn"),
                self.make_data_table([("colo", "Colo", 100), ("requests", "Requests", 90)], probes.get("colos") or [], "colo"),
                self.make_data_table([("method", "Method", 100), ("requests", "Requests", 90)], probes.get("methods") or [], "method"),
                self.make_data_table([("protocol", "Protocol", 120), ("requests", "Requests", 90)], probes.get("protocols") or [], "protocol"),
                label("Firewall clusters", size=15, bold=True),
                self.make_data_table(
                    [("country", "Country", 220), ("events", "Events", 80)],
                    [
                        {"country": country_label(row.get("country")), "events": row.get("events"), "_code": row.get("country")}
                        for row in (probes.get("firewall_country") or [])
                    ],
                    "country",
                ),
                self.make_data_table([("path", "Path", 280), ("events", "Events", 80)], probes.get("firewall_paths") or [], "firewall"),
                self.make_data_table([("agent", "User agent", 360), ("events", "Events", 80)], probes.get("firewall_ua") or [], "firewall"),
                label("Bandwidth-heavy paths", size=15, bold=True),
                self.make_data_table([("path", "Path", 320), ("bytes", "Bytes", 100), ("requests", "Requests", 90)], probes.get("heavy_paths") or [], "path"),
                label("Unusual DNS names", size=15, bold=True),
                self.make_data_table([("name", "Name", 360), ("queries", "Queries", 90)], probes.get("dns_odd") or [], "dns"),
            ],
            spacing=SPACING,
        )

    def _pane_referrers(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        rows = db.breakdowns("rum_breakdowns", zone["id"], host, self._range_key(), "referrer")
        table_rows = [{"referrer": row.get("key"), "pageviews": format_int(row.get("pageviews")), "visits": format_int(row.get("visits"))} for row in rows[:40]]
        chart = self.make_chart([row.get("pageviews") or 0 for row in rows[:12]], [str(row.get("key") or "") for row in rows[:12]], "bar", "Top referrers")
        return vstack(self.heading_views("Referrers", "Where visits came from. Direct traffic is labeled (direct).") + [chart, self.make_data_table([("referrer", "Referrer", 320), ("pageviews", "Pageviews", 100), ("visits", "Visits", 90)], table_rows)], spacing=SPACING)

    def _pane_performance(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        rows = db.web_vitals_rows(zone["id"], host, self._range_key(), self.settings.get("path_prefix") or "")
        if not rows:
            return vstack(self.heading_views("Performance", "No Core Web Vitals yet. Enable Web Analytics / RUM on the zone, then refresh."), spacing=SPACING)
        site = rows[0]
        tiles = hstack(
            [
                kpi_tile("LCP P75", format_ms_from_us(site.get("lcp_p75")), cwv_rating("lcp", site.get("lcp_p75"))),
                kpi_tile("INP P75", format_ms_from_us(site.get("inp_p75")), cwv_rating("inp", site.get("inp_p75"))),
                kpi_tile("CLS P75", format_cls(site.get("cls_p75")), cwv_rating("cls", site.get("cls_p75"))),
                kpi_tile("TTFB P75", format_ms_from_us(site.get("ttfb_p75")), cwv_rating("ttfb", site.get("ttfb_p75"))),
            ],
            spacing=SPACING,
        )
        table_rows = []
        for row in rows[:30]:
            table_rows.append(
                {
                    "path": row.get("path"),
                    "lcp": format_ms_from_us(row.get("lcp_p75")),
                    "inp": format_ms_from_us(row.get("inp_p75")),
                    "cls": format_cls(row.get("cls_p75")),
                    "ttfb": format_ms_from_us(row.get("ttfb_p75")),
                    "rating": cwv_rating("lcp", row.get("lcp_p75")),
                }
            )
        detail = wrapping_label(
            f"LCP sub-parts P50: TTFB {format_ms_from_us(site.get('lcp_ttfb_p50'))}, resource delay {format_ms_from_us(site.get('lcp_resource_load_delay_p50'))}, download {format_ms_from_us(site.get('lcp_resource_load_time_p50'))}, render {format_ms_from_us(site.get('lcp_element_render_delay_p50'))}. INP: input {format_ms_from_us(site.get('inp_input_delay_p50'))}, processing {format_ms_from_us(site.get('inp_processing_duration_p50'))}, presentation {format_ms_from_us(site.get('inp_presentation_delay_p50'))}. TCP {format_ms_from_us(site.get('connection_p50'))}, TLS {format_ms_from_us(site.get('tls_p50'))}.",
            size=12,
            secondary=True,
        )
        return vstack(self.heading_views("Performance", "Core Web Vitals use P75. Timing values from Cloudflare are microseconds.") + [tiles, detail, self.make_data_table([("path", "Path", 280), ("lcp", "LCP", 80), ("inp", "INP", 80), ("cls", "CLS", 70), ("ttfb", "TTFB", 80), ("rating", "LCP rating", 110)], table_rows)], spacing=SPACING)

    def _pane_cache(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        rows = db.breakdowns("http_breakdowns", zone["id"], host, self._range_key(), "cache")
        total = sum(float(row.get("requests") or 0) for row in rows) or 1
        hits = sum(float(row.get("requests") or 0) for row in rows if str(row.get("key") or "").lower() == "hit")
        tiles = hstack(
            [
                kpi_tile("Hit ratio", format_percent(hits / total), ""),
                kpi_tile("Cache hits", format_int(hits), ""),
                kpi_tile("All requests", format_int(total), ""),
            ],
            spacing=SPACING,
        )
        chart = self.make_chart([row.get("requests") or 0 for row in rows], [str(row.get("key") or "") for row in rows], "bar", "Cache status")
        table_rows = [{"status": row.get("key"), "requests": format_int(row.get("requests")), "bytes": format_bytes(row.get("bytes"))} for row in rows]
        return vstack(self.heading_views("Cache", "Edge cache status for the selected range.") + [tiles, chart, self.make_data_table([("status", "Status", 160), ("requests", "Requests", 100), ("bytes", "Bytes", 100)], table_rows)], spacing=SPACING)

    def _pane_security(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        range_key = self._range_key()
        actions = db.firewall_rows(zone["id"], host, range_key, "action")
        rules = db.firewall_rows(zone["id"], host, range_key, "rule")
        chart = self.make_chart([row.get("events") or 0 for row in actions], [str(row.get("key") or "") for row in actions], "bar", "Firewall actions")
        events = db.firewall_events(zone["id"], host, 60)
        event_rows = [
            {
                "time": local_display(row.get("datetime")),
                "action": row.get("action"),
                "host": row.get("host"),
                "path": row.get("path"),
                "country": country_label(row.get("country")),
                "rule": row.get("rule_id"),
            }
            for row in events
        ]
        status = db.breakdowns("http_breakdowns", zone["id"], host, range_key, "status")
        blocked = [row for row in status if str(row.get("key")) in {"403", "429", "503"}]
        return vstack(
            self.heading_views("Security", "Firewall events, top rules, and 403/429 responses. Client IPs stay hidden unless enabled in Settings.")
            + [
                chart,
                self.make_data_table([("action", "Action", 140), ("events", "Events", 90)], [{"action": row.get("key"), "events": format_int(row.get("events"))} for row in actions]),
                label("Top rules", size=15, bold=True),
                self.make_data_table([("rule", "Rule", 280), ("events", "Events", 90)], [{"rule": row.get("key"), "events": format_int(row.get("events"))} for row in rules[:20]]),
                label("403 / 429 / 503", size=15, bold=True),
                self.make_data_table([("status", "Status", 100), ("requests", "Requests", 100)], [{"status": row.get("key"), "requests": format_int(row.get("requests"))} for row in blocked]),
                label("Recent events", size=15, bold=True),
                self.make_data_table([("time", "Time", 150), ("action", "Action", 90), ("host", "Host", 140), ("path", "Path", 180), ("country", "Country", 180), ("rule", "Rule", 120)], event_rows),
            ],
            spacing=SPACING,
        )

    def _pane_dns(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        start, end = range_bounds(self.settings.get("range_key") or "7d")
        series = db.dns_series(zone["id"], start, end)
        chart = self.make_chart([row.get("queries") or 0 for row in series], [local_display(row.get("bucket")) for row in series], "line", "DNS queries")
        range_key = self._range_key()
        names = db.dns_breakdown_rows(zone["id"], range_key, "query")
        types = db.dns_breakdown_rows(zone["id"], range_key, "type")
        rcodes = db.dns_breakdown_rows(zone["id"], range_key, "rcode")
        return vstack(
            self.heading_views("DNS", "Authoritative DNS query volume and response codes.")
            + [
                chart,
                label("Top names", size=15, bold=True),
                self.make_data_table([("name", "Name", 320), ("queries", "Queries", 100)], [{"name": row.get("key"), "queries": format_int(row.get("queries"))} for row in names[:20]]),
                label("Query types", size=15, bold=True),
                self.make_data_table([("name", "Type", 160), ("queries", "Queries", 100)], [{"name": row.get("key"), "queries": format_int(row.get("queries"))} for row in types]),
                label("Response codes", size=15, bold=True),
                self.make_data_table([("name", "Code", 160), ("queries", "Queries", 100)], [{"name": row.get("key"), "queries": format_int(row.get("queries"))} for row in rcodes]),
            ],
            spacing=SPACING,
        )

    def _pane_workers(self):
        empty = self._need_data()
        if empty:
            return empty
        if not self.settings.get("workers_enabled"):
            return vstack(self.heading_views("Workers", "No Worker analytics were returned for this account. This pane stays available when Cloudflare enables the dataset."), spacing=SPACING)
        rows = db.worker_rows(self.settings.get("account_id") or "", self._range_key())
        table_rows = [
            {
                "script": row.get("script_name"),
                "requests": format_int(row.get("requests")),
                "errors": format_int(row.get("errors")),
                "cpu": format_int(row.get("cpu_p50")),
                "wall": format_int(row.get("wall_p50")),
            }
            for row in rows
        ]
        chart = self.make_chart([row.get("requests") or 0 for row in rows[:12]], [str(row.get("script_name") or "") for row in rows[:12]], "bar", "Worker requests")
        return vstack(self.heading_views("Workers", "Invocations, errors, and CPU/wall time percentiles.") + [chart, self.make_data_table([("script", "Script", 240), ("requests", "Requests", 100), ("errors", "Errors", 80), ("cpu", "CPU P50", 90), ("wall", "Wall P50", 90)], table_rows)], spacing=SPACING)

    def _pane_compare(self):
        empty = self._need_data()
        if empty:
            return empty
        zone = self._current_zone()
        host = self.settings.get("selected_host") or ""
        start, end = range_bounds(self.settings.get("range_key") or "7d")
        prev_start, prev_end = db.previous_window(start, end)
        current = db.sum_http(zone["id"], host, start, end)
        previous = db.sum_http(zone["id"], host, prev_start, prev_end)
        rum_now = db.sum_rum(zone["id"], host, start, end)
        rum_prev = db.sum_rum(zone["id"], host, prev_start, prev_end)
        rows = [
            {"metric": "Requests", "current": format_int(current.get("requests")), "previous": format_int(previous.get("requests")), "delta": format_delta(current.get("requests"), previous.get("requests"))},
            {"metric": "Bandwidth", "current": format_bytes(current.get("bytes")), "previous": format_bytes(previous.get("bytes")), "delta": format_delta(current.get("bytes"), previous.get("bytes"))},
            {"metric": "Pageviews", "current": format_int(rum_now.get("pageviews")), "previous": format_int(rum_prev.get("pageviews")), "delta": format_delta(rum_now.get("pageviews"), rum_prev.get("pageviews"))},
            {"metric": "Visits", "current": format_int(rum_now.get("visits")), "previous": format_int(rum_prev.get("visits")), "delta": format_delta(rum_now.get("visits"), rum_prev.get("visits"))},
        ]
        hosts = db.host_totals(zone["id"], self._range_key(), start, end)[:2]
        host_note = "Pick a host in the toolbar to compare that hostname with the previous period of the same length."
        if len(hosts) >= 2 and not host:
            host_note = f"Top hosts this period: {hosts[0]['hostname']} ({format_int(hosts[0]['requests'])} requests) and {hosts[1]['hostname']} ({format_int(hosts[1]['requests'])} requests)."
        return vstack(self.heading_views("Compare", host_note) + [self.make_data_table([("metric", "Metric", 140), ("current", "Current", 120), ("previous", "Previous", 120), ("delta", "Change", 90)], rows)], spacing=SPACING)

    def _pane_insights(self):
        empty = self._need_data()
        if empty:
            return empty
        analysis = None
        if ANALYSIS_PATH.exists():
            try:
                analysis = json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                analysis = None
        blocks = self.heading_views("Insights", "Local anomalies plus the latest AI analysis written to latest-analysis.json.")
        anomalies = db.anomaly_rows()
        blocks.append(label("Anomalies", size=15, bold=True))
        blocks.append(
            self.make_data_table(
                [("severity", "Severity", 80), ("title", "Title", 280), ("detail", "Detail", 360)],
                [{"severity": row.get("severity"), "title": row.get("title"), "detail": row.get("detail")} for row in anomalies],
            )
        )
        blocks.append(label("AI analysis", size=15, bold=True))
        if not analysis:
            blocks.append(wrapping_label("No analysis file yet. Point an AI routine at the paths in Settings → AI Briefing.", size=13, secondary=True))
        else:
            blocks.append(wrapping_label(str(analysis.get("summary") or "Analysis loaded."), size=13))
            findings = analysis.get("findings") or []
            blocks.append(
                self.make_data_table(
                    [("severity", "Severity", 80), ("title", "Finding", 220), ("detail", "Detail", 380)],
                    [
                        {
                            "severity": item.get("severity") if isinstance(item, dict) else "",
                            "title": item.get("title") if isinstance(item, dict) else str(item),
                            "detail": item.get("detail") if isinstance(item, dict) else "",
                        }
                        for item in findings
                    ],
                )
            )
            actions = analysis.get("actions") or []
            if actions:
                blocks.append(wrapping_label("Actions: " + "; ".join(str(item) for item in actions), size=12, secondary=True))
        return vstack(blocks, spacing=SPACING)

    def _pane_library(self):
        views = self.settings.get("saved_views") or []
        syncs = db.list_sync_runs(30)
        exports = sorted(Path(store_exports()).glob("*"), reverse=True)[:20]
        return vstack(
            self.heading_views("Library", "Saved views, exports, and the sync log.")
            + [
                label("Saved views", size=15, bold=True),
                self.make_data_table(
                    [("name", "Name", 180), ("zone", "Zone", 160), ("host", "Host", 160), ("range", "Range", 80)],
                    [
                        {
                            "name": item.get("name"),
                            "zone": item.get("zone_name"),
                            "host": item.get("host") or "All hosts",
                            "range": item.get("range_key"),
                        }
                        for item in views
                    ],
                ),
                rounded_button("Apply First Saved View", self, "applySavedView:"),
                label("Exports", size=15, bold=True),
                self.make_data_table([("name", "File", 420)], [{"name": path.name} for path in exports]),
                rounded_button("Show Exports in Finder", self, "revealExports:"),
                label("Sync log", size=15, bold=True),
                self.make_data_table(
                    [("started", "Started", 160), ("status", "Status", 80), ("notes", "Notes", 360)],
                    [
                        {
                            "started": local_display(row.get("started_at")),
                            "status": row.get("status"),
                            "notes": (row.get("error") or row.get("notes") or "")[:180],
                        }
                        for row in syncs
                    ],
                ),
            ],
            spacing=SPACING,
        )

    def _watch_analysis(self) -> None:
        self.analysis_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            4.0, self, "checkAnalysis:", None, True
        )

    @objc.IBAction
    def checkAnalysis_(self, _timer) -> None:
        if not ANALYSIS_PATH.exists():
            return
        mtime = ANALYSIS_PATH.stat().st_mtime
        if mtime != self.analysis_mtime:
            self.analysis_mtime = mtime
            load_analysis()
            if SECTIONS[self.section][0] == "Insights":
                self.render_pane()
            self.status_label.setStringValue_("AI analysis updated.")

    @objc.IBAction
    def filtersChanged_(self, _sender) -> None:
        if getattr(self, "_reloading_filters", False):
            return
        zones = db.list_zones()
        zone_name = str(self.zone_popup.titleOfSelectedItem() or "")
        match = next((zone for zone in zones if zone["name"] == zone_name), None)
        if match:
            self.settings["selected_zone_id"] = match["id"]
        host = str(self.host_popup.titleOfSelectedItem() or "")
        self.settings["selected_host"] = "" if host in ("", "All hosts") else host
        self.settings["path_prefix"] = str(self.path_field.stringValue() or "")
        save_settings(self.settings)
        self._reload_hosts()
        self.render_pane()

    @objc.IBAction
    def timezoneChanged_(self, _sender) -> None:
        if getattr(self, "_reloading_filters", False):
            return
        title = str(self.timezone_popup.titleOfSelectedItem() or "")
        match = next((key for key, label in TIMEZONE_CHOICES if label == title), "local")
        self.settings["timezone"] = match
        set_display_timezone(match)
        save_settings(self.settings)
        self.render_pane()

    @objc.IBAction
    def rangeChanged_(self, _sender) -> None:
        if getattr(self, "_reloading_filters", False):
            return
        index = int(self.range_control.selectedSegment())
        self.settings["range_key"] = RANGE_KEYS[index] if 0 <= index < len(RANGE_KEYS) else "7d"
        save_settings(self.settings)
        self.render_pane()

    @objc.IBAction
    def refresh_(self, _sender) -> None:
        if self.busy:
            return
        if not get_api_token():
            self.openSettings_(None)
            return
        self.busy = True
        self.progress.setHidden_(False)
        self.progress.startAnimation_(None)
        self.status_label.setStringValue_("Refreshing Cloudflare stats…")

        def work():
            try:
                result = sync_all(progress=lambda message: AppHelper.callAfter(self.status_label.setStringValue_, message))
                AppHelper.callAfter(self.sync_done, result, None)
            except Exception as exc:  # noqa: BLE001
                AppHelper.callAfter(self.sync_done, None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def sync_done(self, result, error) -> None:
        self.busy = False
        self.progress.stopAnimation_(None)
        self.progress.setHidden_(True)
        if error:
            self.status_label.setStringValue_(error)
            alert = NSAlert.alloc().init()
            alert.setMessageText_("Sync failed")
            alert.setInformativeText_(error)
            alert.runModal()
            return
        notes = result.get("notes") or []
        extra = f" {len(notes)} dataset notes." if notes else ""
        self.status_label.setStringValue_(f"Sync {result.get('status')}.{extra}")
        self.reload_filters()
        self.render_pane()

    @objc.IBAction
    def export_(self, _sender) -> None:
        payload = db.overview_payload(self.settings)
        json_path = export_json("overview", payload)
        series = payload.get("http_series") or []
        csv_path = export_csv("http-series", series or [{"bucket": "", "requests": 0}])
        briefing = write_briefing(self.settings)
        export_json("briefing", briefing)
        self.status_label.setStringValue_(f"Exported {json_path.name} and {csv_path.name}.")

    @objc.IBAction
    def copyBriefing_(self, _sender) -> None:
        briefing = write_briefing(self.settings)
        pasteboard = NSPasteboard.generalPasteboard()
        pasteboard.clearContents()
        pasteboard.setString_forType_(json.dumps(briefing, indent=2), NSPasteboardTypeString)
        self.status_label.setStringValue_("Briefing copied.")

    @objc.IBAction
    def openSettings_(self, _sender) -> None:
        if self.settings_controller is None:
            self.settings_controller = SettingsController.alloc().initWithSettings_onSave_(
                self.settings, self.settings_saved
            )
        self.settings_controller.show()

    def settings_saved(self, settings) -> None:
        self.settings = settings
        self.reload_filters()
        self.render_pane()

    @objc.IBAction
    def saveView_(self, _sender) -> None:
        zone = self._current_zone() or {}
        views = list(self.settings.get("saved_views") or [])
        views.insert(
            0,
            {
                "name": f"{zone.get('name') or 'Zone'} {self.settings.get('range_key')}",
                "zone_id": zone.get("id"),
                "zone_name": zone.get("name"),
                "host": self.settings.get("selected_host") or "",
                "range_key": self.settings.get("range_key"),
                "path_prefix": self.settings.get("path_prefix") or "",
            },
        )
        self.settings["saved_views"] = views[:20]
        save_settings(self.settings)
        self.status_label.setStringValue_("Saved current view.")

    @objc.IBAction
    def applySavedView_(self, _sender) -> None:
        views = self.settings.get("saved_views") or []
        if not views:
            return
        view = views[0]
        self.settings["selected_zone_id"] = view.get("zone_id") or self.settings.get("selected_zone_id")
        self.settings["selected_host"] = view.get("host") or ""
        self.settings["range_key"] = view.get("range_key") or "7d"
        self.settings["path_prefix"] = view.get("path_prefix") or ""
        save_settings(self.settings)
        self.reload_filters()
        self.render_pane()

    @objc.IBAction
    def revealExports_(self, _sender) -> None:
        from .store import EXPORTS_DIR, ensure_dirs

        ensure_dirs()
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(EXPORTS_DIR)))

    @objc.IBAction
    def showSectionTag_(self, sender) -> None:
        self.show_section(int(sender.tag()))


def store_exports() -> str:
    from .store import EXPORTS_DIR, ensure_dirs

    ensure_dirs()
    return str(EXPORTS_DIR)
