"""FAA CIFP (ARINC 424-18) parser.

Turns the fixed-width ``FAACIFP18`` file into an in-memory model:

    Cifp
      .approaches : list[Approach]   (Approach -> Transition -> [Leg])
      .fixes      : dict[(ident, section, subsection)] -> Fix   (coordinate index)
      .runways    : dict[(airport, runway)] -> Runway
      .localizers : dict[(airport, runway)] -> Localizer

Field offsets are the ones **verified against real records** and documented in
``tool/arinc424_offsets.md``. Read the raw file as ``latin-1``; records are 132
chars. Two logical passes: (1) build the coordinate index from every
coordinate-bearing record, (2) assemble procedures and resolve each leg's fix
coordinates through the index.

CLI::

    uv run python tool/cifp.py KAVL           # print an airport's approaches
    uv run python tool/cifp.py --stats        # parse-wide counts
    uv run python tool/cifp.py --sqlite a.db  # emit SQLite tables
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from os.path import expanduser


# --------------------------------------------------------------------------- #
# Data-file location
# --------------------------------------------------------------------------- #

_CIFP_CANDIDATES = [
    "FAACIFP18",
    "CIFP_260709/FAACIFP18",
    expanduser("~/Documents/CIFP/FAACIFP18"),
]


def find_cifp(path: str | None = None) -> str:
    """Resolve the FAACIFP18 path (arg > APPYAIR_CIFP env > known locations)."""
    for cand in [path, os.environ.get("APPYAIR_CIFP"), *_CIFP_CANDIDATES]:
        if cand and os.path.exists(cand):
            return cand
    raise FileNotFoundError(
        "FAACIFP18 not found. Pass --cifp PATH, set APPYAIR_CIFP, or place the "
        "file at ./FAACIFP18 or ./CIFP_260709/FAACIFP18."
    )


# --------------------------------------------------------------------------- #
# Coordinate parsing (ARINC 424 packed lat/lon)
# --------------------------------------------------------------------------- #

def parse_lat(s: str) -> float | None:
    """``N DDMMSSss`` -> signed decimal degrees (ss = hundredths of a second)."""
    s = s.strip()
    if len(s) < 9 or s[0] not in "NS":
        return None
    d = s[1:]
    try:
        val = int(d[0:2]) + int(d[2:4]) / 60 + (int(d[4:6]) + int(d[6:8]) / 100) / 3600
    except ValueError:
        return None
    return -val if s[0] == "S" else val


def parse_lon(s: str) -> float | None:
    """``W DDDMMSSss`` -> signed decimal degrees."""
    s = s.strip()
    if len(s) < 10 or s[0] not in "EW":
        return None
    d = s[1:]
    try:
        val = int(d[0:3]) + int(d[3:5]) / 60 + (int(d[5:7]) + int(d[7:9]) / 100) / 3600
    except ValueError:
        return None
    return -val if s[0] == "W" else val


def _course(s: str) -> float | None:
    """4-char magnetic course field ``1670`` -> 167.0 degrees, else None."""
    s = s.strip()
    if not s or not s.isdigit():
        return None
    return int(s) / 10.0


def _vert_angle(s: str) -> float | None:
    """Vertical-angle field ``-300`` -> 3.00 (deg, magnitude), else None."""
    s = s.strip()
    if not s:
        return None
    try:
        return abs(int(s)) / 100.0
    except ValueError:
        return None


def _alt_ft(s: str) -> int | None:
    """Altitude field to feet. Handles ``05600`` and ``FL180``; blank -> None."""
    s = s.strip()
    if not s:
        return None
    if s.upper().startswith("FL"):
        try:
            return int(s[2:]) * 100
        except ValueError:
            return None
    try:
        return int(s)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

@dataclass
class Fix:
    ident: str
    section: str
    subsection: str
    lat: float | None
    lon: float | None
    elev_ft: float | None = None
    region: str = ""
    airport: str = ""      # scope for airport (P-section) fixes; "" for E/D


@dataclass
class Runway:
    airport: str
    ident: str            # e.g. "RW17"
    lat: float | None
    lon: float | None
    thr_elev_ft: float | None
    tch_ft: float | None
    bearing_deg: float | None
    length_ft: int | None


@dataclass
class Localizer:
    airport: str
    ident: str
    runway: str
    bearing_deg: float | None
    lat: float | None
    lon: float | None
    freq_mhz: float | None


@dataclass
class Leg:
    seq: int
    transition_ident: str
    route_type: str
    fix_ident: str
    fix_section: str
    fix_subsection: str
    fix_region: str
    path_terminator: str
    course_mag: float | None
    alt_desc: str
    alt1_ft: int | None
    alt2_ft: int | None
    speed_limit: int | None
    wpt_desc: str          # 4-char waypoint description (cols 40-43)
    vert_angle_deg: float | None
    lat: float | None = None
    lon: float | None = None

    # --- fix-role flags (col 43) ---
    @property
    def is_faf(self) -> bool:
        return self.wpt_desc[3:4] == "F"

    @property
    def is_map(self) -> bool:
        return self.wpt_desc[3:4] == "M"

    @property
    def is_iaf(self) -> bool:
        return self.wpt_desc[3:4] in ("A", "B", "C")

    @property
    def is_if(self) -> bool:
        return self.wpt_desc[3:4] == "I"

    @property
    def is_stepdown(self) -> bool:
        return self.wpt_desc[3:4] == "S"

    @property
    def has_alt_constraint(self) -> bool:
        return bool(self.alt_desc.strip()) or self.alt1_ft is not None


# Path terminators that are heading/vector legs (no terminating fix coordinate).
HEADING_TERMINATORS = {
    "VA", "VD", "VI", "VM", "VR", "CA", "CD", "CI", "CR", "FA", "FM", "FC", "FD",
}
# Course-reversal terminators.
REVERSAL_TERMINATORS = {"PI", "HF", "HM", "HA"}
# Arc terminators.
ARC_TERMINATORS = {"AF", "RF"}


@dataclass
class Transition:
    ident: str
    legs: list[Leg] = field(default_factory=list)


@dataclass
class Approach:
    airport_icao: str
    proc_ident: str
    runway_ident: str
    transitions: list[Transition] = field(default_factory=list)

    @property
    def is_ils(self) -> bool:
        return self.proc_ident.startswith("I")

    @property
    def is_loc(self) -> bool:
        return self.proc_ident.startswith("L")

    def all_legs(self) -> list[Leg]:
        return [leg for t in self.transitions for leg in t.legs]

    def final_transition(self) -> Transition | None:
        """The transition with a blank ident = final + missed segment."""
        for t in self.transitions:
            if t.ident == "":
                return t
        return None


@dataclass
class Cifp:
    approaches: list[Approach]
    fixes: dict
    runways: dict
    localizers: dict

    def approaches_for(self, airport: str) -> list[Approach]:
        return [a for a in self.approaches if a.airport_icao == airport]


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _s(r: str, a: int, b: int) -> str:
    """1-indexed inclusive slice."""
    return r[a - 1 : b]


def _index_key_for_record(r: str):
    """Return ``(airport, ident, section, subsection)`` for a coordinate record.

    Airport (``P``) records store the subsection in col 13 and are **scoped to
    their airport** (cols 7-10) — runway/waypoint idents like ``RW17`` are not
    nationally unique. Enroute (``E``) and navaid (``D``) records store the
    subsection in col 6 and are global (``airport = ""``). Returns ``None`` for
    records we do not index.
    """
    section = _s(r, 5, 5)
    if section == "P":
        subsection = _s(r, 13, 13)
        if subsection not in ("A", "C", "G", "I", "N"):
            return None
        airport = _s(r, 7, 10).strip()
    elif section == "E":
        subsection = _s(r, 6, 6)
        if subsection != "A":
            return None
        airport = ""
    elif section == "D":
        subsection = _s(r, 6, 6)  # ' ' = VHF navaid, 'B' = NDB
        if subsection not in (" ", "B"):
            return None
        airport = ""
    else:
        return None
    ident = _s(r, 14, 18).strip()
    if not ident:
        return None
    return airport, ident, section, subsection


def _build_coordinate_index(lines):
    fixes: dict = {}
    runways: dict = {}
    localizers: dict = {}

    for r in lines:
        if not r or r[0] not in "ST":
            continue
        key = _index_key_for_record(r)
        if key is None:
            continue
        airport, ident, section, subsection = key
        lat = parse_lat(_s(r, 33, 41))
        lon = parse_lon(_s(r, 42, 51))
        region = _s(r, 20, 21).strip()

        elev = None
        if section == "P" and subsection == "G":  # runway threshold
            elev = _alt_ft(_s(r, 67, 71))
            runways[(airport, ident)] = Runway(
                airport=airport,
                ident=ident,
                lat=lat,
                lon=lon,
                thr_elev_ft=elev,
                tch_ft=_alt_ft(_s(r, 76, 77)),
                bearing_deg=_course(_s(r, 28, 31)),
                length_ft=_alt_ft(_s(r, 23, 27)),
            )
        elif section == "P" and subsection == "I":  # localizer / GS
            rwy = _s(r, 28, 32).strip()
            freq = _alt_ft(_s(r, 23, 27))
            localizers[(airport, rwy)] = Localizer(
                airport=airport,
                ident=ident,
                runway=rwy,
                bearing_deg=_course(_s(r, 52, 55)),
                lat=lat,
                lon=lon,
                freq_mhz=freq / 100.0 if freq is not None else None,
            )

        # Key airport (P) fixes by airport; E/D fixes globally by region.
        # First occurrence wins.
        fixes.setdefault(
            (airport, ident, section, subsection),
            Fix(ident, section, subsection, lat, lon, elev, region, airport),
        )

    return fixes, runways, localizers


def _parse_leg(r: str) -> Leg:
    return Leg(
        seq=int(_s(r, 27, 29)) if _s(r, 27, 29).strip().isdigit() else 0,
        transition_ident=_s(r, 21, 25).strip(),
        route_type=_s(r, 20, 20),
        fix_ident=_s(r, 30, 34).strip(),
        fix_section=_s(r, 37, 37).strip(),
        fix_subsection=_s(r, 38, 38).strip(),
        fix_region=_s(r, 35, 36).strip(),
        path_terminator=_s(r, 48, 49).strip(),
        course_mag=_course(_s(r, 71, 74)),
        alt_desc=_s(r, 83, 83),
        alt1_ft=_alt_ft(_s(r, 85, 89)),
        alt2_ft=_alt_ft(_s(r, 90, 94)),
        speed_limit=_alt_ft(_s(r, 100, 102)),
        wpt_desc=_s(r, 40, 43),
        vert_angle_deg=_vert_angle(_s(r, 103, 106)),
    )


def _runway_from_proc(proc_ident: str, legs: list[Leg]) -> str:
    """Best runway ident for an approach: MAP runway leg, else parse the ident."""
    for leg in legs:
        if leg.fix_ident.startswith("RW"):
            return leg.fix_ident
    digits = "".join(c for c in proc_ident[1:] if c.isdigit())
    return f"RW{digits}" if digits else ""


def _resolve_coords(leg: Leg, fixes: dict, airport: str) -> None:
    """Resolve a leg's fix coordinates through the index.

    Airport (``P``) fixes are scoped to this approach's airport; enroute/navaid
    (``E``/``D``) fixes are global. Heading/vector legs carry no fix and stay None.
    """
    if not leg.fix_ident or not leg.fix_section:
        return
    if leg.fix_section == "P":
        scope = airport
    else:
        scope = ""
    fx = fixes.get((scope, leg.fix_ident, leg.fix_section, leg.fix_subsection))
    if fx is not None:
        leg.lat, leg.lon = fx.lat, fx.lon


def load_cifp(path: str | None = None) -> Cifp:
    """Parse FAACIFP18 into a :class:`Cifp` model."""
    cifp_path = find_cifp(path)
    with open(cifp_path, encoding="latin-1") as fh:
        lines = [ln.rstrip("\n") for ln in fh]

    fixes, runways, localizers = _build_coordinate_index(lines)

    # Pass 2: assemble approach procedures (section P, subsection F).
    # grouped[(airport, proc)] = {transition_ident: [Leg, ...]}
    grouped: dict = {}
    order: list = []
    for r in lines:
        if not r or r[0] not in "ST":
            continue
        if _s(r, 5, 5) != "P" or _s(r, 13, 13) != "F":
            continue
        # Skip continuation records: primary rows carry '0' or '1' in col 39.
        if _s(r, 39, 39) not in ("0", "1", " ", ""):
            continue
        airport = _s(r, 7, 10).strip()
        proc = _s(r, 14, 19).strip()
        leg = _parse_leg(r)
        akey = (airport, proc)
        if akey not in grouped:
            grouped[akey] = {}
            order.append(akey)
        grouped[akey].setdefault(leg.transition_ident, []).append(leg)

    approaches: list[Approach] = []
    for airport, proc in order:
        trans_map = grouped[(airport, proc)]
        transitions = []
        all_legs_flat = []
        for tid, legs in trans_map.items():
            legs.sort(key=lambda x: x.seq)
            for leg in legs:
                _resolve_coords(leg, fixes, airport)
            all_legs_flat.extend(legs)
            transitions.append(Transition(ident=tid, legs=legs))
        # Put the final/missed (blank ident) transition last for readability.
        transitions.sort(key=lambda t: (t.ident == "", t.ident))
        approaches.append(
            Approach(
                airport_icao=airport,
                proc_ident=proc,
                runway_ident=_runway_from_proc(proc, all_legs_flat),
                transitions=transitions,
            )
        )

    return Cifp(approaches=approaches, fixes=fixes, runways=runways, localizers=localizers)


# --------------------------------------------------------------------------- #
# SQLite emit
# --------------------------------------------------------------------------- #

def emit_sqlite(cifp: Cifp, db_path: str) -> None:
    import sqlite3

    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE approaches(
            id INTEGER PRIMARY KEY, airport TEXT, proc_ident TEXT,
            runway TEXT, is_ils INTEGER);
        CREATE TABLE legs(
            approach_id INTEGER, transition TEXT, seq INTEGER, fix_ident TEXT,
            fix_section TEXT, fix_subsection TEXT, path_terminator TEXT,
            course_mag REAL, alt_desc TEXT, alt1_ft INTEGER, alt2_ft INTEGER,
            speed_limit INTEGER, wpt_desc TEXT, vert_angle_deg REAL,
            is_faf INTEGER, is_map INTEGER, lat REAL, lon REAL);
        CREATE TABLE fixes(
            airport TEXT, ident TEXT, section TEXT, subsection TEXT, lat REAL,
            lon REAL, elev_ft REAL, region TEXT);
        CREATE TABLE runways(
            airport TEXT, ident TEXT, lat REAL, lon REAL, thr_elev_ft REAL,
            tch_ft REAL, bearing_deg REAL, length_ft INTEGER);
        CREATE TABLE localizers(
            airport TEXT, ident TEXT, runway TEXT, bearing_deg REAL,
            lat REAL, lon REAL, freq_mhz REAL);
        """
    )
    for i, a in enumerate(cifp.approaches):
        cur.execute(
            "INSERT INTO approaches VALUES(?,?,?,?,?)",
            (i, a.airport_icao, a.proc_ident, a.runway_ident, int(a.is_ils)),
        )
        for t in a.transitions:
            for leg in t.legs:
                cur.execute(
                    "INSERT INTO legs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        i, t.ident, leg.seq, leg.fix_ident, leg.fix_section,
                        leg.fix_subsection, leg.path_terminator, leg.course_mag,
                        leg.alt_desc, leg.alt1_ft, leg.alt2_ft, leg.speed_limit,
                        leg.wpt_desc, leg.vert_angle_deg, int(leg.is_faf),
                        int(leg.is_map), leg.lat, leg.lon,
                    ),
                )
    for fx in cifp.fixes.values():
        cur.execute(
            "INSERT INTO fixes VALUES(?,?,?,?,?,?,?,?)",
            (fx.airport, fx.ident, fx.section, fx.subsection, fx.lat, fx.lon,
             fx.elev_ft, fx.region),
        )
    for rw in cifp.runways.values():
        cur.execute(
            "INSERT INTO runways VALUES(?,?,?,?,?,?,?,?)",
            (rw.airport, rw.ident, rw.lat, rw.lon, rw.thr_elev_ft, rw.tch_ft,
             rw.bearing_deg, rw.length_ft),
        )
    for lz in cifp.localizers.values():
        cur.execute(
            "INSERT INTO localizers VALUES(?,?,?,?,?,?,?)",
            (lz.airport, lz.ident, lz.runway, lz.bearing_deg, lz.lat, lz.lon, lz.freq_mhz),
        )
    con.commit()
    con.close()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _print_airport(cifp: Cifp, airport: str) -> None:
    apps = cifp.approaches_for(airport)
    if not apps:
        raise SystemExit(f"No approaches found for {airport} in the CIFP.")
    print(f"Airport: {airport} - {len(apps)} approach procedure(s)")
    ils = [a for a in apps if a.is_ils]
    print(f"ILS approaches: {', '.join(a.proc_ident for a in ils) or '(none)'}")
    for a in apps:
        rw = cifp.runways.get((airport, a.runway_ident))
        tag = "ILS" if a.is_ils else ("LOC" if a.is_loc else "RNAV/other")
        print(
            f"\n  {a.proc_ident:8} [{tag}]  runway {a.runway_ident or '?'}"
            + (f"  thr_elev {rw.thr_elev_ft:.0f} ft" if rw and rw.thr_elev_ft else "")
        )
        for t in a.transitions:
            label = t.ident or "(final/missed)"
            print(f"    transition {label}: {len(t.legs)} legs")
            for leg in t.legs:
                role = (
                    "FAF" if leg.is_faf else "MAP" if leg.is_map
                    else "IAF" if leg.is_iaf else "IF" if leg.is_if
                    else "SDF" if leg.is_stepdown else ""
                )
                crs = f"{leg.course_mag:5.1f}" if leg.course_mag is not None else "  -  "
                coord = (
                    f"({leg.lat:.4f},{leg.lon:.4f})"
                    if leg.lat is not None else ""
                )
                va = f" gp{leg.vert_angle_deg:.2f}" if leg.vert_angle_deg else ""
                print(
                    f"      {leg.seq:>3} {leg.fix_ident:<6} {leg.path_terminator:<2} "
                    f"crs {crs} {role:<3}{va} {coord}"
                )


def main() -> None:
    ap = argparse.ArgumentParser(description="Parse FAA CIFP (ARINC 424-18).")
    ap.add_argument("airport", nargs="?", help="Airport ICAO ident to print (e.g. KAVL)")
    ap.add_argument("--cifp", help="Path to FAACIFP18")
    ap.add_argument("--sqlite", metavar="DB", help="Emit parsed data to a SQLite DB")
    ap.add_argument("--stats", action="store_true", help="Print parse-wide statistics")
    args = ap.parse_args()

    cifp = load_cifp(args.cifp)

    if args.sqlite:
        emit_sqlite(cifp, args.sqlite)
        print(f"Wrote {args.sqlite}: "
              f"{len(cifp.approaches)} approaches, {len(cifp.fixes)} fixes, "
              f"{len(cifp.runways)} runways, {len(cifp.localizers)} localizers")

    if args.stats:
        ils = [a for a in cifp.approaches if a.is_ils]
        loc = [a for a in cifp.approaches if a.is_loc]
        print(f"Approaches: {len(cifp.approaches)}  ILS: {len(ils)}  LOC: {len(loc)}")
        print(f"Fixes: {len(cifp.fixes)}  Runways: {len(cifp.runways)}  "
              f"Localizers: {len(cifp.localizers)}")

    if args.airport:
        _print_airport(cifp, args.airport)

    if not (args.sqlite or args.stats or args.airport):
        ap.print_help()


if __name__ == "__main__":
    main()
