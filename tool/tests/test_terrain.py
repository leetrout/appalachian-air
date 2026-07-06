"""Unit tests for terrain sampling helpers (no real DEM needed)."""

import math

import terrain


class FakeDEM:
    """Minimal stand-in for a rasterio dataset: constant elevation in metres."""

    def __init__(self, elev_m=305.0):  # ~1000 ft
        self.elev_m = elev_m
        self.sampled = []

    def sample(self, points):
        pts = list(points)
        self.sampled.append(pts)
        return [[self.elev_m] for _ in pts]


def test_km_to_deg_scales_with_latitude():
    lat0, lon0 = terrain.km_to_deg(0.0)
    lat45, lon45 = terrain.km_to_deg(45.0)
    # latitude scale is constant; longitude degrees-per-km grow toward the poles.
    assert math.isclose(lat0, lat45, rel_tol=1e-12)
    assert lon45 > lon0


def test_sample_line_endpoints_and_count():
    dem = FakeDEM(elev_m=305.0)
    pts = terrain.sample_line(-82.0, 35.0, -82.1, 35.1, dem=dem, step_nm=0.25)
    # Includes both endpoints.
    assert pts[0][0] == -82.0 and pts[0][1] == 35.0
    assert math.isclose(pts[-1][0], -82.1) and math.isclose(pts[-1][1], 35.1)
    # More than one sample for a multi-NM segment; feet conversion applied.
    assert len(pts) > 1
    assert math.isclose(pts[0][2], 305.0 * terrain.M_TO_FT, rel_tol=1e-9)


def test_sample_line_step_controls_density():
    dem = FakeDEM()
    coarse = terrain.sample_line(-82.0, 35.0, -82.0, 35.2, dem=dem, step_nm=1.0)
    fine = terrain.sample_line(-82.0, 35.0, -82.0, 35.2, dem=dem, step_nm=0.25)
    assert len(fine) > len(coarse)


def test_get_surrounding_elevation_grid_size():
    dem = FakeDEM(elev_m=100.0)
    elevs = terrain.get_surrounding_elevation(-82.0, 35.0, radius_km=2.0,
                                             step_km=1.0, dem=dem)
    # radius 2 / step 1 -> offsets -2..2 => 5 per axis => 25 points.
    assert len(elevs) == 25
    assert all(math.isclose(e, 100.0 * terrain.M_TO_FT, rel_tol=1e-9) for e in elevs)
