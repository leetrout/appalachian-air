"""Shared terrain / DEM sampling helpers.

Extracted verbatim (behaviour-preserving) from ``filter_elev.py`` and
``inspect_airport.py`` so every tool samples the DEM the same way. Elevations are
returned in **feet** (the DEM stores metres; we convert with ``* 3.28084``).

The DEM mosaic only covers the Appalachian AOI, so callers should filter points to
the region (``is_in_appalachia``) before sampling or be prepared for nodata.
"""

import math
import os
from os.path import expanduser

import rasterio
from shapely.geometry import Point

# --- constants ---------------------------------------------------------------

M_TO_FT = 3.28084
FT_PER_NM = 6076.12

# km -> deg conversion factors (approximate)
#   1 deg latitude  ~= 110.574 km
#   1 deg longitude ~= 111.320 * cos(latitude) km
_LAT_KM_PER_DEG = 110.574
_LON_KM_PER_DEG = 111.320

# Default DEM location, overridable via the APPYAIR_DEM env var so the hard-coded
# path stays backwards-compatible while remaining configurable (see CLAUDE.md).
DEFAULT_DEM_PATH = os.environ.get(
    "APPYAIR_DEM", expanduser("~/Documents/mosaic/merged_dem.tif")
)


def km_to_deg(lat: float) -> tuple[float, float]:
    """Return ``(lat_deg_per_km, lon_deg_per_km)`` at the given latitude."""
    lat_deg_per_km = 1.0 / _LAT_KM_PER_DEG
    lon_deg_per_km = 1.0 / (_LON_KM_PER_DEG * math.cos(math.radians(lat)))
    return lat_deg_per_km, lon_deg_per_km


def open_dem(path: str | None = None):
    """Open the DEM raster, defaulting to :data:`DEFAULT_DEM_PATH`."""
    return rasterio.open(path or DEFAULT_DEM_PATH)


def get_surrounding_elevation(
    lon: float, lat: float, radius_km: float, step_km: float = 1.0, dem=None
) -> list[float]:
    """Return elevation samples (in **feet**) within ``radius_km`` around a point.

    A square grid of points spaced ``step_km`` apart is sampled from the DEM.
    Signature is kept identical to the previous copies in ``inspect_airport.py`` /
    ``filter_elev.py`` so existing callers are unaffected.
    """

    _close_after = False
    if dem is None:
        dem = open_dem()
        _close_after = True

    lat_deg_per_km, lon_deg_per_km = km_to_deg(lat)

    num_steps = int(math.ceil(radius_km / step_km))
    offset_km_values = [i * step_km for i in range(-num_steps, num_steps + 1)]

    points = []
    for dy_km in offset_km_values:
        lat_offset = dy_km * lat_deg_per_km
        for dx_km in offset_km_values:
            lon_offset = dx_km * lon_deg_per_km
            points.append((lon + lon_offset, lat + lat_offset))

    elevations_m = [value[0] for value in dem.sample(points)]
    elevations_ft = [elev * M_TO_FT for elev in elevations_m]

    if _close_after:
        dem.close()

    return elevations_ft


def sample_line(
    lon1: float,
    lat1: float,
    lon2: float,
    lat2: float,
    dem=None,
    step_nm: float = 0.25,
) -> list[tuple[float, float, float]]:
    """Sample terrain along the segment ``(lon1, lat1) -> (lon2, lat2)``.

    Returns ``[(lon, lat, elev_ft), ...]`` including both endpoints. Linear
    interpolation in degrees is accurate enough at final-approach-segment scale
    (a few NM). The number of samples is derived from the great-circle-ish length
    of the segment and ``step_nm``.
    """

    _close_after = False
    if dem is None:
        dem = open_dem()
        _close_after = True

    # Approximate segment length in NM to decide sample count.
    lat_deg_per_km, lon_deg_per_km = km_to_deg((lat1 + lat2) / 2.0)
    dlat_km = (lat2 - lat1) / lat_deg_per_km
    dlon_km = (lon2 - lon1) / lon_deg_per_km
    length_km = math.hypot(dlat_km, dlon_km)
    length_nm = length_km / 1.852

    n = max(1, int(math.ceil(length_nm / step_nm)))
    points = [
        (lon1 + (lon2 - lon1) * i / n, lat1 + (lat2 - lat1) * i / n)
        for i in range(n + 1)
    ]

    elevations_ft = [value[0] * M_TO_FT for value in dem.sample(points)]

    if _close_after:
        dem.close()

    return [(lon, lat, elev) for (lon, lat), elev in zip(points, elevations_ft)]


def is_in_appalachia(lon: float, lat: float, polygon=None) -> bool:
    """Check whether a point lies within the Appalachian service-area polygon.

    ``polygon`` may be supplied (a shapely geometry) to avoid re-reading the KML
    on every call; if omitted it is loaded lazily from ``app_service_area.kml``.
    """
    if polygon is None:
        polygon = _load_region_polygon()
    return Point(lon, lat).within(polygon)


_REGION_POLYGON = None


def _load_region_polygon():
    global _REGION_POLYGON
    if _REGION_POLYGON is None:
        import geopandas as gpd

        _REGION_POLYGON = gpd.read_file("app_service_area.kml").geometry.iloc[0]
    return _REGION_POLYGON
