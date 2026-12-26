"""Country centroids and display names for the native traffic map."""

from __future__ import annotations

import json
from pathlib import Path

# ISO 3166-1 alpha-2 -> (latitude, longitude, display name)
CENTROIDS: dict[str, tuple[float, float, str]] = {
    "AD": (42.5, 1.5, "Andorra"),
    "AE": (24.0, 54.0, "United Arab Emirates"),
    "AF": (33.0, 65.0, "Afghanistan"),
    "AL": (41.0, 20.0, "Albania"),
    "AM": (40.0, 45.0, "Armenia"),
    "AO": (-12.5, 18.5, "Angola"),
    "AR": (-34.0, -64.0, "Argentina"),
    "AT": (47.3, 13.3, "Austria"),
    "AU": (-25.0, 133.0, "Australia"),
    "AZ": (40.5, 47.5, "Azerbaijan"),
    "BA": (44.0, 18.0, "Bosnia and Herzegovina"),
    "BD": (24.0, 90.0, "Bangladesh"),
    "BE": (50.8, 4.5, "Belgium"),
    "BG": (43.0, 25.0, "Bulgaria"),
    "BH": (26.0, 50.5, "Bahrain"),
    "BO": (-17.0, -65.0, "Bolivia"),
    "BR": (-10.0, -55.0, "Brazil"),
    "BY": (53.0, 28.0, "Belarus"),
    "CA": (56.0, -106.0, "Canada"),
    "CH": (47.0, 8.0, "Switzerland"),
    "CL": (-30.0, -71.0, "Chile"),
    "CN": (35.0, 105.0, "China"),
    "CO": (4.0, -72.0, "Colombia"),
    "CR": (10.0, -84.0, "Costa Rica"),
    "CY": (35.0, 33.0, "Cyprus"),
    "CZ": (49.8, 15.5, "Czechia"),
    "DE": (51.0, 9.0, "Germany"),
    "DK": (56.0, 10.0, "Denmark"),
    "DO": (19.0, -70.7, "Dominican Republic"),
    "DZ": (28.0, 3.0, "Algeria"),
    "EC": (-2.0, -77.5, "Ecuador"),
    "EE": (59.0, 26.0, "Estonia"),
    "EG": (27.0, 30.0, "Egypt"),
    "ES": (40.0, -4.0, "Spain"),
    "FI": (64.0, 26.0, "Finland"),
    "FR": (46.0, 2.0, "France"),
    "GB": (54.0, -2.0, "United Kingdom"),
    "GE": (42.0, 43.5, "Georgia"),
    "GH": (8.0, -2.0, "Ghana"),
    "GR": (39.0, 22.0, "Greece"),
    "GT": (15.5, -90.3, "Guatemala"),
    "HK": (22.32, 114.17, "Hong Kong"),
    "HR": (45.2, 15.5, "Croatia"),
    "HU": (47.0, 20.0, "Hungary"),
    "ID": (-5.0, 120.0, "Indonesia"),
    "IE": (53.0, -8.0, "Ireland"),
    "IL": (31.5, 34.8, "Israel"),
    "IN": (22.0, 79.0, "India"),
    "IQ": (33.0, 44.0, "Iraq"),
    "IR": (32.0, 53.0, "Iran"),
    "IS": (65.0, -18.0, "Iceland"),
    "IT": (42.8, 12.8, "Italy"),
    "JM": (18.1, -77.3, "Jamaica"),
    "JO": (31.0, 36.0, "Jordan"),
    "JP": (36.0, 138.0, "Japan"),
    "KE": (1.0, 38.0, "Kenya"),
    "KH": (13.0, 105.0, "Cambodia"),
    "KR": (36.5, 128.0, "South Korea"),
    "KW": (29.5, 47.8, "Kuwait"),
    "KZ": (48.0, 68.0, "Kazakhstan"),
    "LB": (33.8, 35.8, "Lebanon"),
    "LK": (7.0, 81.0, "Sri Lanka"),
    "LT": (55.2, 24.0, "Lithuania"),
    "LU": (49.8, 6.1, "Luxembourg"),
    "LV": (57.0, 25.0, "Latvia"),
    "MA": (32.0, -5.0, "Morocco"),
    "MD": (47.0, 29.0, "Moldova"),
    "MK": (41.6, 21.7, "North Macedonia"),
    "MM": (22.0, 96.0, "Myanmar"),
    "MN": (46.0, 105.0, "Mongolia"),
    "MO": (22.2, 113.5, "Macao"),
    "MX": (23.0, -102.0, "Mexico"),
    "MY": (2.5, 112.5, "Malaysia"),
    "NG": (10.0, 8.0, "Nigeria"),
    "NL": (52.3, 5.3, "Netherlands"),
    "NO": (62.0, 10.0, "Norway"),
    "NP": (28.0, 84.0, "Nepal"),
    "NZ": (-41.0, 174.0, "New Zealand"),
    "OM": (21.0, 57.0, "Oman"),
    "PA": (9.0, -80.0, "Panama"),
    "PE": (-10.0, -76.0, "Peru"),
    "PH": (13.0, 122.0, "Philippines"),
    "PK": (30.0, 70.0, "Pakistan"),
    "PL": (52.0, 20.0, "Poland"),
    "PR": (18.2, -66.5, "Puerto Rico"),
    "PT": (39.5, -8.0, "Portugal"),
    "PY": (-23.0, -58.0, "Paraguay"),
    "QA": (25.3, 51.2, "Qatar"),
    "RO": (46.0, 25.0, "Romania"),
    "RS": (44.0, 21.0, "Serbia"),
    "RU": (60.0, 90.0, "Russia"),
    "SA": (25.0, 45.0, "Saudi Arabia"),
    "SE": (62.0, 15.0, "Sweden"),
    "SG": (1.3, 103.8, "Singapore"),
    "SI": (46.1, 14.8, "Slovenia"),
    "SK": (48.7, 19.5, "Slovakia"),
    "SY": (35.0, 38.0, "Syria"),
    "TH": (15.0, 101.0, "Thailand"),
    "TN": (34.0, 9.0, "Tunisia"),
    "TR": (39.0, 35.0, "Turkey"),
    "TW": (23.7, 121.0, "Taiwan"),
    "UA": (49.0, 32.0, "Ukraine"),
    "US": (39.8, -98.5, "United States"),
    "UY": (-33.0, -56.0, "Uruguay"),
    "UZ": (41.0, 64.0, "Uzbekistan"),
    "VE": (8.0, -66.0, "Venezuela"),
    "VN": (16.0, 108.0, "Vietnam"),
    "ZA": (-29.0, 24.0, "South Africa"),
}


def _world_names() -> dict[str, str]:
    path = Path(__file__).resolve().parent / "assets" / "world_countries.json"
    names: dict[str, str] = {}
    if not path.exists():
        return names
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return names
    for country in payload.get("countries") or []:
        code = str(country.get("code") or "").strip().upper()
        name = str(country.get("name") or "").strip()
        # Natural Earth splits some countries into several shapes sharing one ISO code
        # (AU also covers Ashmore and Cartier Islands); the main shape comes first.
        if code and name and code not in names:
            names[code] = name
    return names


WORLD_NAMES = _world_names()


def country_point(code: str) -> tuple[float, float, str] | None:
    key = str(code or "").strip().upper()
    return CENTROIDS.get(key)


def country_name(code: str) -> str:
    key = str(code or "").strip().upper()
    if key in WORLD_NAMES:
        return WORLD_NAMES[key]
    point = CENTROIDS.get(key)
    return point[2] if point else (key or "Unknown")


def country_label(code: str) -> str:
    key = str(code or "").strip().upper()
    if not key:
        return "Unknown"
    name = country_name(key)
    if name and name != key:
        return f"{name} ({key})"
    return key
