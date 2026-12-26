"""Settings window for token, sync, privacy, and AI briefing paths."""

from __future__ import annotations

import objc
from AppKit import (
    NSAlert,
    NSBackingStoreBuffered,
    NSMakeRect,
    NSTabView,
    NSTabViewItem,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskTitled,
    NSWorkspace,
)
from Foundation import NSURL, NSObject

from . import keychain, store
from .cloudflare import CloudflareClient, CloudflareError
from .launchagent import apply_from_settings
from .sync import discover
from .ui_helpers import (
    MARGIN,
    SPACING,
    checkbox,
    form_grid,
    form_label,
    hstack,
    rounded_button,
    secure_field,
    text_field,
    wrapping_label,
)


class SettingsController(NSObject):
    def initWithSettings_onSave_(self, settings, on_save):
        self = objc.super(SettingsController, self).init()
        if self is None:
            return None
        self.settings = dict(settings)
        self.on_save = on_save
        self.window = None
        self._build()
        self.load_from_settings()
        return self

    def _build(self) -> None:
        style = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 620, 460),
            style,
            NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("Settings")
        window.setReleasedWhenClosed_(False)
        window.setDelegate_(self)
        window.center()
        content = window.contentView()
        tabs = NSTabView.alloc().initWithFrame_(NSMakeRect(0, 0, 620, 460))
        tabs.setTranslatesAutoresizingMaskIntoConstraints_(False)
        tabs.addTabViewItem_(self.makeTab_view_("Cloudflare", self._build_cloudflare()))
        tabs.addTabViewItem_(self.makeTab_view_("Sync", self._build_sync()))
        tabs.addTabViewItem_(self.makeTab_view_("Privacy", self._build_privacy()))
        tabs.addTabViewItem_(self.makeTab_view_("AI Briefing", self._build_briefing()))
        content.addSubview_(tabs)
        tabs.leadingAnchor().constraintEqualToAnchor_constant_(content.leadingAnchor(), 12).setActive_(True)
        tabs.trailingAnchor().constraintEqualToAnchor_constant_(content.trailingAnchor(), -12).setActive_(True)
        tabs.topAnchor().constraintEqualToAnchor_constant_(content.topAnchor(), 12).setActive_(True)
        tabs.bottomAnchor().constraintEqualToAnchor_constant_(content.bottomAnchor(), -12).setActive_(True)
        self.tabs = tabs
        self.window = window

    def makeTab_view_(self, title: str, view) -> NSTabViewItem:
        item = NSTabViewItem.alloc().initWithIdentifier_(title.lower())
        item.setLabel_(title)
        item.setView_(view)
        return item

    def _pane(self) -> NSView:
        pane = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 580, 380))
        pane.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return pane

    def placeGrid_note_(self, pane, grid, note=None) -> None:
        pane.addSubview_(grid)
        grid.leadingAnchor().constraintEqualToAnchor_constant_(pane.leadingAnchor(), MARGIN).setActive_(True)
        grid.trailingAnchor().constraintLessThanOrEqualToAnchor_constant_(pane.trailingAnchor(), -MARGIN).setActive_(True)
        grid.topAnchor().constraintEqualToAnchor_constant_(pane.topAnchor(), MARGIN).setActive_(True)
        if note is not None:
            pane.addSubview_(note)
            note.leadingAnchor().constraintEqualToAnchor_(grid.leadingAnchor()).setActive_(True)
            note.trailingAnchor().constraintEqualToAnchor_constant_(pane.trailingAnchor(), -MARGIN).setActive_(True)
            note.topAnchor().constraintEqualToAnchor_constant_(grid.bottomAnchor(), SPACING).setActive_(True)

    def _build_cloudflare(self):
        pane = self._pane()
        self.token_field = secure_field("Cloudflare API token")
        self.account_label = wrapping_label("No account loaded.", size=12, secondary=True)
        verify = rounded_button("Verify Token", self, "verifyToken:")
        grid = form_grid(
            [
                [form_label("API token:"), self.token_field],
                [form_label("Account:"), self.account_label],
                [form_label(""), verify],
            ]
        )
        note = wrapping_label(
            "Create a token with Zone Read, Zone Analytics Read, Account Analytics Read, and Account Settings Read. The token stays in Keychain.",
            size=11,
            secondary=True,
        )
        note.setPreferredMaxLayoutWidth_(520)
        self.placeGrid_note_(pane, grid, note)
        self.status_label = wrapping_label("", size=11, secondary=True)
        pane.addSubview_(self.status_label)
        self.status_label.leadingAnchor().constraintEqualToAnchor_(grid.leadingAnchor()).setActive_(True)
        self.status_label.trailingAnchor().constraintEqualToAnchor_constant_(pane.trailingAnchor(), -MARGIN).setActive_(True)
        self.status_label.topAnchor().constraintEqualToAnchor_constant_(note.bottomAnchor(), SPACING).setActive_(True)
        self.token_field.widthAnchor().constraintGreaterThanOrEqualToConstant_(320).setActive_(True)
        return pane

    def _build_sync(self):
        pane = self._pane()
        self.refresh_field = text_field("", "60")
        self.agent_check = checkbox("Refresh in the background with a LaunchAgent", self, "noop:")
        self.sync_fail_check = checkbox("Notify when sync fails", self, "noop:")
        self.anomaly_check = checkbox("Notify on high-severity anomalies", self, "noop:")
        grid = form_grid(
            [
                [form_label("Refresh every:"), self.refresh_field],
                [form_label(""), self.agent_check],
                [form_label(""), self.sync_fail_check],
                [form_label(""), self.anomaly_check],
            ]
        )
        note = wrapping_label(
            "Minutes between background syncs. The Mac app can stay closed; an AI routine still reads the local files after each refresh.",
            size=11,
            secondary=True,
        )
        note.setPreferredMaxLayoutWidth_(520)
        self.placeGrid_note_(pane, grid, note)
        self.refresh_field.widthAnchor().constraintEqualToConstant_(80).setActive_(True)
        return pane

    def _build_privacy(self):
        pane = self._pane()
        self.ip_check = checkbox("Store client IPs and full user agents from firewall events", self, "noop:")
        grid = form_grid([[form_label(""), self.ip_check]])
        note = wrapping_label(
            "Off by default. Country, ASN, path, rule ID and known scanner tool names are kept either way. Visitor IPs and full user agents stay out of SQLite and the AI briefing unless you turn this on.",
            size=11,
            secondary=True,
        )
        note.setPreferredMaxLayoutWidth_(520)
        self.placeGrid_note_(pane, grid, note)
        return pane

    def _build_briefing(self):
        pane = self._pane()
        paths = store.briefing_paths()
        self.path_labels = {}
        rows = []
        for title, key in (
            ("Briefing JSON:", "briefing"),
            ("Schema:", "schema"),
            ("SQLite:", "sqlite"),
            ("Analysis out:", "analysis"),
        ):
            field = wrapping_label(paths[key], size=11)
            field.setPreferredMaxLayoutWidth_(360)
            self.path_labels[key] = field
            rows.append([form_label(title), field])
        reveal = rounded_button("Show in Finder", self, "revealSupport:")
        copy_paths = rounded_button("Copy Paths", self, "copyPaths:")
        rows.append([form_label(""), hstack([reveal, copy_paths])])
        grid = form_grid(rows)
        note = wrapping_label(
            "Point your AI routine at briefing.json and SCHEMA.md. Ask it to write latest-analysis.json. Do not give the bot the API token.",
            size=11,
            secondary=True,
        )
        note.setPreferredMaxLayoutWidth_(520)
        self.placeGrid_note_(pane, grid, note)
        return pane

    def load_from_settings(self) -> None:
        self.settings = store.load_settings()
        self.token_field.setStringValue_(keychain.get_api_token())
        account = self.settings.get("account_name") or "No account loaded."
        self.account_label.setStringValue_(account)
        self.refresh_field.setStringValue_(str(self.settings.get("refresh_minutes") or 60))
        self.agent_check.setState_(1 if self.settings.get("launch_agent_enabled") else 0)
        self.sync_fail_check.setState_(1 if self.settings.get("notify_sync_failure") else 0)
        self.anomaly_check.setState_(1 if self.settings.get("notify_anomalies") else 0)
        self.ip_check.setState_(1 if self.settings.get("store_client_ips") else 0)

    def show(self) -> None:
        self.load_from_settings()
        self.window.makeKeyAndOrderFront_(None)

    def windowShouldClose_(self, _window) -> bool:
        self.apply_settings()
        return True

    @objc.python_method
    def show_alert(self, title: str, detail: str) -> None:
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(detail)
        alert.runModal()

    def apply_settings(self) -> bool:
        try:
            minutes = int(str(self.refresh_field.stringValue()).strip() or "60")
        except ValueError:
            minutes = 60
        token = str(self.token_field.stringValue()).strip()
        try:
            keychain.set_api_token(token)
        except keychain.KeychainError as exc:
            self.show_alert("Could not save the token", str(exc))
        self.settings = store.load_settings()
        self.settings.update(
            {
                "refresh_minutes": max(15, minutes),
                "launch_agent_enabled": bool(self.agent_check.state()),
                "notify_sync_failure": bool(self.sync_fail_check.state()),
                "notify_anomalies": bool(self.anomaly_check.state()),
                "store_client_ips": bool(self.ip_check.state()),
            }
        )
        store.save_settings(self.settings)
        try:
            apply_from_settings()
        except RuntimeError as exc:
            self.show_alert("Background sync could not be scheduled", str(exc))
        if self.on_save:
            self.on_save(self.settings)
        return True

    @objc.IBAction
    def verifyToken_(self, _sender) -> None:
        token = str(self.token_field.stringValue()).strip()
        keychain.set_api_token(token)
        try:
            client = CloudflareClient(token)
            client.verify_token()
            zones, settings = discover(client, store.load_settings())
            self.settings = settings
            names = ", ".join(zone["name"] for zone in zones[:8]) or "none"
            extra = "" if len(zones) <= 8 else f" and {len(zones) - 8} more"
            self.account_label.setStringValue_(settings.get("account_name") or "Account")
            self.status_label.setStringValue_(f"Token works. Zones: {names}{extra}.")
        except CloudflareError as exc:
            self.status_label.setStringValue_(str(exc))

    @objc.IBAction
    def revealSupport_(self, _sender) -> None:
        store.ensure_dirs()
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(store.APP_SUPPORT)))

    @objc.IBAction
    def copyPaths_(self, _sender) -> None:
        from AppKit import NSPasteboard, NSPasteboardTypeString

        paths = store.briefing_paths()
        text = "\n".join(f"{key}: {value}" for key, value in paths.items())
        pasteboard = NSPasteboard.generalPasteboard()
        pasteboard.clearContents()
        pasteboard.setString_forType_(text, NSPasteboardTypeString)

    @objc.IBAction
    def noop_(self, _sender) -> None:
        return
