"""Plain world map with country borders and traffic choropleth."""

from __future__ import annotations

import json
from pathlib import Path

import objc
from AppKit import NSBezierPath, NSColor, NSFont, NSGraphicsContext, NSView
from Foundation import NSMakePoint, NSMakeRect

from .charts import (
    draw_scale_legend,
    draw_text,
    heat_level_name,
    install_hover_tracking,
    series_color,
)
from .formatters import format_bytes, format_int
from .geo import country_label, country_name, country_point
from .ui_helpers import is_dark_appearance

WORLD_PATH = Path(__file__).resolve().parent / "assets" / "world_countries.json"


def _load_countries() -> list[dict]:
    if not WORLD_PATH.exists():
        return []
    try:
        payload = json.loads(WORLD_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return list(payload.get("countries") or [])


COUNTRIES = _load_countries()


def _point_in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    count = len(ring)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


class TrafficMapView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(TrafficMapView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.owner = None
        self.rows = []
        self.alert_codes = set()
        self.values = {}
        self.bytes = {}
        self.hover_code = None
        self._paths = []
        self._path_size = (0.0, 0.0)
        self.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return self

    def isFlipped(self) -> bool:
        return True

    def setOwner_(self, owner) -> None:
        self.owner = owner

    def viewDidMoveToWindow(self) -> None:
        install_hover_tracking(self)

    def updateTrackingAreas(self) -> None:
        objc.super(TrafficMapView, self).updateTrackingAreas()
        install_hover_tracking(self)

    def setCountries_alert_(self, rows, alert_codes=None) -> None:
        self.rows = list(rows or [])
        self.alert_codes = {str(code).upper() for code in (alert_codes or [])}
        self.values = {}
        self.bytes = {}
        for row in self.rows:
            code = str(row.get("key") or row.get("name") or row.get("country") or "").upper()
            if not code:
                continue
            self.values[code] = float(row.get("requests") or row.get("value") or 0)
            self.bytes[code] = float(row.get("bytes") or 0)
        self.hover_code = None
        self.setNeedsDisplay_(True)

    def mouseMoved_(self, event) -> None:
        self.hoverAtWindowPoint_(event.locationInWindow())

    def mouseDown_(self, event) -> None:
        self.hoverAtWindowPoint_(event.locationInWindow())
        if self.hover_code:
            self.countrySelected_(self.hover_code)

    def hoverAtWindowPoint_(self, window_point) -> None:
        point = self.convertPoint_fromView_(window_point, None)
        code = self.hitCountry_(point)
        if code != self.hover_code:
            self.hover_code = code
            self.setNeedsDisplay_(True)
        payload = self.hoverPayload()
        self.setToolTip_(None if payload is None else " · ".join(payload.get("lines") or []))

    def hoverPayload(self):
        if not self.hover_code:
            return None
        code = self.hover_code
        value = float(self.values.get(code) or 0)
        peak = max(self.values.values(), default=0.0) or 1.0
        lines = [country_label(code), f"{format_int(value)} requests"]
        if self.bytes.get(code):
            lines.append(format_bytes(self.bytes.get(code)))
        if value:
            lines.append(heat_level_name(value / peak))
        else:
            lines.append("No requests in this range")
        if code in self.alert_codes:
            lines.append("Also appears in recent firewall events")
        return {"title": "Country", "lines": lines}

    def mouseExited_(self, _event) -> None:
        if self.hover_code is not None:
            self.hover_code = None
            self.setToolTip_(None)
            self.setNeedsDisplay_(True)

    def countrySelected_(self, code: str) -> None:
        if self.owner is not None:
            self.owner.show_country_detail(code, country_name(code))

    def projectLon_lat_plot_(self, lon: float, lat: float, plot) -> tuple[float, float]:
        x = plot.origin.x + ((lon + 180.0) / 360.0) * plot.size.width
        y = plot.origin.y + ((90.0 - lat) / 180.0) * plot.size.height
        return x, y

    def unprojectPoint_plot_(self, point, plot) -> tuple[float, float]:
        lon = ((point.x - plot.origin.x) / max(plot.size.width, 1.0)) * 360.0 - 180.0
        lat = 90.0 - ((point.y - plot.origin.y) / max(plot.size.height, 1.0)) * 180.0
        return lon, lat

    def plotRect(self):
        bounds = self.bounds()
        avail_w = max(10.0, bounds.size.width - 20)
        avail_h = max(10.0, bounds.size.height - 38)
        # Equirectangular world maps are 2:1. Fit that shape so continents keep their width.
        width = avail_w
        height = width / 2.0
        if height > avail_h:
            height = avail_h
            width = height * 2.0
        x = 10.0 + (avail_w - width) / 2.0
        y = 28.0 + (avail_h - height) / 2.0
        return NSMakeRect(x, y, width, height)

    def ensurePaths(self) -> None:
        plot = self.plotRect()
        size = (round(plot.size.width, 1), round(plot.size.height, 1))
        if self._paths and self._path_size == size:
            return
        built = []
        for country in COUNTRIES:
            path = NSBezierPath.bezierPath()
            path.setWindingRule_(1)  # even-odd
            for ring in country.get("rings") or []:
                if len(ring) < 3:
                    continue
                unwrapped = []
                prev_lon = None
                for lon, lat in ring:
                    lon = float(lon)
                    lat = float(lat)
                    if prev_lon is not None:
                        if lon - prev_lon > 180:
                            lon -= 360
                        elif prev_lon - lon > 180:
                            lon += 360
                    unwrapped.append((lon, lat))
                    prev_lon = lon
                x, y = self.projectLon_lat_plot_(unwrapped[0][0], unwrapped[0][1], plot)
                path.moveToPoint_(NSMakePoint(x, y))
                for lon, lat in unwrapped[1:]:
                    x, y = self.projectLon_lat_plot_(lon, lat, plot)
                    path.lineToPoint_(NSMakePoint(x, y))
                path.closePath()
            built.append((str(country.get("code") or ""), str(country.get("name") or ""), path, country))
        self._paths = built
        self._path_size = size

    def hitCountry_(self, point) -> str | None:
        plot = self.plotRect()
        if not (
            plot.origin.x <= point.x <= plot.origin.x + plot.size.width
            and plot.origin.y <= point.y <= plot.origin.y + plot.size.height
        ):
            return None
        lon, lat = self.unprojectPoint_plot_(point, plot)
        hits = []
        for country in COUNTRIES:
            bbox = country.get("bbox") or [-180, -90, 180, 90]
            if lon < bbox[0] - 0.4 or lon > bbox[2] + 0.4 or lat < bbox[1] - 0.4 or lat > bbox[3] + 0.4:
                continue
            rings = country.get("rings") or []
            if any(_point_in_ring(lon, lat, ring) for ring in rings):
                hits.append(country)
        if hits:
            hits.sort(key=lambda item: (item["bbox"][2] - item["bbox"][0]) * (item["bbox"][3] - item["bbox"][1]))
            return str(hits[0].get("code") or "") or None
        nearest = None
        nearest_dist = 8.0
        for code, _value in self.values.items():
            geo = country_point(code)
            if not geo:
                continue
            x, y = self.projectLon_lat_plot_(geo[1], geo[0], plot)
            dist = ((x - point.x) ** 2 + (y - point.y) ** 2) ** 0.5
            if dist < nearest_dist:
                nearest = code
                nearest_dist = dist
        return nearest

    def drawRect_(self, _rect) -> None:
        try:
            self.paintMap()
        except Exception:
            NSColor.controlBackgroundColor().setFill()
            NSBezierPath.fillRect_(self.bounds())

    def paintMap(self) -> None:
        bounds = self.bounds()
        NSColor.controlBackgroundColor().setFill()
        NSBezierPath.fillRect_(bounds)
        draw_text("Country traffic", NSMakePoint(12, 8), NSFont.systemFontOfSize_(11), NSColor.secondaryLabelColor())
        peak = max(self.values.values(), default=0.0)
        payload = self.hoverPayload()
        if payload:
            draw_text(
                "  ".join(payload.get("lines") or []),
                NSMakePoint(max(160.0, bounds.size.width - 380), 8),
                NSFont.systemFontOfSize_(11),
                NSColor.labelColor(),
            )
        else:
            draw_scale_legend(max(160.0, bounds.size.width - 250), 8, peak)
        plot = self.plotRect()
        dark = is_dark_appearance()
        ocean = (
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.11, 0.14, 0.18, 1.0)
            if dark
            else NSColor.colorWithSRGBRed_green_blue_alpha_(0.86, 0.90, 0.93, 1.0)
        )
        land = (
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.22, 0.25, 0.28, 1.0)
            if dark
            else NSColor.colorWithSRGBRed_green_blue_alpha_(0.93, 0.94, 0.95, 1.0)
        )
        border = (
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.62, 0.66, 0.70, 0.55)
            if dark
            else NSColor.colorWithSRGBRed_green_blue_alpha_(0.45, 0.50, 0.55, 0.45)
        )
        grid = (
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.70, 0.76, 0.82, 0.16)
            if dark
            else NSColor.colorWithSRGBRed_green_blue_alpha_(0.35, 0.42, 0.50, 0.16)
        )
        card = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(plot, 10, 10)
        ocean.setFill()
        card.fill()
        NSGraphicsContext.saveGraphicsState()
        card.addClip()
        grid.setStroke()
        for lon in range(-150, 180, 30):
            x, _y = self.projectLon_lat_plot_(float(lon), 0.0, plot)
            line = NSBezierPath.bezierPath()
            line.moveToPoint_(NSMakePoint(x, plot.origin.y))
            line.lineToPoint_(NSMakePoint(x, plot.origin.y + plot.size.height))
            line.setLineWidth_(0.6)
            line.stroke()
        for lat in (-60, -30, 0, 30, 60):
            _x, y = self.projectLon_lat_plot_(0.0, float(lat), plot)
            line = NSBezierPath.bezierPath()
            line.moveToPoint_(NSMakePoint(plot.origin.x, y))
            line.lineToPoint_(NSMakePoint(plot.origin.x + plot.size.width, y))
            line.setLineWidth_(0.8 if lat == 0 else 0.6)
            line.stroke()
        self.ensurePaths()
        for code, _name, path, _country in self._paths:
            value = float(self.values.get(code) or 0)
            if value > 0 and peak > 0:
                series_color(value / peak).setFill()
            else:
                land.setFill()
            path.fill()
            if code and code == self.hover_code:
                NSColor.labelColor().setStroke()
                path.setLineWidth_(1.2)
            elif code and code in self.alert_codes:
                NSColor.systemOrangeColor().colorWithAlphaComponent_(0.85).setStroke()
                path.setLineWidth_(0.9)
            else:
                border.setStroke()
                path.setLineWidth_(0.45)
            path.stroke()
        NSGraphicsContext.restoreGraphicsState()
        NSColor.separatorColor().setStroke()
        card.setLineWidth_(1.0)
        card.stroke()
        if self.alert_codes:
            draw_text(
                "Soft outline: firewall country",
                NSMakePoint(12, bounds.size.height - 16),
                NSFont.systemFontOfSize_(10),
                NSColor.secondaryLabelColor(),
            )
