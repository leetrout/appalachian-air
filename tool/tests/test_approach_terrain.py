"""Unit tests for the terrain-axis glidepath + corridor scoring math."""

import math

import approach_terrain as at


def test_glidepath_at_threshold_is_tch_above_elevation():
    # d=0 -> exactly threshold elevation + TCH.
    assert math.isclose(at.glidepath_msl(0.0, 2164, 55, 3.0), 2219.0, abs_tol=1e-6)


def test_glidepath_climbs_with_distance():
    # KAVL I17: ~4002 ft at the 5.6 NM FAF on a 3.0 deg path.
    gp = at.glidepath_msl(5.6, 2164, 55, 3.0)
    assert 3950 < gp < 4050
    # Monotonic increase away from the runway.
    assert at.glidepath_msl(6.0, 2164, 55, 3.0) > gp


def test_haversine_known_distance():
    # ~1 arc-minute of latitude is ~1 NM.
    d = at.haversine_nm(35.0, -82.0, 35.0 + 1 / 60.0, -82.0)
    assert math.isclose(d, 1.0, abs_tol=0.02)


def test_score_corridor_flags_terrain_above_glidepath():
    thr_lat, thr_lon, thr_elev = 35.4464, -82.5467, 2164.0
    north = lambda nm: thr_lat + nm / 60.0
    # Ridge (4300 ft) planted at the 5.6 NM FAF where the glidepath is only ~4000.
    samples = [
        (thr_lon, north(0.0), 2200.0),
        (thr_lon, north(2.8), 2500.0),
        (thr_lon, north(5.6), 4300.0),
    ]
    res = at.score_corridor(samples, thr_lat, thr_lon, thr_elev, 55, 3.0)
    assert res["scored"]
    assert res["min_clearance_ft"] < 0            # terrain penetrates the glidepath
    assert res["low_clearance"]
    assert math.isclose(res["max_terrain_ft"], 4300.0)
    assert math.isclose(res["terrain_rise_ft"], 4300.0 - 2164.0)
    assert res["min_clearance_at_nm"] > 5.0       # tightest point is at the ridge


def test_score_corridor_clean_when_terrain_low():
    thr_lat, thr_lon, thr_elev = 35.0, -82.0, 1000.0
    north = lambda nm: thr_lat + nm / 60.0
    samples = [(thr_lon, north(nm), 900.0) for nm in (0.0, 2.0, 4.0)]
    res = at.score_corridor(samples, thr_lat, thr_lon, thr_elev, 50, 3.0)
    assert res["scored"]
    assert res["min_clearance_ft"] > 0
    assert not res["low_clearance"]


def test_score_corridor_unscored_when_all_nodata():
    res = at.score_corridor(
        [(-82.0, 35.0, float("nan")), (-82.0, 35.1, None)],
        35.0, -82.0, 1000.0, 50, 3.0,
    )
    assert not res.get("scored")
