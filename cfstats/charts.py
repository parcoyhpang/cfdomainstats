"""Native AppKit charts drawn with a muted Apple-style intensity scale."""

from __future__ import annotations

import objc
from AppKit import (
    NSBezierPath,
    NSColor,
    NSColorSpace,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSTrackingActiveAlways,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
    NSTrackingMouseMoved,
    NSView,
    NSWorkspace,
)
from Foundation import NSMakePoint, NSMakeRect, NSMakeSize, NSString

from .formatters import format_bytes, format_int, timezone_short

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HOUR_TICKS = (0, 6, 12, 18, 23)


def draw_text(text: str, point, font, color) -> None:
    attrs = {
        NSFontAttributeName: font,
        NSForegroundColorAttributeName: color,
    }
    NSString.stringWithString_(str(text)).drawAtPoint_withAttributes_(point, attrs)


def text_size(text: str, font) -> tuple[float, float]:
    attrs = {NSFontAttributeName: font}
    size = NSString.stringWithString_(str(text)).sizeWithAttributes_(attrs)
    return float(size.width), float(size.height)


def _increase_contrast() -> bool:
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldIncreaseContrast())
    except Exception:
        return False


def _rgb(color) -> tuple[float, float, float]:
    converted = color.colorUsingColorSpace_(NSColorSpace.sRGBColorSpace()) or color
    try:
        return (
            float(converted.redComponent()),
            float(converted.greenComponent()),
            float(converted.blueComponent()),
        )
    except Exception:
        calibrated = color.colorUsingColorSpaceName_("NSCalibratedRGBColorSpace") or color
        return (
            float(calibrated.redComponent()),
            float(calibrated.greenComponent()),
            float(calibrated.blueComponent()),
        )


def _mix(start, end, amount: float):
    t = max(0.0, min(1.0, amount))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(
        start[0] + (end[0] - start[0]) * t,
        start[1] + (end[1] - start[1]) * t,
        start[2] + (end[2] - start[2]) * t,
        1.0,
    )


def heat_level(intensity: float) -> int:
    if intensity <= 0:
        return 0
    if intensity < 0.25:
        return 1
    if intensity < 0.50:
        return 2
    if intensity < 0.75:
        return 3
    return 4


def chart_accent():
    return NSColor.systemBlueColor().colorWithAlphaComponent_(0.88)


def series_color(intensity: float, *, empty=None):
    """Apple system scale: green, yellow, orange, then red."""
    value = max(0.0, min(1.0, float(intensity or 0)))
    if value <= 0:
        return empty if empty is not None else NSColor.quaternaryLabelColor()
    green = _rgb(NSColor.systemGreenColor())
    yellow = _rgb(NSColor.systemYellowColor())
    orange = _rgb(NSColor.systemOrangeColor())
    red = _rgb(NSColor.systemRedColor())
    if value < 0.34:
        color = _mix(green, yellow, value / 0.34)
    elif value < 0.67:
        color = _mix(yellow, orange, (value - 0.34) / 0.33)
    else:
        color = _mix(orange, red, (value - 0.67) / 0.33)
    if _increase_contrast():
        return color.blendedColorWithFraction_ofColor_(0.12, NSColor.labelColor()) or color
    return color


def heat_color(intensity: float):
    return series_color(intensity)


def heat_level_name(intensity: float) -> str:
    return ("None", "Low", "Medium", "High", "Peak")[heat_level(intensity)]


def format_chart_value(value: float, unit: str) -> str:
    if unit == "bytes":
        return format_bytes(value)
    return format_int(value)


def draw_scale_legend(origin_x: float, origin_y: float, peak: float, unit: str = "") -> None:
    font = NSFont.systemFontOfSize_(10)
    secondary = NSColor.secondaryLabelColor()
    draw_text("Low", NSMakePoint(origin_x, origin_y), font, secondary)
    x = origin_x + 26
    for intensity in (0.08, 0.28, 0.5, 0.74, 1.0):
        series_color(intensity).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, origin_y + 1, 11, 11), 2.5, 2.5).fill()
        x += 14
    draw_text("High", NSMakePoint(x + 2, origin_y), font, secondary)
    if peak > 0:
        draw_text(f"Peak {format_chart_value(peak, unit)}", NSMakePoint(x + 36, origin_y), font, secondary)


def draw_heat_legend(origin_x: float, origin_y: float, peak: float) -> None:
    draw_scale_legend(origin_x, origin_y, peak)


class HoverBubble(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(HoverBubble, self).initWithFrame_(frame)
        if self is None:
            return None
        self.text = ""
        self.setHidden_(True)
        self.setWantsLayer_(True)
        return self

    def isFlipped(self) -> bool:
        return True

    def hitTest_(self, _point):
        return None

    def showText_atWindowPoint_(self, text: str, window_point) -> None:
        self.text = str(text or "")
        if not self.text:
            self.setHidden_(True)
            return
        font = NSFont.systemFontOfSize_(11)
        width = 12.0
        height = 8.0
        for line in self.text.splitlines() or [self.text]:
            line_w, line_h = text_size(line, font)
            width = max(width, line_w + 16)
            height += line_h + 2
        host = self.superview()
        if host is None:
            return
        local = host.convertPoint_fromView_(window_point, None)
        bounds = host.bounds()
        x = local.x + 14
        y = local.y - height - 12
        if host.isFlipped():
            y = local.y + 16
        x = min(max(8.0, x), max(8.0, bounds.size.width - width - 8))
        if host.isFlipped():
            y = min(max(8.0, y), max(8.0, bounds.size.height - height - 8))
        else:
            y = min(max(8.0, y), max(8.0, bounds.size.height - height - 8))
        self.setFrame_(NSMakeRect(x, y, width, height))
        self.setHidden_(False)
        self.setNeedsDisplay_(True)
        host.addSubview_positioned_relativeTo_(self, 1, None)  # NSWindowAbove = 1

    def hideBubble(self) -> None:
        self.setHidden_(True)
        self.text = ""

    def drawRect_(self, _rect) -> None:
        bounds = self.bounds()
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 6, 6)
        NSColor.windowBackgroundColor().colorWithAlphaComponent_(0.94).setFill()
        path.fill()
        NSColor.separatorColor().setStroke()
        path.setLineWidth_(1.0)
        path.stroke()
        font = NSFont.systemFontOfSize_(11)
        y = 6.0
        for line in self.text.splitlines() or [self.text]:
            draw_text(line, NSMakePoint(8, y), font, NSColor.labelColor())
            y += text_size(line, font)[1] + 2


class ChartView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(ChartView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.values = []
        self.labels = []
        self.kind = "line"
        self.title = ""
        self.unit = ""
        self.hover_index = None
        self.heat_cells = []
        self.bar_cells = []
        self.plot_points = []
        self.plot_rect = NSMakeRect(0, 0, 0, 0)
        self.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return self

    def setSeries_labels_kind_title_(self, values, labels, kind, title) -> None:
        self.setSeries_labels_kind_title_unit_(values, labels, kind, title, "")

    def setSeries_labels_kind_title_unit_(self, values, labels, kind, title, unit) -> None:
        self.values = [float(item or 0) for item in (values or [])]
        self.labels = [str(item) for item in (labels or [])]
        self.kind = str(kind or "line")
        self.title = str(title or "")
        self.unit = str(unit or "")
        self.hover_index = None
        self.setNeedsDisplay_(True)

    def isFlipped(self) -> bool:
        return True

    def viewDidMoveToWindow(self) -> None:
        install_hover_tracking(self)

    def updateTrackingAreas(self) -> None:
        objc.super(ChartView, self).updateTrackingAreas()
        install_hover_tracking(self)

    def mouseMoved_(self, event) -> None:
        self.hoverAtWindowPoint_(event.locationInWindow())

    def hoverAtWindowPoint_(self, window_point) -> None:
        point = self.convertPoint_fromView_(window_point, None)
        hit = self.hitIndexAtPoint_(point)
        if hit != self.hover_index:
            self.hover_index = hit
            self.setNeedsDisplay_(True)
        payload = self.hoverPayload()
        self.setToolTip_(None if payload is None else " · ".join(payload.get("lines") or [payload.get("title") or ""]))

    def hitIndexAtPoint_(self, point):
        if self.kind == "heat":
            for index, rect in enumerate(self.heat_cells):
                if NSPointInRect(point, rect):
                    return index
            return None
        if self.kind == "bar":
            for index, rect in enumerate(self.bar_cells):
                if NSPointInRect(point, rect):
                    return index
            return None
        if not self.plot_points:
            return None
        plot = self.plot_rect
        if not NSPointInRect(point, NSMakeRect(plot.origin.x - 6, plot.origin.y - 8, plot.size.width + 12, plot.size.height + 16)):
            return None
        best = 0
        best_dist = abs(self.plot_points[0][0] - point.x)
        for index, (x, _y) in enumerate(self.plot_points):
            dist = abs(x - point.x)
            if dist < best_dist:
                best = index
                best_dist = dist
        return best

    def hoverPayload(self):
        if self.hover_index is None:
            return None
        index = int(self.hover_index)
        if index < 0 or index >= len(self.values):
            return None
        value = self.values[index]
        peak = max(self.values) or 1.0
        label = self.labels[index] if index < len(self.labels) and self.labels[index] else ""
        if self.kind == "heat":
            label = f"{index:02d}:00 {timezone_short()}"
        elif not label:
            label = f"Point {index + 1}"
        lines = [
            label,
            f"{format_chart_value(value, self.unit)}",
            heat_level_name(value / peak),
        ]
        return {"title": self.title or "Chart", "lines": lines}

    def mouseExited_(self, _event) -> None:
        if self.hover_index is not None:
            self.hover_index = None
            self.setToolTip_(None)
            self.setNeedsDisplay_(True)

    def drawRect_(self, _rect) -> None:
        try:
            self.paintChart()
        except Exception:
            NSColor.controlBackgroundColor().setFill()
            NSBezierPath.fillRect_(self.bounds())

    def paintChart(self) -> None:
        bounds = self.bounds()
        NSColor.controlBackgroundColor().setFill()
        NSBezierPath.fillRect_(bounds)
        inset = 12.0
        title_height = 18.0 if self.title else 0.0
        if self.title:
            draw_text(self.title, NSMakePoint(inset, 6), NSFont.systemFontOfSize_(11), NSColor.secondaryLabelColor())
        peak = max(self.values) if self.values else 0.0
        payload = self.hoverPayload()
        if payload:
            readout = "  ".join(payload.get("lines") or [])
            draw_text(
                readout,
                NSMakePoint(max(inset + 140, bounds.size.width - 280), 6),
                NSFont.systemFontOfSize_(11),
                NSColor.labelColor(),
            )
        elif peak:
            draw_scale_legend(max(inset + 140, bounds.size.width - 250), 6, peak, self.unit)
        axis_left = 0.0 if self.kind == "heat" else 46.0
        axis_bottom = 0.0 if self.kind == "heat" else 18.0
        plot = NSMakeRect(
            inset + axis_left,
            inset + title_height,
            max(10.0, bounds.size.width - inset * 2 - axis_left),
            max(10.0, bounds.size.height - inset * 2 - title_height - axis_bottom),
        )
        if not self.values:
            draw_text(
                "No data for this range.",
                NSMakePoint(plot.origin.x, plot.origin.y + 8),
                NSFont.systemFontOfSize_(12),
                NSColor.tertiaryLabelColor(),
            )
            return
        if self.kind == "bar":
            self.drawAxes_maxValue_(plot, max(self.values) or 1.0)
            self.drawBars_(plot)
        elif self.kind == "heat":
            self.drawHeat_(bounds)
        else:
            self.drawAxes_maxValue_(plot, max(self.values) or 1.0)
            self.drawLine_(plot)

    def drawAxes_maxValue_(self, plot, max_value: float) -> None:
        border = NSBezierPath.bezierPathWithRect_(plot)
        NSColor.separatorColor().setStroke()
        border.setLineWidth_(1.0)
        border.stroke()
        font = NSFont.systemFontOfSize_(9)
        ticks = (0.0, 0.5, 1.0)
        for fraction in ticks:
            y = plot.origin.y + plot.size.height - fraction * plot.size.height
            if 0.0 < fraction < 1.0:
                NSColor.separatorColor().colorWithAlphaComponent_(0.55).setStroke()
                grid = NSBezierPath.bezierPath()
                grid.moveToPoint_(NSMakePoint(plot.origin.x, y))
                grid.lineToPoint_(NSMakePoint(plot.origin.x + plot.size.width, y))
                grid.setLineWidth_(1.0)
                grid.stroke()
            label = format_chart_value(max_value * fraction, self.unit)
            width, _height = text_size(label, font)
            draw_text(label, NSMakePoint(max(2.0, plot.origin.x - width - 6), y - 6), font, NSColor.tertiaryLabelColor())
        average = sum(self.values) / max(len(self.values), 1)
        if max_value > 0:
            y = plot.origin.y + plot.size.height - (average / max_value) * plot.size.height
            NSColor.secondaryLabelColor().colorWithAlphaComponent_(0.7).setStroke()
            avg = NSBezierPath.bezierPath()
            avg.moveToPoint_(NSMakePoint(plot.origin.x, y))
            avg.lineToPoint_(NSMakePoint(plot.origin.x + plot.size.width, y))
            avg.setLineWidth_(1.0)
            avg.setLineDash_count_phase_((3.0, 3.0), 2, 0.0)
            avg.stroke()
        if self.labels:
            first = self.labels[0]
            mid = self.labels[len(self.labels) // 2]
            last = self.labels[-1]
            axis_y = plot.origin.y + plot.size.height + 3
            draw_text(first, NSMakePoint(plot.origin.x, axis_y), font, NSColor.tertiaryLabelColor())
            mid_w, _ = text_size(mid, font)
            draw_text(mid, NSMakePoint(plot.origin.x + plot.size.width / 2 - mid_w / 2, axis_y), font, NSColor.tertiaryLabelColor())
            last_w, _ = text_size(last, font)
            draw_text(last, NSMakePoint(plot.origin.x + plot.size.width - last_w, axis_y), font, NSColor.tertiaryLabelColor())

    def drawLine_(self, plot) -> None:
        max_value = max(self.values) or 1.0
        count = len(self.values)
        step = plot.size.width / max(count - 1, 1)
        points = []
        for index, value in enumerate(self.values):
            x = plot.origin.x + index * step
            y = plot.origin.y + plot.size.height - (value / max_value) * plot.size.height
            points.append((x, y))
        self.plot_points = points
        self.plot_rect = plot
        fill = NSBezierPath.bezierPath()
        fill.moveToPoint_(NSMakePoint(points[0][0], plot.origin.y + plot.size.height))
        fill.lineToPoint_(NSMakePoint(points[0][0], points[0][1]))
        for x, y in points[1:]:
            fill.lineToPoint_(NSMakePoint(x, y))
        fill.lineToPoint_(NSMakePoint(points[-1][0], plot.origin.y + plot.size.height))
        fill.closePath()
        chart_accent().colorWithAlphaComponent_(0.14).setFill()
        fill.fill()
        path = NSBezierPath.bezierPath()
        path.moveToPoint_(NSMakePoint(points[0][0], points[0][1]))
        for x, y in points[1:]:
            path.lineToPoint_(NSMakePoint(x, y))
        chart_accent().setStroke()
        path.setLineWidth_(1.8)
        path.stroke()
        if self.hover_index is not None and 0 <= self.hover_index < len(points):
            x, y = points[self.hover_index]
            NSColor.tertiaryLabelColor().setStroke()
            guide = NSBezierPath.bezierPath()
            guide.moveToPoint_(NSMakePoint(x, plot.origin.y))
            guide.lineToPoint_(NSMakePoint(x, plot.origin.y + plot.size.height))
            guide.setLineWidth_(1.0)
            guide.stroke()
            chart_accent().setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 3.5, y - 3.5, 7, 7)).fill()

    def drawBars_(self, plot) -> None:
        max_value = max(self.values) or 1.0
        count = len(self.values)
        gap = 4.0
        width = max(4.0, (plot.size.width - gap * (count + 1)) / max(count, 1))
        self.bar_cells = []
        for index, value in enumerate(self.values):
            height = (value / max_value) * plot.size.height
            x = plot.origin.x + gap + index * (width + gap)
            y = plot.origin.y + plot.size.height - height
            rect = NSMakeRect(x, y, width, max(height, 1.0))
            hit = NSMakeRect(x, plot.origin.y, width, plot.size.height)
            self.bar_cells.append(hit)
            series_color(value / max_value).setFill()
            bar = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 2.5, 2.5)
            bar.fill()
            if self.hover_index == index:
                NSColor.labelColor().setStroke()
                bar.setLineWidth_(1.2)
                bar.stroke()

    def drawHeat_(self, bounds) -> None:
        values = (self.values[:24] + [0.0] * 24)[:24]
        peak = max(values) or 1.0
        left = 12.0
        top = 28.0
        gap = 3.0
        width = max(6.0, (bounds.size.width - left - 12 - gap * 23) / 24)
        height = 26.0
        self.heat_cells = []
        grid = NSMakeRect(left - 2, top - 2, 24 * width + 23 * gap + 4, height + 4)
        NSColor.separatorColor().setStroke()
        frame = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(grid, 5, 5)
        frame.setLineWidth_(1.0)
        frame.stroke()
        for index, value in enumerate(values):
            intensity = value / peak
            x = left + index * (width + gap)
            rect = NSMakeRect(x, top, width, height)
            self.heat_cells.append(rect)
            heat_color(intensity).setFill()
            path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 3, 3)
            path.fill()
            if self.hover_index == index:
                NSColor.labelColor().setStroke()
                path.setLineWidth_(1.5)
                path.stroke()
        for hour in HOUR_TICKS:
            x = left + hour * (width + gap)
            draw_text(f"{hour:02d}", NSMakePoint(x, top + height + 4), NSFont.systemFontOfSize_(10), NSColor.tertiaryLabelColor())


class CalendarHeatView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(CalendarHeatView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.grid = [[0.0 for _ in range(24)] for _ in range(7)]
        self.title = "Weekday × hour heatmap"
        self.hover = None
        self.heat_cells = []
        self.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return self

    def isFlipped(self) -> bool:
        return True

    def viewDidMoveToWindow(self) -> None:
        install_hover_tracking(self)

    def updateTrackingAreas(self) -> None:
        objc.super(CalendarHeatView, self).updateTrackingAreas()
        install_hover_tracking(self)

    def setGrid_title_(self, grid, title) -> None:
        rows = list(grid or [])
        self.grid = []
        for index in range(7):
            source = list(rows[index]) if index < len(rows) else []
            self.grid.append([float(source[hour] if hour < len(source) else 0) for hour in range(24)])
        self.title = str(title or "Weekday × hour heatmap")
        self.hover = None
        self.setNeedsDisplay_(True)

    def mouseMoved_(self, event) -> None:
        self.hoverAtWindowPoint_(event.locationInWindow())

    def hoverAtWindowPoint_(self, window_point) -> None:
        point = self.convertPoint_fromView_(window_point, None)
        hit = None
        for day, hour, rect in self.heat_cells:
            if NSPointInRect(point, rect):
                hit = (day, hour)
                break
        if hit != self.hover:
            self.hover = hit
            self.setNeedsDisplay_(True)
        payload = self.hoverPayload()
        self.setToolTip_(None if payload is None else " · ".join(payload.get("lines") or []))

    def hoverPayload(self):
        if self.hover is None:
            return None
        day, hour = self.hover
        value = self.grid[day][hour]
        peak = max((item for row in self.grid for item in row), default=0.0) or 1.0
        return {
            "title": self.title,
            "lines": [
                f"{DAY_NAMES[day]} {hour:02d}:00 {timezone_short()}",
                f"{format_int(value)} requests",
                heat_level_name(value / peak),
            ],
        }

    def mouseExited_(self, _event) -> None:
        if self.hover is not None:
            self.hover = None
            self.setToolTip_(None)
            self.setNeedsDisplay_(True)

    def drawRect_(self, _rect) -> None:
        try:
            bounds = self.bounds()
            NSColor.controlBackgroundColor().setFill()
            NSBezierPath.fillRect_(bounds)
            draw_text(self.title, NSMakePoint(12, 8), NSFont.systemFontOfSize_(11), NSColor.secondaryLabelColor())
            peak = max((value for row in self.grid for value in row), default=0.0) or 1.0
            payload = self.hoverPayload()
            if payload:
                draw_text(
                    "  ".join(payload.get("lines") or []),
                    NSMakePoint(max(220.0, bounds.size.width - 320), 8),
                    NSFont.systemFontOfSize_(11),
                    NSColor.labelColor(),
                )
            else:
                draw_scale_legend(max(220.0, bounds.size.width - 250), 8, peak)
            left = 42.0
            top = 32.0
            gap = 3.0
            cell_w = max(8.0, (bounds.size.width - left - 16 - gap * 23) / 24)
            cell_h = max(12.0, (bounds.size.height - top - 34 - gap * 6) / 7)
            self.heat_cells = []
            grid = NSMakeRect(left - 3, top - 3, 24 * cell_w + 23 * gap + 6, 7 * cell_h + 6 * gap + 6)
            NSColor.separatorColor().setStroke()
            frame = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(grid, 6, 6)
            frame.setLineWidth_(1.0)
            frame.stroke()
            for day in range(7):
                draw_text(DAY_SHORT[day], NSMakePoint(10, top + day * (cell_h + gap) + 2), NSFont.systemFontOfSize_(10), NSColor.secondaryLabelColor())
                for hour in range(24):
                    value = self.grid[day][hour]
                    intensity = value / peak
                    x = left + hour * (cell_w + gap)
                    y = top + day * (cell_h + gap)
                    rect = NSMakeRect(x, y, cell_w, cell_h)
                    self.heat_cells.append((day, hour, rect))
                    heat_color(intensity).setFill()
                    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 3, 3)
                    path.fill()
                    if self.hover == (day, hour):
                        NSColor.labelColor().setStroke()
                        path.setLineWidth_(1.5)
                        path.stroke()
            axis_y = top + 7 * (cell_h + gap) + 2
            for hour in HOUR_TICKS:
                x = left + hour * (cell_w + gap)
                draw_text(f"{hour:02d}", NSMakePoint(x, axis_y), NSFont.systemFontOfSize_(10), NSColor.tertiaryLabelColor())
        except Exception:
            NSColor.controlBackgroundColor().setFill()
            NSBezierPath.fillRect_(self.bounds())


def calendar_heatmap(grid, title: str = "", height: float = 220) -> CalendarHeatView:
    view = CalendarHeatView.alloc().initWithFrame_(NSMakeRect(0, 0, 800, height))
    view.setGrid_title_(grid, title)
    view.heightAnchor().constraintEqualToConstant_(height).setActive_(True)
    return view


def sparkline(values: list[float], title: str = "") -> ChartView:
    view = ChartView.alloc().initWithFrame_(NSMakeRect(0, 0, 240, 72))
    view.setSeries_labels_kind_title_(values, [], "line", title)
    view.heightAnchor().constraintEqualToConstant_(72).setActive_(True)
    return view


def install_hover_tracking(view) -> None:
    if getattr(view, "_installing_tracking", False):
        return
    view._installing_tracking = True
    try:
        _install_hover_tracking(view)
    finally:
        view._installing_tracking = False


def _install_hover_tracking(view) -> None:
    for area in list(view.trackingAreas() or []):
        view.removeTrackingArea_(area)
    options = (
        NSTrackingMouseEnteredAndExited
        | NSTrackingMouseMoved
        | NSTrackingActiveAlways
        | NSTrackingInVisibleRect
    )
    view.addTrackingArea_(
        NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(view.bounds(), options, view, None)
    )
    window = view.window()
    if window is not None:
        window.setAcceptsMouseMovedEvents_(True)


def NSPointInRect(point, rect) -> bool:
    return (
        rect.origin.x <= point.x <= rect.origin.x + rect.size.width
        and rect.origin.y <= point.y <= rect.origin.y + rect.size.height
    )


_ = NSMakeSize
