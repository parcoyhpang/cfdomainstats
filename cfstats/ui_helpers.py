"""Native AppKit control helpers."""

from __future__ import annotations

from pathlib import Path

import objc
from AppKit import (
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSApplication,
    NSBezelStyleRounded,
    NSButton,
    NSButtonTypeSwitch,
    NSColor,
    NSControlSizeRegular,
    NSFont,
    NSGridCellPlacementCenter,
    NSGridCellPlacementLeading,
    NSGridCellPlacementTrailing,
    NSGridView,
    NSImage,
    NSImageLeft,
    NSImageScaleProportionallyUpOrDown,
    NSImageSymbolConfiguration,
    NSImageSymbolScaleMedium,
    NSImageView,
    NSLayoutAttributeCenterY,
    NSLayoutAttributeLeading,
    NSLineBreakByTruncatingMiddle,
    NSMakeRect,
    NSPopUpButton,
    NSProgressIndicator,
    NSProgressIndicatorStyleBar,
    NSProgressIndicatorStyleSpinning,
    NSSegmentedControl,
    NSSegmentStyleRounded,
    NSStackView,
    NSStackViewDistributionFill,
    NSTextAlignmentRight,
    NSTextField,
    NSUserInterfaceLayoutOrientationHorizontal,
    NSUserInterfaceLayoutOrientationVertical,
    NSView,
)
from Foundation import NSMakeSize

ASSETS = Path(__file__).resolve().parent / "assets"

SPACING_TIGHT = 8.0
SPACING = 12.0
MARGIN = 20.0
SIDEBAR_WIDTH = 196.0
STATUS_HEIGHT = 24.0


def symbol_image(name: str, description: str = "") -> NSImage | None:
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, description or name)
    if image is None:
        return None
    config = NSImageSymbolConfiguration.configurationWithPointSize_weight_scale_(
        15.0, 0.0, NSImageSymbolScaleMedium
    )
    return image.imageWithSymbolConfiguration_(config)


def label(text: str, *, size: float = 13.0, secondary: bool = False, bold: bool = False) -> NSTextField:
    field = NSTextField.labelWithString_(text)
    if bold:
        field.setFont_(NSFont.boldSystemFontOfSize_(size))
    else:
        field.setFont_(NSFont.systemFontOfSize_(size))
    field.setTextColor_(NSColor.secondaryLabelColor() if secondary else NSColor.labelColor())
    field.setTranslatesAutoresizingMaskIntoConstraints_(False)
    field.setAlignment_(0)
    return field


def wrapping_label(text: str, *, size: float = 13.0, secondary: bool = False) -> NSTextField:
    field = label(text, size=size, secondary=secondary)
    field.setLineBreakMode_(0)
    field.setMaximumNumberOfLines_(0)
    field.setPreferredMaxLayoutWidth_(640)
    field.setContentHuggingPriority_forOrientation_(1, 0)
    return field


def text_field(value: str = "", placeholder: str = "") -> NSTextField:
    field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 280, 24))
    field.setStringValue_(value)
    field.setPlaceholderString_(placeholder)
    field.setFont_(NSFont.systemFontOfSize_(13))
    field.setTranslatesAutoresizingMaskIntoConstraints_(False)
    field.setContentHuggingPriority_forOrientation_(1, 0)
    return field


def secure_field(placeholder: str = "") -> NSTextField:
    from AppKit import NSSecureTextField

    field = NSSecureTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 280, 24))
    field.setPlaceholderString_(placeholder)
    field.setFont_(NSFont.systemFontOfSize_(13))
    field.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return field


def popup(items: list[str] | None = None) -> NSPopUpButton:
    button = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 280, 26), False)
    button.setTranslatesAutoresizingMaskIntoConstraints_(False)
    if items:
        button.addItemsWithTitles_(items)
    return button


def rounded_button(title: str, target, action: str, *, primary: bool = False) -> NSButton:
    button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 120, 28))
    button.setTitle_(title)
    button.setBezelStyle_(NSBezelStyleRounded)
    button.setTarget_(target)
    button.setAction_(action)
    button.setTranslatesAutoresizingMaskIntoConstraints_(False)
    if primary:
        button.setKeyEquivalent_("\r")
    return button


def icon_button(title: str, symbol: str, target, action: str, *, primary: bool = False) -> NSButton:
    button = rounded_button(title, target, action, primary=primary)
    image = symbol_image(symbol, title)
    if image is not None:
        button.setImage_(image)
        button.setImagePosition_(NSImageLeft)
    return button


def checkbox(title: str, target, action: str) -> NSButton:
    button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 280, 24))
    button.setButtonType_(NSButtonTypeSwitch)
    button.setTitle_(title)
    button.setTarget_(target)
    button.setAction_(action)
    button.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return button


def segmented(labels: list[str], target, action: str) -> NSSegmentedControl:
    control = NSSegmentedControl.alloc().initWithFrame_(NSMakeRect(0, 0, 360, 28))
    control.setSegmentCount_(len(labels))
    for index, title in enumerate(labels):
        control.setLabel_forSegment_(title, index)
        control.setWidth_forSegment_(0, index)
    control.setSegmentStyle_(NSSegmentStyleRounded)
    control.setSelectedSegment_(0)
    control.setTarget_(target)
    control.setAction_(action)
    control.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return control


def progress_bar() -> NSProgressIndicator:
    bar = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, 280, 12))
    bar.setStyle_(NSProgressIndicatorStyleBar)
    bar.setIndeterminate_(True)
    bar.setDisplayedWhenStopped_(False)
    bar.setMinValue_(0.0)
    bar.setMaxValue_(1.0)
    bar.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return bar


def spinner() -> NSProgressIndicator:
    view = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, 16, 16))
    view.setStyle_(NSProgressIndicatorStyleSpinning)
    view.setIndeterminate_(True)
    view.setDisplayedWhenStopped_(False)
    view.setControlSize_(1)
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return view


def is_dark_appearance() -> bool:
    appearance = NSApplication.sharedApplication().effectiveAppearance()
    matched = appearance.bestMatchFromAppearancesWithNames_([NSAppearanceNameAqua, NSAppearanceNameDarkAqua])
    return str(matched) == str(NSAppearanceNameDarkAqua)


def asset_image(*names: str) -> NSImage | None:
    for name in names:
        path = ASSETS / name
        if not path.exists():
            continue
        image = NSImage.alloc().initWithContentsOfFile_(str(path))
        if image is not None and image.isValid():
            return image
    return None


def form_label(text: str) -> NSTextField:
    field = label(text, size=13)
    field.setAlignment_(NSTextAlignmentRight)
    field.setTextColor_(NSColor.labelColor())
    return field


def vstack(views: list, spacing: float = SPACING_TIGHT) -> NSStackView:
    stack = NSStackView.stackViewWithViews_(views)
    stack.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
    stack.setAlignment_(NSLayoutAttributeLeading)
    stack.setSpacing_(spacing)
    stack.setDistribution_(NSStackViewDistributionFill)
    stack.setTranslatesAutoresizingMaskIntoConstraints_(False)
    for view in views:
        class_name = str(view.className() or "")
        if class_name in {"NSStackView", "NSButton"}:
            continue
        try:
            match = view.widthAnchor().constraintEqualToAnchor_(stack.widthAnchor())
            match.setPriority_(750)
            match.setActive_(True)
        except Exception:
            continue
    return stack


def hstack(views: list, spacing: float = SPACING_TIGHT) -> NSStackView:
    stack = NSStackView.stackViewWithViews_(views)
    stack.setOrientation_(NSUserInterfaceLayoutOrientationHorizontal)
    stack.setAlignment_(NSLayoutAttributeCenterY)
    stack.setSpacing_(spacing)
    stack.setDistribution_(NSStackViewDistributionFill)
    stack.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return stack


def form_grid(rows: list) -> NSGridView:
    grid = NSGridView.gridViewWithViews_(rows)
    grid.setTranslatesAutoresizingMaskIntoConstraints_(False)
    grid.setRowSpacing_(SPACING_TIGHT)
    grid.setColumnSpacing_(SPACING)
    grid.columnAtIndex_(0).setXPlacement_(NSGridCellPlacementTrailing)
    if int(grid.numberOfColumns()) > 1:
        grid.columnAtIndex_(1).setXPlacement_(NSGridCellPlacementLeading)
    for index in range(int(grid.numberOfRows())):
        grid.rowAtIndex_(index).setYPlacement_(NSGridCellPlacementCenter)
    return grid


def pin_edges(view: NSView, to: NSView, inset: float = MARGIN) -> None:
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    view.leadingAnchor().constraintEqualToAnchor_constant_(to.leadingAnchor(), inset).setActive_(True)
    view.trailingAnchor().constraintEqualToAnchor_constant_(to.trailingAnchor(), -inset).setActive_(True)
    view.topAnchor().constraintEqualToAnchor_constant_(to.topAnchor(), inset).setActive_(True)
    view.bottomAnchor().constraintEqualToAnchor_constant_(to.bottomAnchor(), -inset).setActive_(True)


def pin(view: NSView, to: NSView, inset: float = 0.0) -> None:
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    to.addConstraints_(
        [
            view.leadingAnchor().constraintEqualToAnchor_constant_(to.leadingAnchor(), inset),
            view.trailingAnchor().constraintEqualToAnchor_constant_(to.trailingAnchor(), -inset),
            view.topAnchor().constraintEqualToAnchor_constant_(to.topAnchor(), inset),
            view.bottomAnchor().constraintEqualToAnchor_constant_(to.bottomAnchor(), -inset),
        ]
    )


def set_min_width(view, width: float) -> None:
    view.widthAnchor().constraintGreaterThanOrEqualToConstant_(width).setActive_(True)


def truncate_middle(field: NSTextField) -> None:
    field.setLineBreakMode_(NSLineBreakByTruncatingMiddle)


_ = (NSControlSizeRegular, NSMakeSize, objc, NSImageView, NSImageScaleProportionallyUpOrDown)
