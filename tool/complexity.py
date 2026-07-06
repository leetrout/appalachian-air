"""Procedural-intricacy axis: structural complexity of the coded approach path.

This is the CIFP-only half of the two-axis model (the other is
``approach_terrain.py``). **No terrain, no DEM, no minima** — purely the shape of
the ARINC 424 leg sequence: course reversals, arcs, heading legs, turns,
step-downs, offsets, missed-approach geometry.

Pipeline (§9 of the plan):

1. Segment each approach into ``transitions`` / ``final`` / ``missed`` (segmenting
   wrong makes every downstream feature garbage — validated on golden airports).
2. Compute a raw structural feature vector per approach.
3. Robust-scale each feature over the **whole national population** (percentile
   min-max, which tolerates the heavy right skew of these counts).
4. Weighted sum -> 0-100 index, always emitted **with** the component breakdown
   and the raw feature vector so a high score explains itself.

CLI::

    uv run python tool/complexity.py --list                 # all US ILS, ranked
    uv run python tool/complexity.py --list --region appalachia
    uv run python tool/complexity.py --list --all-types     # every approach type
    uv run python tool/complexity.py KAVL                   # per-approach breakdown
"""

from __future__ import annotations

import argparse
import csv
import math

import cifp
from cifp import ARC_TERMINATORS, HEADING_TERMINATORS, REVERSAL_TERMINATORS

# Legs that track to a fix along a bearing — the only ones whose course we feed
# into the turn sum (arcs store radius/centre, headings/reversals are counted
# separately; §9.3).
FIX_COURSE_TERMINATORS = {"IF", "TF", "CF", "DF"}


# --------------------------------------------------------------------------- #
# Segmentation (§9.1)
# --------------------------------------------------------------------------- #

def segment_legs(approach: cifp.Approach) -> dict:
    """Split an approach into ``transitions`` / ``final`` / ``missed``.

    ``final`` = blank-ident-transition legs up to and including the MAP.
    ``missed`` = blank-ident legs after the MAP. Returns ``scoreable=False`` when
    there is no identifiable MAP (a wrong score is worse than none — §9.3).
    """
    transitions = [t.legs for t in approach.transitions if t.ident != ""]
    final_missed = approach.final_transition()
    final, missed, scoreable = [], [], False
    faf_present = map_present = False
    if final_missed is not None:
        legs = final_missed.legs
        map_idx = next((i for i, l in enumerate(legs) if l.is_map), None)
        if map_idx is not None:
            final = legs[: map_idx + 1]
            missed = legs[map_idx + 1 :]
            map_present = True
            faf_present = any(l.is_faf for l in final)
            scoreable = True
        else:
            final = legs  # no MAP flag — keep for diagnostics but not scoreable
    return {
        "transitions": transitions,
        "final": final,
        "missed": missed,
        "scoreable": scoreable,
        "faf_present": faf_present,
        "map_present": map_present,
    }


# --------------------------------------------------------------------------- #
# Feature helpers (§9.2 / §9.3)
# --------------------------------------------------------------------------- #

def _wrap180(deg: float) -> float:
    return ((deg + 180) % 360) - 180


def _turn_stats(legs: list[cifp.Leg]) -> tuple[float, float]:
    """(total_turn_deg, max_turn_deg) over consecutive fix-terminated legs.

    Arc/heading/reversal legs are excluded — their course fields are not bearings.
    """
    courses = [
        l.course_mag
        for l in legs
        if l.path_terminator in FIX_COURSE_TERMINATORS and l.course_mag is not None
    ]
    total = max_turn = 0.0
    for a, b in zip(courses, courses[1:]):
        t = abs(_wrap180(b - a))
        total += t
        max_turn = max(max_turn, t)
    return total, max_turn


def _count(legs, terminators) -> int:
    return sum(1 for l in legs if l.path_terminator in terminators)


def _final_course(final: list[cifp.Leg]) -> float | None:
    """Course of the last fix-terminated leg into the MAP/threshold (§9.3)."""
    for l in reversed(final):
        if l.path_terminator in FIX_COURSE_TERMINATORS and l.course_mag is not None:
            return l.course_mag
    return None


def _runway_bearing(approach: cifp.Approach, runways: dict) -> float | None:
    rw = runways.get((approach.airport_icao, approach.runway_ident))
    if rw is not None and rw.bearing_deg is not None:
        return rw.bearing_deg
    digits = "".join(c for c in approach.runway_ident if c.isdigit())
    return int(digits) * 10.0 if digits else None


# Feature name -> weight class (§9.4 step 3).
WEIGHT_CLASS = {
    "n_course_reversals": "high",
    "n_arcs": "high",
    "final_offset_deg": "high",
    "total_turn_deg": "medium",
    "n_heading_legs": "medium",
    "n_distinct_leg_types": "medium",
    "n_stepdowns": "medium",
    "map_turn_deg": "medium",
    "map_leg_count": "medium",
    "leg_count": "low",
    "transition_count": "low",
    "n_alt_constraints": "low",
    "n_speed_constraints": "low",
}
WEIGHTS = {"high": 3.0, "medium": 2.0, "low": 1.0}
FEATURES = list(WEIGHT_CLASS.keys())


def compute_features(approach: cifp.Approach, runways: dict) -> dict:
    """Raw structural feature vector for one approach (segment-aware).

    Leg-vocabulary features are computed over the **non-missed path** (feeders +
    final). Missed-approach boilerplate — the terminal hold and climb-to-altitude
    legs that nearly every procedure carries — would otherwise saturate
    n_course_reversals / n_heading_legs / n_distinct_leg_types and destroy their
    discriminating power (§9.1). The missed segment is scored on its own features.
    """
    seg = segment_legs(approach)
    final, missed, transitions = seg["final"], seg["missed"], seg["transitions"]
    path_legs = final + [l for t in transitions for l in t]  # everything but missed

    final_turn, _ = _turn_stats(final)
    trans_turns = [_turn_stats(t)[0] for t in transitions]
    max_trans_turn = max(trans_turns, default=0.0)
    _, max_turn_path = _turn_stats(path_legs)
    map_turn, _ = _turn_stats(missed)

    fc = _final_course(final)
    rb = _runway_bearing(approach, runways)
    final_offset = abs(_wrap180(fc - rb)) if (fc is not None and rb is not None) else 0.0

    # Step-downs: alt-constrained fixes strictly between FAF and MAP.
    n_stepdowns = 0
    if seg["faf_present"] and seg["map_present"]:
        faf_i = next(i for i, l in enumerate(final) if l.is_faf)
        map_i = next(i for i, l in enumerate(final) if l.is_map)
        for l in final[faf_i + 1 : map_i]:
            if l.has_alt_constraint:
                n_stepdowns += 1

    feats = {
        "n_course_reversals": _count(path_legs, REVERSAL_TERMINATORS),
        "n_arcs": _count(path_legs, ARC_TERMINATORS),
        "n_heading_legs": _count(path_legs, HEADING_TERMINATORS),
        "n_distinct_leg_types": len({l.path_terminator for l in path_legs if l.path_terminator}),
        "total_turn_deg": final_turn + max_trans_turn,
        "max_turn_deg": max_turn_path,
        "final_offset_deg": final_offset,
        "n_stepdowns": n_stepdowns,
        "n_alt_constraints": sum(1 for l in path_legs if l.has_alt_constraint),
        "n_speed_constraints": sum(1 for l in path_legs if l.speed_limit is not None),
        "map_leg_count": len(missed),
        "map_turn_deg": map_turn,
        "map_ends_in_hold": int(bool(missed) and missed[-1].path_terminator in ("HM", "HF")),
        "leg_count": len(path_legs),
        "transition_count": len(transitions),
    }
    # Free proxy labels for calibration (§9.5): genuine intricacy in the flown
    # path — RNP-AR arcs, procedure turns / holds-in-lieu, or an offset final.
    feats["proxy_hard"] = int(
        feats["n_arcs"] > 0
        or feats["n_course_reversals"] > 0
        or feats["final_offset_deg"] > 5.0
        or any(l.path_terminator == "RF" for l in path_legs)
    )
    feats["scoreable"] = seg["scoreable"]
    return feats


# --------------------------------------------------------------------------- #
# Robust scaling + scoring (§9.4)
# --------------------------------------------------------------------------- #

def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = q * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def build_scalers(rows: list[dict]) -> dict:
    """Per-feature (p10, p90) over the population for robust min-max scaling."""
    scalers = {}
    for f in FEATURES:
        vals = sorted(float(r[f]) for r in rows)
        scalers[f] = (_percentile(vals, 0.10), _percentile(vals, 0.90))
    return scalers


def scale_feature(x: float, lo: float, hi: float) -> float:
    """Robust min-max to [0,1]. Rare features (lo==hi) score 1.0 when present."""
    if hi > lo:
        return max(0.0, min(1.0, (x - lo) / (hi - lo)))
    return 1.0 if x > hi else 0.0


def score_row(feats: dict, scalers: dict) -> dict:
    """Return composite 0-100 index + per-feature scaled component contributions."""
    total_w = sum(WEIGHTS[WEIGHT_CLASS[f]] for f in FEATURES)
    components = {}
    acc = 0.0
    for f in FEATURES:
        lo, hi = scalers[f]
        s = scale_feature(float(feats[f]), lo, hi)
        w = WEIGHTS[WEIGHT_CLASS[f]]
        contrib = s * w / total_w * 100.0
        components[f] = {"raw": feats[f], "scaled": round(s, 3), "contrib": round(contrib, 2)}
        acc += contrib
    return {"index": round(acc, 1), "components": components}


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #

def score_all(model: cifp.Cifp, types="ils") -> tuple[list[dict], dict]:
    """Compute features for every approach, scale over the whole population, score.

    ``types``: 'ils' | 'ils_loc' | 'all'. Normalization baseline is always the
    whole national population regardless of the output filter (§9.4).
    """
    feature_rows = []
    for a in model.approaches:
        feats = compute_features(a, model.runways)
        feats["_approach"] = a
        feature_rows.append(feats)

    scoreable = [r for r in feature_rows if r["scoreable"]]
    scalers = build_scalers(scoreable or feature_rows)

    def keep(a: cifp.Approach) -> bool:
        if types == "all":
            return True
        if types == "ils_loc":
            return a.is_ils or a.is_loc
        return a.is_ils

    out = []
    for r in feature_rows:
        a = r["_approach"]
        if not keep(a) or not r["scoreable"]:
            continue
        scored = score_row(r, scalers)
        out.append({"approach": a, "features": r, "index": scored["index"],
                    "components": scored["components"]})
    out.sort(key=lambda x: x["index"], reverse=True)
    unscoreable = sum(1 for r in feature_rows if keep(r["_approach"]) and not r["scoreable"])
    return out, {"scalers": scalers, "unscoreable": unscoreable,
                 "population": len(scoreable)}


CSV_FIELDS = ["airport", "proc_ident", "runway", "index", "proxy_hard"] + FEATURES


def run_list(model, out_path, types="ils", region_only=False):
    scored, meta = score_all(model, types=types)
    polygon = None
    if region_only:
        import terrain
        polygon = terrain._load_region_polygon()

    rows = []
    for s in scored:
        a = s["approach"]
        if region_only:
            rw = model.runways.get((a.airport_icao, a.runway_ident))
            if rw is None or rw.lat is None:
                continue
            import terrain
            if not terrain.is_in_appalachia(rw.lon, rw.lat, polygon):
                continue
        row = {"airport": a.airport_icao, "proc_ident": a.proc_ident,
               "runway": a.runway_ident, "index": s["index"],
               "proxy_hard": s["features"]["proxy_hard"]}
        for f in FEATURES:
            row[f] = s["features"][f]
        rows.append(row)

    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {out_path}: {len(rows)} approaches "
          f"(population={meta['population']}, unscoreable={meta['unscoreable']})")
    print("\nMost procedurally complex:")
    for row in rows[:15]:
        print(f"  {row['airport']} {row['proc_ident']:6} index={row['index']:5.1f} "
              f"rev={row['n_course_reversals']} arc={row['n_arcs']} "
              f"offset={row['final_offset_deg']:.0f} turn={row['total_turn_deg']:.0f}")


def run_airport(model, airport, types="all"):
    scored, meta = score_all(model, types="all")
    mine = [s for s in scored if s["approach"].airport_icao == airport]
    if not mine:
        raise SystemExit(f"No scoreable approaches for {airport}.")
    print(f"Airport: {airport} — procedural complexity (0-100)\n")
    for s in sorted(mine, key=lambda x: x["index"], reverse=True):
        a = s["approach"]
        tag = "ILS" if a.is_ils else "LOC" if a.is_loc else "RNAV/other"
        print(f"{a.proc_ident} [{tag}] runway {a.runway_ident}:  INDEX = {s['index']}")
        comps = s["components"]
        for f in sorted(FEATURES, key=lambda k: comps[k]["contrib"], reverse=True):
            c = comps[f]
            if c["raw"] or c["contrib"]:
                print(f"    {f:22} raw={c['raw']:<7} scaled={c['scaled']:.2f} "
                      f"contrib={c['contrib']:.2f}  [{WEIGHT_CLASS[f]}]")
        print()


def main():
    ap = argparse.ArgumentParser(description="Procedural-complexity scoring of CIFP approaches.")
    ap.add_argument("airport", nargs="?", help="Airport ICAO ident (e.g. KAVL)")
    ap.add_argument("--list", action="store_true", help="Write complex_approaches.csv")
    ap.add_argument("--out", default="complex_approaches.csv")
    ap.add_argument("--cifp", help="Path to FAACIFP18")
    ap.add_argument("--region", choices=["appalachia"], help="Restrict --list to a region")
    ap.add_argument("--all-types", action="store_true", help="Score all approach types, not just ILS")
    ap.add_argument("--ils-loc", action="store_true", help="Include LOC as well as ILS")
    args = ap.parse_args()

    model = cifp.load_cifp(args.cifp)
    types = "all" if args.all_types else "ils_loc" if args.ils_loc else "ils"

    if args.list:
        run_list(model, args.out, types=types, region_only=(args.region == "appalachia"))
    if args.airport:
        run_airport(model, args.airport)
    if not (args.list or args.airport):
        ap.print_help()


if __name__ == "__main__":
    main()
