"""Native macOS application entry."""

from __future__ import annotations

import os
from pathlib import Path

import objc
from AppKit import (
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSBitmapImageRep,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSPNGFileType,
)
from Foundation import NSObject
from PyObjCTools import AppHelper

from .window import SECTIONS, MainWindowController


def _capture(window):
    """PNG of the window including real compositing (needs no Screen Recording for own windows)."""
    try:
        import Quartz

        image = Quartz.CGWindowListCreateImage(
            Quartz.CGRectNull,
            Quartz.kCGWindowListOptionIncludingWindow,
            window.windowNumber(),
            Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageBestResolution,
        )
        if image is not None:
            rep = NSBitmapImageRep.alloc().initWithCGImage_(image)
            return rep.representationUsingType_properties_(NSPNGFileType, None)
    except Exception:  # noqa: BLE001 - fall back to an offscreen render
        pass
    view = window.contentView().superview() or window.contentView()
    rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
    return rep.representationUsingType_properties_(NSPNGFileType, None)


class AppDelegate(NSObject):
    def applicationDidFinishLaunching_(self, _notification) -> None:
        icon_path = Path(__file__).resolve().parent / "assets" / "AppIcon.icns"
        icon = NSImage.alloc().initWithContentsOfFile_(str(icon_path))
        if icon is not None:
            NSApp.setApplicationIconImage_(icon)
        self.controller = MainWindowController.alloc().init()
        self.controller.show()
        NSApp.activateIgnoringOtherApps_(True)
        shots = os.environ.get("CFSTATS_SCREENSHOTS")
        if shots:
            self.shot_dir = Path(shots)
            self.shot_dir.mkdir(parents=True, exist_ok=True)
            self.shot_index = 0
            if hasattr(NSApp, "activate"):
                NSApp.activate()
            self.controller.window.makeKeyAndOrderFront_(None)
            self.performSelector_withObject_afterDelay_("takeShot:", None, 2.0)

    def takeShot_(self, _arg) -> None:
        """Dev hook: render each section and capture the window (CFSTATS_SCREENSHOTS=dir)."""
        window = self.controller.window
        if self.shot_index > 0:
            title = SECTIONS[self.shot_index - 1][0].lower()
            data = _capture(window)
            (self.shot_dir / f"{self.shot_index:02d}-{title}.png").write_bytes(bytes(data))
        if self.shot_index >= len(SECTIONS):
            NSApp.terminate_(None)
            return
        self.controller.show_section(self.shot_index)
        self.shot_index += 1
        self.performSelector_withObject_afterDelay_("takeShot:", None, 1.5)

    def applicationShouldTerminateAfterLastWindowClosed_(self, _app) -> bool:
        return True

    @objc.IBAction
    def openSettings_(self, sender) -> None:
        self.controller.openSettings_(sender)

    @objc.IBAction
    def refresh_(self, sender) -> None:
        self.controller.refresh_(sender)

    @objc.IBAction
    def export_(self, sender) -> None:
        self.controller.export_(sender)

    @objc.IBAction
    def copyBriefing_(self, sender) -> None:
        self.controller.copyBriefing_(sender)

    @objc.IBAction
    def showSection_(self, sender) -> None:
        self.controller.show_section(int(sender.tag()))


def _menu_item(title: str, action: str | None, key: str = "", target=None, tag: int | None = None) -> NSMenuItem:
    item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
    if target is not None:
        item.setTarget_(target)
    if tag is not None:
        item.setTag_(tag)
    return item


def build_menu(delegate: AppDelegate) -> None:
    menubar = NSMenu.alloc().init()

    app_item = NSMenuItem.alloc().init()
    menubar.addItem_(app_item)
    app_menu = NSMenu.alloc().init()
    app_menu.addItem_(_menu_item("About CF Domain Stats", "orderFrontStandardAboutPanel:", ""))
    app_menu.addItem_(NSMenuItem.separatorItem())
    app_menu.addItem_(_menu_item("Settings…", "openSettings:", ",", delegate))
    app_menu.addItem_(NSMenuItem.separatorItem())
    app_menu.addItem_(_menu_item("Hide CF Domain Stats", "hide:", "h"))
    app_menu.addItem_(_menu_item("Hide Others", "hideOtherApplications:", "h"))
    app_menu.addItem_(_menu_item("Show All", "unhideAllApplications:", ""))
    app_menu.addItem_(NSMenuItem.separatorItem())
    app_menu.addItem_(_menu_item("Quit CF Domain Stats", "terminate:", "q"))
    app_item.setSubmenu_(app_menu)

    file_item = NSMenuItem.alloc().init()
    menubar.addItem_(file_item)
    file_menu = NSMenu.alloc().initWithTitle_("File")
    file_menu.addItem_(_menu_item("Refresh", "refresh:", "r", delegate))
    file_menu.addItem_(_menu_item("Export…", "export:", "e", delegate))
    file_menu.addItem_(_menu_item("Copy Briefing", "copyBriefing:", "C", delegate))
    file_menu.addItem_(NSMenuItem.separatorItem())
    file_menu.addItem_(_menu_item("Close", "performClose:", "w"))
    file_item.setSubmenu_(file_menu)

    edit_item = NSMenuItem.alloc().init()
    menubar.addItem_(edit_item)
    edit_menu = NSMenu.alloc().initWithTitle_("Edit")
    edit_menu.addItem_(_menu_item("Undo", "undo:", "z"))
    edit_menu.addItem_(_menu_item("Redo", "redo:", "Z"))
    edit_menu.addItem_(NSMenuItem.separatorItem())
    edit_menu.addItem_(_menu_item("Cut", "cut:", "x"))
    edit_menu.addItem_(_menu_item("Copy", "copy:", "c"))
    edit_menu.addItem_(_menu_item("Paste", "paste:", "v"))
    edit_menu.addItem_(_menu_item("Select All", "selectAll:", "a"))
    edit_item.setSubmenu_(edit_menu)

    view_item = NSMenuItem.alloc().init()
    menubar.addItem_(view_item)
    view_menu = NSMenu.alloc().initWithTitle_("View")
    for index, (title, _symbol) in enumerate(SECTIONS):
        key = str(index + 1) if index < 9 else ""
        view_menu.addItem_(_menu_item(title, "showSection:", key, delegate, index))
    view_item.setSubmenu_(view_menu)

    window_item = NSMenuItem.alloc().init()
    menubar.addItem_(window_item)
    window_menu = NSMenu.alloc().initWithTitle_("Window")
    window_menu.addItem_(_menu_item("Minimize", "performMiniaturize:", "m"))
    window_menu.addItem_(_menu_item("Zoom", "performZoom:", ""))
    window_item.setSubmenu_(window_menu)
    NSApp.setWindowsMenu_(window_menu)

    help_item = NSMenuItem.alloc().init()
    menubar.addItem_(help_item)
    help_menu = NSMenu.alloc().initWithTitle_("Help")
    help_menu.addItem_(_menu_item("CF Domain Stats Help", "showHelp:", "?"))
    help_item.setSubmenu_(help_menu)

    NSApp.setMainMenu_(menubar)


def main() -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    delegate = AppDelegate.alloc().init()
    app.setDelegate_(delegate)
    build_menu(delegate)
    AppHelper.runEventLoop()
