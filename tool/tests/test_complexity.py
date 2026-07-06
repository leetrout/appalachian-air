"""Unit tests for structural feature helpers + national golden/control ordering."""

import cifp
import complexity as cx
from conftest import requires_cifp


def make_leg(path_terminator="TF", course=None, wpt_desc="    ", **kw):
    """Minimal Leg factory for structural-feature tests."""
    defaults = dict(
        seq=kw.get("seq", 10), transition_ident=kw.get("transition_ident", ""),
        route_type="I", fix_ident=kw.get("fix_ident", "FIXAA"), fix_section="P",
        fix_subsection="C", fix_region="K7", path_terminator=path_terminator,
        course_mag=course, alt_desc=kw.get("alt_desc", " "),
        alt1_ft=kw.get("alt1_ft"), alt2_ft=None, speed_limit=kw.get("speed_limit"),
        wpt_desc=wpt_desc, vert_angle_deg=None,
    )
    return cifp.Leg(**defaults)


# --------------------------------------------------------------------------- #
# Unit: turn math
# --------------------------------------------------------------------------- #

def test_wrap180_shortest_signed_delta():
    assert cx._wrap180(10) == 10
    assert cx._wrap180(350) == -10
    assert cx._wrap180(-350) == 10
    assert cx._wrap180(190) == -170


def test_turn_stats_sums_absolute_deltas():
    legs = [make_leg("CF", 100), make_leg("CF", 130), make_leg("CF", 90)]
    total, mx = cx._turn_stats(legs)
    assert total == 30 + 40
    assert mx == 40


def test_turn_stats_excludes_arcs_and_headings():
    # AF/VA legs must not enter the turn sum (their course fields aren't bearings).
    legs = [make_leg("CF", 100), make_leg("AF", 200), make_leg("VA", 10),
            make_leg("CF", 110)]
    total, _ = cx._turn_stats(legs)
    assert total == 10  # only 100 -> 110


# --------------------------------------------------------------------------- #
# Unit: segmentation
# --------------------------------------------------------------------------- #

def _approach_from_final(final_legs, transitions=None):
    trans = [cifp.Transition(ident="", legs=final_legs)]
    for i, tl in enumerate(transitions or []):
        trans.append(cifp.Transition(ident=f"TR{i}", legs=tl))
    return cifp.Approach(airport_icao="KXXX", proc_ident="I09",
                         runway_ident="RW09", transitions=trans)


def test_segment_splits_final_and_missed_at_map():
    legs = [
        make_leg("IF", 90, "E  I"),
        make_leg("CF", 90, "E  F"),           # FAF
        make_leg("CF", 90, "GY M"),           # MAP
        make_leg("CA", None, "  M "),         # missed
        make_leg("HM", 270, "EE  "),          # missed hold
    ]
    seg = cx.segment_legs(_approach_from_final(legs))
    assert seg["scoreable"] and seg["faf_present"] and seg["map_present"]
    assert len(seg["final"]) == 3
    assert len(seg["missed"]) == 2


def test_segment_unscoreable_without_map():
    legs = [make_leg("IF", 90, "E  I"), make_leg("CF", 90, "E  F")]
    seg = cx.segment_legs(_approach_from_final(legs))
    assert not seg["scoreable"]


def test_missed_hold_not_counted_as_path_reversal():
    # The terminal missed hold (HM) must NOT inflate n_course_reversals.
    legs = [
        make_leg("IF", 90, "E  I"),
        make_leg("CF", 90, "E  F"),
        make_leg("CF", 90, "GY M"),
        make_leg("HM", 270, "EE  "),   # missed hold — excluded from path features
    ]
    feats = cx.compute_features(_approach_from_final(legs), runways={})
    assert feats["n_course_reversals"] == 0
    assert feats["map_ends_in_hold"] == 1


def test_path_reversal_in_transition_is_counted():
    legs = [make_leg("CF", 90, "E  F"), make_leg("CF", 90, "GY M")]
    trans = [[make_leg("PI", 270)]]  # procedure turn in a feeder
    feats = cx.compute_features(_approach_from_final(legs, trans), runways={})
    assert feats["n_course_reversals"] == 1


# --------------------------------------------------------------------------- #
# Unit: robust scaling edge cases
# --------------------------------------------------------------------------- #

def test_scale_feature_normal_range():
    assert cx.scale_feature(5, 0, 10) == 0.5
    assert cx.scale_feature(-1, 0, 10) == 0.0   # clipped
    assert cx.scale_feature(20, 0, 10) == 1.0   # clipped


def test_scale_feature_rare_feature_presence():
    # lo == hi (feature ~always zero in the population): presence -> 1.0.
    assert cx.scale_feature(1, 0, 0) == 1.0
    assert cx.scale_feature(0, 0, 0) == 0.0


# --------------------------------------------------------------------------- #
# Integration: national ordering (golden hard vs straight-in controls)
# --------------------------------------------------------------------------- #

@requires_cifp
def test_jackson_hole_is_top_decile(model):
    scored, _ = cx.score_all(model, types="all")
    n = len(scored)
    best_rank = min(
        i for i, s in enumerate(scored) if s["approach"].airport_icao == "KJAC"
    )
    assert best_rank < 0.10 * n  # hardest KJAC approach in the top 10%


@requires_cifp
def test_straight_in_controls_median_bottom_half(model):
    scored, _ = cx.score_all(model, types="all")
    n = len(scored)
    rank = {(s["approach"].airport_icao, s["approach"].proc_ident): i
            for i, s in enumerate(scored)}
    for apt in ("KMEM", "KATL", "KMCO"):
        ranks = sorted(
            rank[(a.airport_icao, a.proc_ident)]
            for a in model.approaches_for(apt)
            if a.is_ils and (a.airport_icao, a.proc_ident) in rank
        )
        assert ranks, f"no scored ILS for {apt}"
        median_rank = ranks[len(ranks) // 2]
        assert median_rank > 0.5 * n, f"{apt} median ILS not in bottom half"


@requires_cifp
def test_proxy_hard_scores_above_proxy_easy(model):
    scored, _ = cx.score_all(model, types="all")
    hard = [s["index"] for s in scored if s["features"]["proxy_hard"]]
    easy = [s["index"] for s in scored if not s["features"]["proxy_hard"]]
    assert hard and easy
    assert sum(hard) / len(hard) > 1.5 * (sum(easy) / len(easy))


@requires_cifp
def test_arc_approaches_rank_above_median(model):
    scored, _ = cx.score_all(model, types="all")
    n = len(scored)
    # Mean rank of DME-arc / RNP approaches should sit in the top half.
    arc_ranks = [
        i for i, s in enumerate(scored) if s["features"]["n_arcs"] > 0
    ]
    assert arc_ranks
    assert sum(arc_ranks) / len(arc_ranks) < 0.5 * n
