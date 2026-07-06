"""Terrain axis: how mountainous is an ILS approach *corridor*.

This is the DEM half of the two-axis model (the other is ``complexity.py``). For
each ILS approach we reconstruct the final approach segment (FAF -> landing
threshold) as a 3-D glidepath and sample the terrain beneath and beside it, then
score terrain-to-glidepath clearance. Catches valley-field / ridge-on-final
mismatches that a plain "mountainous airport" join misses.

Two levels (§2 of the plan):

* **Level A** (cheap join): ILS approach at an airport already flagged in
  ``mountain_airports.csv``. Emitted as the ``field_is_mountain`` column.
* **Level B** (the real signal): glidepath-corridor terrain clearance, below.

Glidepath MSL altitude at ``d`` NM from the threshold::

    gp_msl(d) = thr_elev_ft + tch_ft + d * 6076.12 * tan(gs_angle)

Clearance at a sample = ``gp_msl(d) - terrain_ft``. The corridor score is the
minimum clearance along the segment; we also report the peak terrain and its rise
above the threshold. Every component is emitted, never just the composite.

CLI::

    uv run python tool/approach_terrain.py KAVL          # per-approach printout
    uv run python tool/approach_terrain.py --list        # mountain_ils_approaches.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import os

import cifp
import terrain

FT_PER_NM = terrain.FT_PER_NM  # 6076.12
DEFAULT_GS_ANGLE = 3.0
LOW_CLEARANCE_FT = 500.0        # flag threshold for min glidepath clearance
# Within this distance of the threshold the glidepath is only ~TCH above the
# field, so tiny clearances are normal (you are landing). Judge intruding terrain
# beyond it; the flare zone is excluded from the min-clearance flag.
NEAR_THRESHOLD_NM = 1.0


# --------------------------------------------------------------------------- #
# Pure geometry / scoring (no DEM — unit-testable)
# --------------------------------------------------------------------------- #

def haversine_nm(lat1, lon1, lat2, lon2) -> float:
    R_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_nm * math.asin(math.sqrt(a))


def glidepath_msl(d_nm: float, thr_elev_ft: float, tch_ft: float, gs_angle_deg: float) -> float:
    """MSL altitude of the glidepath ``d_nm`` before the threshold."""
    return thr_elev_ft + tch_ft + d_nm * FT_PER_NM * math.tan(math.radians(gs_angle_deg))


def score_corridor(
    samples: list[tuple[float, float, float]],
    thr_lat: float,
    thr_lon: float,
    thr_elev_ft: float,
    tch_ft: float,
    gs_angle_deg: float,
    near_threshold_nm: float = NEAR_THRESHOLD_NM,
) -> dict:
    """Score a sampled FAF->threshold corridor.

    ``samples`` is ``[(lon, lat, terrain_ft), ...]``; here ``terrain_ft`` is the
    representative (max cross-track) terrain at each along-track station.
    ``min_clearance_ft`` (and its low-clearance flag) is measured **beyond**
    ``near_threshold_nm`` so the normal near-zero clearance of the flare zone
    doesn't swamp the terrain-intrusion signal. ``max_terrain_ft`` /
    ``terrain_rise_ft`` are taken over the whole corridor. Returns the component
    breakdown alongside the composite ``min_clearance_ft``.
    """
    min_clear = math.inf
    min_clear_at_nm = None
    max_terrain = -math.inf
    for lon, lat, terr in samples:
        if terr is None or not math.isfinite(terr):
            continue
        if terr > max_terrain:
            max_terrain = terr
        d_nm = haversine_nm(lat, lon, thr_lat, thr_lon)
        if d_nm < near_threshold_nm:
            continue
        gp = glidepath_msl(d_nm, thr_elev_ft, tch_ft, gs_angle_deg)
        clear = gp - terr
        if clear < min_clear:
            min_clear, min_clear_at_nm = clear, d_nm
    if max_terrain == -math.inf:
        return {"scored": False}
    scored_clear = math.isfinite(min_clear)
    return {
        "scored": True,
        "min_clearance_ft": min_clear if scored_clear else None,
        "min_clearance_at_nm": min_clear_at_nm,
        "max_terrain_ft": max_terrain,
        "terrain_rise_ft": max_terrain - thr_elev_ft,
        "low_clearance": bool(scored_clear and min_clear < LOW_CLEARANCE_FT),
    }


# --------------------------------------------------------------------------- #
# DEM-backed analysis
# --------------------------------------------------------------------------- #

def _ils_final(approach: cifp.Approach):
    """Return ``(faf_leg, map_leg)`` for the approach's final segment, or None."""
    ft = approach.final_transition()
    if ft is None:
        return None
    faf = next((l for l in ft.legs if l.is_faf), None)
    mapleg = next((l for l in ft.legs if l.is_map), None)
    return faf, mapleg


def analyze_approach(
    approach: cifp.Approach,
    runway: cifp.Runway,
    dem,
    cross_radius_km: float = 1.0,
    step_nm: float = 0.25,
) -> dict | None:
    """Terrain-clearance analysis for one ILS approach. Needs an open DEM."""
    final = _ils_final(approach)
    if final is None:
        return None
    faf, mapleg = final
    if faf is None or faf.lat is None or runway is None or runway.lat is None:
        return None
    if runway.thr_elev_ft is None:
        return None

    gs_angle = (mapleg.vert_angle_deg if mapleg and mapleg.vert_angle_deg
                else faf.vert_angle_deg or DEFAULT_GS_ANGLE)
    tch = runway.tch_ft if runway.tch_ft is not None else 50.0

    # Sample terrain along the glidepath centreline, then widen each station with a
    # small cross-track box to catch ridges just off the localizer.
    centre = terrain.sample_line(faf.lon, faf.lat, runway.lon, runway.lat, dem=dem,
                                 step_nm=step_nm)
    widened = []
    for lon, lat, _elev in centre:
        box = terrain.get_surrounding_elevation(lon, lat, radius_km=cross_radius_km,
                                                step_km=cross_radius_km, dem=dem)
        box = [e for e in box if math.isfinite(e)]
        widened.append((lon, lat, max(box) if box else None))

    result = score_corridor(widened, runway.lat, runway.lon, runway.thr_elev_ft,
                            tch, gs_angle)
    if not result.get("scored"):
        return None
    result.update({
        "airport": approach.airport_icao,
        "proc_ident": approach.proc_ident,
        "runway": approach.runway_ident,
        "faf_ident": faf.fix_ident,
        "faf_lat": faf.lat, "faf_lon": faf.lon,
        "thr_lat": runway.lat, "thr_lon": runway.lon,
        "thr_elev_ft": runway.thr_elev_ft,
        "tch_ft": tch, "gs_angle_deg": gs_angle,
        "final_len_nm": haversine_nm(faf.lat, faf.lon, runway.lat, runway.lon),
        "final_course": faf.course_mag,
    })
    return result


# --------------------------------------------------------------------------- #
# Airport metadata (world-airports.csv / mountain_airports.csv) — optional
# --------------------------------------------------------------------------- #

def _load_airport_meta():
    """Return ``(names, mountain_idents)`` from CSVs if present, else ({}, set())."""
    names, mountain = {}, set()
    if os.path.exists("world-airports.csv"):
        import pandas as pd
        df = pd.read_csv("world-airports.csv", usecols=["ident", "name", "local_code"])
        for _, r in df.iterrows():
            names[r["ident"]] = (r.get("name", ""), r.get("local_code", ""))
    if os.path.exists("mountain_airports.csv"):
        import pandas as pd
        df = pd.read_csv("mountain_airports.csv")
        mountain = set(df["ident"].astype(str))
    return names, mountain


CSV_FIELDS = [
    "airport", "name", "proc_ident", "runway", "faf_ident", "final_len_nm",
    "final_course", "thr_elev_ft", "tch_ft", "gs_angle_deg",
    "min_clearance_ft", "min_clearance_at_nm", "max_terrain_ft", "terrain_rise_ft",
    "low_clearance", "field_is_mountain", "faf_lat", "faf_lon", "thr_lat", "thr_lon",
]


def run_list(cifp_model, dem, out_path, region_only=True, cross_radius_km=1.0,
             step_nm=0.25):
    names, mountain = _load_airport_meta()
    polygon = terrain._load_region_polygon() if region_only else None
    rows = []
    skipped_region = skipped_incomplete = 0
    for a in cifp_model.approaches:
        if not a.is_ils:
            continue
        rw = cifp_model.runways.get((a.airport_icao, a.runway_ident))
        if rw is None or rw.lat is None:
            skipped_incomplete += 1
            continue
        if region_only and not terrain.is_in_appalachia(rw.lon, rw.lat, polygon):
            skipped_region += 1
            continue
        res = analyze_approach(a, rw, dem, cross_radius_km, step_nm)
        if res is None:
            skipped_incomplete += 1
            continue
        nm = names.get(a.airport_icao, ("", ""))
        res["name"] = nm[0]
        res["field_is_mountain"] = a.airport_icao in mountain
        rows.append(res)

    rows.sort(key=lambda r: (r["min_clearance_ft"] is None,
                             r["min_clearance_ft"] if r["min_clearance_ft"] is not None
                             else math.inf))
    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"Wrote {out_path}: {len(rows)} ILS approaches "
          f"(skipped {skipped_region} out-of-region, {skipped_incomplete} incomplete)")
    if rows:
        print("\nTightest corridors (lowest min glidepath clearance beyond "
              f"{NEAR_THRESHOLD_NM:.0f} NM):")
        for r in rows[:10]:
            mc = ("   n/a" if r["min_clearance_ft"] is None
                  else f"{r['min_clearance_ft']:6.0f}")
            print(f"  {r['airport']} {r['proc_ident']:5} min_clear={mc}ft "
                  f"terrain_rise={r['terrain_rise_ft']:5.0f}ft  {r['name']}")


def run_airport(cifp_model, dem, airport, cross_radius_km=1.0, step_nm=0.25):
    names, mountain = _load_airport_meta()
    ils = [a for a in cifp_model.approaches_for(airport) if a.is_ils]
    if not ils:
        raise SystemExit(f"No ILS approaches found for {airport} in the CIFP.")
    name = names.get(airport, ("", ""))[0]
    print(f"Airport: {airport}" + (f" - {name}" if name else "")
          + (f"   [field flagged mountainous]" if airport in mountain else ""))
    for a in ils:
        rw = cifp_model.runways.get((airport, a.runway_ident))
        res = analyze_approach(a, rw, dem, cross_radius_km, step_nm) if rw else None
        print(f"\nApproach: {a.proc_ident}  (runway {a.runway_ident})")
        if res is None:
            print("  Could not score (missing FAF/threshold or DEM coverage).")
            continue
        ge = (f"https://earth.google.com/web/@{res['faf_lat']},{res['faf_lon']},"
              f"3000a,20000d,0y,0h,0t,0r")
        faa = f"https://www.faa.gov/air_traffic/flight_info/aeronav/procedures/?query={airport}"
        print(
            f"  FAF                  : {res['faf_ident']} "
            f"({res['faf_lat']:.4f}, {res['faf_lon']:.4f})\n"
            f"  Final course / length: {res['final_course']}deg / {res['final_len_nm']:.2f} NM\n"
            f"  Threshold elevation  : {res['thr_elev_ft']:.0f} ft  "
            f"(TCH {res['tch_ft']:.0f} ft, glidepath {res['gs_angle_deg']:.2f}deg)\n"
            f"  Min glidepath clearance : "
            + (f"{res['min_clearance_ft']:.0f} ft "
               f"(at {res['min_clearance_at_nm']:.1f} NM from threshold)"
               if res['min_clearance_ft'] is not None else "n/a") + "\n"
            f"  Max corridor terrain    : {res['max_terrain_ft']:.0f} ft "
            f"(rise {res['terrain_rise_ft']:.0f} ft above threshold)\n"
            f"  Low-clearance flag      : {res['low_clearance']}\n"
            f"  Google Earth (FAF)      : {ge}\n"
            f"  FAA procedures          : {faa}"
        )


def main():
    ap = argparse.ArgumentParser(description="ILS approach corridor terrain analysis.")
    ap.add_argument("airport", nargs="?", help="Airport ICAO ident (e.g. KAVL)")
    ap.add_argument("--list", action="store_true", help="Write mountain_ils_approaches.csv")
    ap.add_argument("--out", default="mountain_ils_approaches.csv")
    ap.add_argument("--cifp", help="Path to FAACIFP18")
    ap.add_argument("--dem", help="Path to DEM GeoTIFF (overrides APPYAIR_DEM)")
    ap.add_argument("--radius", type=float, default=1.0,
                    help="Cross-track sampling radius in km (default 1.0)")
    ap.add_argument("--step-nm", type=float, default=0.25,
                    help="Along-track sample spacing in NM (default 0.25)")
    ap.add_argument("--all-regions", action="store_true",
                    help="Do not restrict --list to the Appalachian polygon")
    args = ap.parse_args()

    model = cifp.load_cifp(args.cifp)
    dem = terrain.open_dem(args.dem)
    try:
        if args.list:
            run_list(model, dem, args.out, region_only=not args.all_regions,
                     cross_radius_km=args.radius, step_nm=args.step_nm)
        if args.airport:
            run_airport(model, dem, args.airport, cross_radius_km=args.radius,
                        step_nm=args.step_nm)
        if not (args.list or args.airport):
            ap.print_help()
    finally:
        dem.close()


if __name__ == "__main__":
    main()
