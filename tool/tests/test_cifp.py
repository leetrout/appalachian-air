"""Coordinate-parser unit tests + a KAVL integration test over real FAACIFP18."""

import math

import cifp
from conftest import requires_cifp


# --------------------------------------------------------------------------- #
# Unit: packed coordinate parsing (hand-computed)
# --------------------------------------------------------------------------- #

def test_parse_lat_kavl_faf():
    # KEANS terminal waypoint: N35 32 02.60
    val = cifp.parse_lat("N35320260")
    assert math.isclose(val, 35 + 32 / 60 + 2.60 / 3600, rel_tol=0, abs_tol=1e-9)
    assert math.isclose(val, 35.534056, abs_tol=1e-5)


def test_parse_lon_kavl_faf():
    # KEANS: W082 35 09.91  -> negative (west)
    val = cifp.parse_lon("W082350991")
    assert math.isclose(val, -(82 + 35 / 60 + 9.91 / 3600), abs_tol=1e-9)
    assert math.isclose(val, -82.586086, abs_tol=1e-5)


def test_parse_lat_south_negative():
    assert cifp.parse_lat("S33000000") == -33.0


def test_parse_lon_east_positive():
    assert cifp.parse_lon("E010300000") == 10.5


def test_parse_coords_reject_garbage():
    assert cifp.parse_lat("") is None
    assert cifp.parse_lat("X12345678") is None
    assert cifp.parse_lon("W0000") is None


def test_course_field():
    assert cifp._course("1670") == 167.0
    assert cifp._course("0000") == 0.0
    assert cifp._course("    ") is None


def test_vert_angle_field():
    assert cifp._vert_angle("-300") == 3.0
    assert cifp._vert_angle("-320") == 3.2
    assert cifp._vert_angle("    ") is None


def test_alt_field():
    assert cifp._alt_ft("05600") == 5600
    assert cifp._alt_ft("FL180") == 18000
    assert cifp._alt_ft("     ") is None


# --------------------------------------------------------------------------- #
# Integration: golden airport KAVL (Asheville)
# --------------------------------------------------------------------------- #

# Published KAVL geometry (FAA charts):
KAVL_FAF = (35.5341, -82.5861)   # KEANS, ILS RWY 17
KAVL_THR17 = (35.4464, -82.5467)  # RWY 17 threshold


@requires_cifp
def test_kavl_has_exactly_two_ils(model):
    ils = [a for a in model.approaches_for("KAVL") if a.is_ils]
    idents = sorted(a.proc_ident for a in ils)
    assert idents == ["I17", "I35"]
    # is_ils must select only I... procedures
    assert all(a.proc_ident.startswith("I") for a in ils)


@requires_cifp
def test_kavl_faf_within_tolerance(model):
    i17 = next(a for a in model.approaches_for("KAVL") if a.proc_ident == "I17")
    faf = next(l for l in i17.final_transition().legs if l.is_faf)
    assert faf.fix_ident == "KEANS"
    assert math.isclose(faf.lat, KAVL_FAF[0], abs_tol=0.01)
    assert math.isclose(faf.lon, KAVL_FAF[1], abs_tol=0.01)


@requires_cifp
def test_kavl_threshold_and_map_resolve_correctly(model):
    rw = model.runways.get(("KAVL", "RW17"))
    assert rw is not None
    # Threshold near published, not ocean / wrong hemisphere.
    assert math.isclose(rw.lat, KAVL_THR17[0], abs_tol=0.01)
    assert math.isclose(rw.lon, KAVL_THR17[1], abs_tol=0.01)
    # The MAP leg (a runway fix) must resolve to *this* airport's threshold,
    # not some identically-named RW17 elsewhere in the country.
    i17 = next(a for a in model.approaches_for("KAVL") if a.proc_ident == "I17")
    mapleg = next(l for l in i17.final_transition().legs if l.is_map)
    assert math.isclose(mapleg.lat, KAVL_THR17[0], abs_tol=0.01)
    assert math.isclose(mapleg.lon, KAVL_THR17[1], abs_tol=0.01)


@requires_cifp
def test_kavl_glidepath_and_tch_plausible(model):
    i17 = next(a for a in model.approaches_for("KAVL") if a.proc_ident == "I17")
    mapleg = next(l for l in i17.final_transition().legs if l.is_map)
    assert math.isclose(mapleg.vert_angle_deg, 3.0, abs_tol=0.05)
    rw = model.runways.get(("KAVL", "RW17"))
    assert 40 <= rw.tch_ft <= 60
    assert 2000 <= rw.thr_elev_ft <= 2300  # Asheville field ~2165 ft


@requires_cifp
def test_kavl_final_course_matches_runway(model):
    i17 = next(a for a in model.approaches_for("KAVL") if a.proc_ident == "I17")
    faf = next(l for l in i17.final_transition().legs if l.is_faf)
    assert math.isclose(faf.course_mag, 167.0, abs_tol=1.0)
