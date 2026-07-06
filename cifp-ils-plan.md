# Plan: CIFP ILS Approach Analysis for `appalachian-air`

**For:** Claude Code, running locally on Windows against the `leetrout/appalachian-air` repo.

**Goal:** Parse FAA CIFP into a queryable model, then score ILS approaches along **two independent axes**:

- **Terrain axis (§3.2):** approaches whose *corridor* runs through mountainous terrain — not just approaches at mountainous airports. Reuses the existing DEM sampling machinery.
- **Procedural-intricacy axis (§9):** structural complexity of the coded path itself (turns, course reversals, arcs, step-downs). CIFP-only, no terrain.

The two axes are deliberately separate scores — a Telluride-style approach is "hard" for terrain reasons; a spaghetti RNP transition is "hard" for procedural reasons. Don't blend them into one index.

---

## 0. Read this first — non-negotiable ordering

The single biggest risk is **wrong fixed-width column offsets** for the ARINC 424 records in `FAACIFP18`. The offsets in this document are a *starting hypothesis*, not ground truth. Do **not** ship a parser built on unverified offsets.

**Step 0 (before writing the real parser):**

1. Locate the downloaded `FAACIFP18` (ARINC 424-18, fixed-width, ~132-char records). Confirm width/structure: `Get-Content FAACIFP18 -TotalCount 5` (PowerShell).
2. Pull authoritative field layouts from the **FAA CIFP Readme**: https://aeronav.faa.gov/Upload_313-d/cifp/CIFP%20Readme.pdf . Keep the relevant tables in the repo as reference. Trust it over this document.
3. Write a throwaway script that prints every record line for one **known Appalachian ILS airport** (§6) and manually confirm each field slice lands where this plan claims. Adjust offsets, then proceed.

Only after offsets are confirmed against real records do you build the modules.

---

## 1. Repo conventions to match

- Run manager: **`uv`** (`uv run python tool/...`); add deps via `uv`.
- Code lives in `tool/`. Follow the style in `tool/filter_elev.py` and `tool/inspect_airport.py`.
- Airport table: `world-airports.csv` (ourairports schema — `ident`, `latitude_deg`, `longitude_deg`, `elevation_ft`, `type`, `local_code`, `name`).
- Region polygon: `app_service_area.kml` (geopandas).
- DEM: merged GeoTIFF at `~/Documents/mosaic/merged_dem.tif`, sampled with `rasterio`; elevations in **meters** → feet `* 3.28084`.
- Existing reusable fn: `get_surrounding_elevation(lon, lat, radius_km, step_km=1.0, dem=None) -> list[float]` (feet). **Reuse it; do not reimplement DEM sampling.**

---

## 2. What "ILS approach in the mountains" means (terrain axis model)

Two levels; implement both, gate behind flags:

- **Level A — cheap join (ship first):** ILS approach at an airport already in `mountain_airports.csv` / `mountain_top_airports.csv`. No new coordinates beyond the airport ident — pure join. Fast baseline + sanity check for Level B.
- **Level B — corridor terrain (the real signal):** reconstruct the **final approach segment** (FAF → landing threshold) as a 3D line via the glidepath, sample terrain along/under it with the DEM, score terrain-to-glidepath clearance. Catches valley-field/ridge-final mismatches.

ILS approaches have procedure identifiers beginning with `I` (e.g. `I16`, `I34L`). LOC/LDA (`L...`) optional secondary set.

---

## 3. Deliverables

### 3.0 `tool/terrain.py` (refactor, small)
Extract `get_surrounding_elevation` and the km→deg helpers out of `filter_elev.py` / `inspect_airport.py` into one shared module; keep signatures identical. Add:

```python
def sample_line(lon1, lat1, lon2, lat2, dem, step_nm=0.25) -> list[tuple[float, float, float]]:
    """Return [(lon, lat, elev_ft), ...] sampled along a segment (linear-in-deg is fine at these distances)."""
```

### 3.1 `tool/cifp.py` (parser → in-memory + optional SQLite)

- **Two-pass design.**
  - *Pass 1 — fix coordinate index:* `dict[(ident, section, subsection)] -> (lat, lon, elev_ft|None)` from every coordinate-bearing record: `PA` (airport ref pt), `PC` (terminal waypoints), `PG` (runways: threshold lat/lon, threshold elev, TCH, glidepath angle), `PI` (localizer/glideslope: position, bearing, **GS angle**), `PN`/`DB` (NDB), `D` (VOR/DME/TACAN), `EA` (enroute waypoints).
  - *Pass 2 — procedures:* section `P`, subsection `F` (approach). Group into `Approach → Transition → [Leg]`. Skip continuation records on the first cut.
- **Data model** (dataclasses):
  - `Leg(seq, fix_ident, fix_section, fix_subsection, path_terminator, course_mag, alt_desc, alt1, alt2, speed_limit, is_faf, is_map, lat=None, lon=None)`
  - `Transition(ident, legs)` / `Approach(airport_icao, proc_ident, runway, transitions)` with `is_ils` (`proc_ident.startswith("I")`).
- **Resolve leg coordinates** via the Pass-1 index (leg references fix by ident + section + subsection). Heading-only legs (`FM`, `VA`, `CA`, `FA`, …) have no fix → lat/lon `None`.
- **Optional SQLite emit:** `cifp.py --sqlite out.db` → `approaches`, `legs`, `fixes`, `runways`, `localizers`. Makes terrain Level A a pure SQL join. Reference OSS parsers as sanity checks only: `rstory1/parseCifp`, `publiux/parseCifp`.

**Coordinate parsing** (ARINC 424 packed lat/lon — `N DDMMSSss`, `W DDDMMSSss`):

```python
def parse_lat(s):  # "N39051600"
    if not s or s[0] not in "NS": return None
    d = s[1:]
    val = int(d[0:2]) + int(d[2:4])/60 + (int(d[4:6]) + int(d[6:8])/100)/3600
    return -val if s[0] == "S" else val

def parse_lon(s):  # "W084514500"
    if not s or s[0] not in "EW": return None
    d = s[1:]
    val = int(d[0:3]) + int(d[3:5])/60 + (int(d[5:7]) + int(d[7:9])/100)/3600
    return -val if s[0] == "W" else val
```

### 3.2 `tool/approach_terrain.py` (terrain analysis + CLI)
- Load CIFP, filter to ILS. For each approach: find the **FAF** leg (waypoint-description flag) and **landing threshold** from the matching `PG` record (lat/lon, threshold elev, TCH, GS angle; default 3.0° only if missing). Build FAF→threshold segment, sample with `terrain.sample_line`.
- Glidepath alt at each sample: `gp_alt_ft(d_nm) = tch_ft + d_nm * 6076.12 * tan(radians(gs_angle))`.
- Cross-track buffer: `get_surrounding_elevation` at each sample (small radius ~1 km) to catch off-localizer ridges.
- **Score:** `min_clearance_ft = min(gp_alt_ft(d) - terrain_ft)`; also `max_terrain_ft`, `terrain_rise_ft = max_terrain - threshold_elev`. Flag `min_clearance_ft` below ~500 ft or large `terrain_rise_ft`.
- **CLI:** `--list` → `mountain_ils_approaches.csv`; `KAVL` → per-approach printout mirroring `inspect_airport.py` (+ Google Earth / FAA links).

### 3.3 CSV output
Match existing style. `mountain_ils_approaches.csv`; consider joining `mountain_airports.csv` to add a `field_is_mountain` boolean (Level A ∩ Level B comparison).

---

## 4. ARINC 424-18 record layout — HYPOTHESIS (verify in Step 0)

1-indexed, inclusive. **May be off by a column per subtype — confirm against the CIFP Readme and real records.**

**Approach procedure record (`P..F`):**

| Field | Cols |  | Field | Cols |
|---|---|---|---|---|
| Record type (S/T) | 1 | | Continuation record no | 39 |
| Section code (`P`) | 5 | | Waypoint description codes | 40–43 |
| Airport ICAO ident | 7–10 | | Path & termination | 48–49 |
| Subsection (`F`) | 13 | | Magnetic course | 71–74 |
| Procedure ident | 14–19 | | Altitude description | 83 |
| Route type | 20 | | Altitude 1 | 85–89 |
| Transition ident | 21–25 | | Altitude 2 | 90–94 |
| Sequence number | 27–29 | | Speed limit | 100–102 |
| Fix ident | 30–34 | | Fix section/subsection | ~37 / 38 (verify) |

Waypoint description semantics to confirm: FAF typically flagged `E`, MAP `M`, IAF `A`. **Verify — these drive the whole final-segment logic; don't guess.**

**Runway (`P..G`):** runway ident, landing threshold lat/lon, threshold elevation, TCH + indicator, glidepath angle, displaced threshold. **Localizer/glideslope (`P..I`):** ident, runway, frequency, bearing, localizer lat/lon, GS position, **GS angle**. **Waypoint (`P..C`) / navaid (`D`):** lat/lon (waypoints commonly ~cols 33–51). Pull all from the Readme.

---

## 5. Math / units cheatsheet

- 1 NM = 6076.12 ft = 1852 m.
- Glidepath height above threshold at `d` NM: `tch_ft + d * 6076.12 * tan(radians(gs_angle_deg))`.
- DEM meters → feet `* 3.28084`.
- km→deg: `lat_deg_per_km = 1/110.574`, `lon_deg_per_km = 1/(111.320*cos(radians(lat)))`.
- Distance: haversine preferred; planar acceptable at final-segment scale.

---

## 6. Golden airports & terrain-axis testing

**Golden Appalachian ILS (known mountainous):** `KAVL` (Asheville — primary golden test), `KTRI` (Tri-Cities), `KLWB` (Greenbrier), `KBKW` (Beckley), `KHTS` (Tri-State — already in README).

**Assertions:** (1) parsed FAF/threshold lat/lon for `KAVL` within ~0.01° of published values — wildly off (ocean, wrong hemisphere) means offsets are wrong, back to Step 0; (2) `is_ils` selects only `I...`, count at `KAVL` matches reality; (3) GS angle ≈ 3.0°, TCH plausible (~40–60 ft); (4) `min_clearance_ft` finite, no NaN in CSV.

Add `tool/tests/` (pytest): coordinate-parser unit tests (hand-computed) + one integration test over the real `FAACIFP18` for `KAVL`, gated on the file existing so CI without data still passes.

---

## 7. Gotchas

- **Continuation records:** skip (continuation field not `0`/blank); don't create phantom legs.
- **Heading legs have no fix** → lat/lon `None`; fine, final segment only needs FAF + `PG` threshold.
- **Multiple ILS per runway end** (`I16`, `I16Z`, CAT variants): key by full `proc_ident`.
- **Airport ident:** join CIFP 4-char ICAO to `world-airports.csv` `ident`; watch non-K US idents if scope widens.
- **Encoding:** read `FAACIFP18` as `latin-1`.
- **DEM coverage:** mosaic only covers the Appalachian AOI; filter to the region polygon (`is_in_appalachia`) before terrain sampling, or handle nodata explicitly.
- **Don't push to `main`.** Branch `feat/ils-analysis`, logical commits, open a PR. Keep the DEM path configurable (env var / CLI flag), default matching existing behavior.

---

## 8. Suggested commit sequence

1. `refactor: extract terrain sampling into tool/terrain.py` (no behavior change; update imports).
2. `feat: CIFP ARINC 424 parser (tool/cifp.py) + coordinate index` — with tests.
3. `feat: ILS approach terrain analysis (tool/approach_terrain.py) + CLI`.
4. `feat: procedural-complexity scoring (tool/complexity.py) + tests` (§9).
5. `docs: README section on ILS analysis + data-prep note for FAACIFP18`.

---

## 9. `tool/complexity.py` — procedural-intricacy scoring

Scope: **structural complexity only.** Computed from the `Approach → Transition → [Leg]` model. **No terrain, no DEM, no dTPP, no published minima.** Pure coded-path intricacy. Depends on `tool/cifp.py` producing correctly-resolved legs.

### 9.1 The crux: segment the procedure before scoring

Split each approach's legs into three segments — get this wrong and every feature is garbage:

- **Transitions** — feeder / IAF→IF paths, distinguished by transition ident (cols 21–25) + route type (col 20). Several per approach; "vectors to final" is nearly empty, full-procedure can be long/twisty.
- **Final** — IF/FAF through the MAP (flagged in waypoint description). Shared.
- **Missed approach** — every leg *after* the MAP. Shared.

Build `segment_legs(approach) -> {transitions, final, missed}` and validate on golden airports before trusting features (wrong FAF/MAP → meaningless `n_stepdowns` and missed features).

**Unit of analysis:** score each segment, then
`approach_score = w_t*max(transition_scores) + w_f*final_score + w_m*missed_score`. Keep `max` AND `mean` transition score in output.

### 9.2 Features (all structural)

Leg-type vocabulary (strongest signal — trivial ILS uses `{IF,TF,CF,DF}`):

| Feature | Definition |
|---|---|
| `n_course_reversals` | count of `PI`, `HF`, `HM` |
| `n_arcs` | count of `AF` (DME arc) + `RF` (radius-to-fix) |
| `n_heading_legs` | count of `VA VD VI VM VR CA CD CI CR FA FM` |
| `n_distinct_leg_types` | size of leg-type set (3–4 simple, 6+ complex) |

Lateral geometry: `total_turn_deg` (Σ |signed shortest Δcourse| between consecutive **fix-terminated** legs), `max_turn_deg`, `final_offset_deg` (|final course − runway bearing|; flags LDA/offset), `leg_count` + `transition_count` (size proxies, low weight).

Vertical: `n_stepdowns` (alt-constrained fixes strictly between FAF and MAP), `n_alt_constraints`, `n_speed_constraints`.

Missed approach: `map_leg_count`, `map_turn_deg`, `map_ends_in_hold` (final leg `HM`/`HF`).

### 9.3 Computation gotchas

- **Circular course deltas:** `d = ((c2 - c1 + 180) % 360) - 180`; sum absolute values.
- **Exclude arc/heading legs from `total_turn_deg`** — `AF`/`RF` store radius/center in the course fields, not a bearing; they're already counted in `n_arcs`/`n_course_reversals`. Feeding them in double-counts and corrupts the metric.
- **Runway bearing** from `PG`; fallback `runway_number*10`. Final course = last fix-terminated leg into MAP/threshold.
- **Missing FAF/MAP flags** → mark approach unscoreable and log; don't emit a wrong score. Count these — many means segmentation/offsets are wrong.

### 9.4 Scoring (transparent first)

1. Compute raw features across the **entire national CIFP** (normalization baseline = whole population, not just Appalachia).
2. **Robust-scale** each feature (median/IQR, clip, rescale to [0,1]) — distributions are heavily right-skewed; min-max lets one outlier flatten everything.
3. **Weighted sum** → 0–100 index. Starting weights: high = `n_course_reversals`, `n_arcs`, `final_offset_deg`; medium = `total_turn_deg`, `n_heading_legs`, `n_distinct_leg_types`, `n_stepdowns`, `map_turn_deg`, `map_leg_count`; low = `leg_count`, `transition_count`, `n_alt_constraints`, `n_speed_constraints`.
4. **Always emit the component breakdown** + raw feature vector, not just the scalar — a high score must be self-explaining.
5. Learn weights only if the transparent model demonstrably mis-ranks; you have free proxy labels (§9.5).

### 9.5 Validation & calibration

**Free proxy labels** (should land top quantiles): any approach with `RF` legs (RNP AR), `PI`/`HF`/`HM` (reversal), `final_offset_deg > ~5°` (LDA), or `AF` (DME arc).

**Golden hard set** (national — CIFP is the whole US): KASE (Aspen), KTEX (Telluride), KEGE (Eagle), KJAC (Jackson Hole). **Negative controls:** plain straight-in ILS at KMEM / KATL / KMCO. Assert: golden hard in top decile, controls in bottom half. Eyeball top/bottom 25 nationally and within Appalachia. Add a pytest asserting the golden/control ordering (gated on `FAACIFP18` existing).

### 9.6 CLI

- `uv run python tool/complexity.py --list` → `complex_approaches.csv` (all US ILS ranked), optional `--region appalachia`.
- `uv run python tool/complexity.py KAVL` → per-approach breakdown (index, three sub-scores, raw feature vector) in `inspect_airport.py` style.
