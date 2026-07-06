# CLAUDE.md — appalachian-air

Guidance for Claude Code working in this repo. Keep this file updated as conventions evolve.

## What this project does

Finds mountainous airports (and, going forward, mountainous / procedurally complex
instrument approaches) in the Appalachian region. Combines FAA/OurAirports tabular data with
a DEM (digital elevation model) mosaic to reason about terrain around airports and approaches.

## Environment & tooling

- **Python via `uv`.** Run everything as `uv run python tool/<script>.py`. Add dependencies
  with `uv add ...`, never bare `pip`.
- Development happens on **Windows** (desktop). Prefer cross-platform stdlib paths
  (`pathlib`, `os.path.expanduser`) over shell-isms.
- Tests use **pytest** under `tool/tests/`.

## Repo layout & conventions

- All runnable tools live in `tool/`. New analysis = a new `tool/*.py` with an `argparse` CLI
  that mirrors `tool/inspect_airport.py` (positional airport ident + `--radius` / `--step`
  style flags) and a `--list` mode that writes a CSV.
- Shared helpers (DEM sampling, km→deg, region test) belong in `tool/terrain.py` — import
  them, don't copy-paste. `get_surrounding_elevation(lon, lat, radius_km, step_km=1.0,
  dem=None) -> list[float]` returns **feet**.
- Human-readable CLI output uses the multi-line `Airport: ... / Latitude ... / Field
  elevation ...` block style already established in `inspect_airport.py`.

## Data sources & assets (not all committed)

- `world-airports.csv` — OurAirports schema (`ident`, `latitude_deg`, `longitude_deg`,
  `elevation_ft`, `type`, `local_code`, `name`). Join key is `ident` (ICAO-style).
- `app_service_area.kml` — Appalachian region polygon (geopandas, `.geometry.iloc[0]`).
- DEM mosaic at `~/Documents/mosaic/merged_dem.tif` (rasterio). **Elevations are meters** →
  convert to feet with `* 3.28084`. The mosaic only covers the Appalachian AOI; filter points
  to the region before sampling or handle nodata.
- `FAACIFP18` — FAA CIFP, ARINC 424-18, fixed-width (~132 chars), **read as `latin-1`**.
  Source: https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/ .
  Field layouts: the CIFP Readme
  (https://aeronav.faa.gov/Upload_313-d/cifp/CIFP%20Readme.pdf). Updated every 28 days.
  **Not committed** (gitignored). Locate it via `--cifp PATH`, the `APPYAIR_CIFP`
  env var, or `./FAACIFP18` / `./CIFP_260709/FAACIFP18`. The DEM path is likewise
  overridable via `APPYAIR_DEM`.
  - **`tool/arinc424_offsets.md` is the source of truth for column offsets** —
    verified against real KAVL records (final course 167°, threshold elev 2164 ft,
    3.00° glidepath, FAF/MAP in col 43). Trust it over any offset hypothesis, and
    update it if you re-verify against a new cycle. Key structural gotcha: airport
    (`P`) records put the subsection in col 13, but enroute (`E`) and navaid (`D`)
    records put it in col 6; airport-scoped idents (`RW17`, terminal waypoints) are
    **not** nationally unique, so the coordinate index is keyed by airport.

## ILS analysis modules

- `tool/cifp.py` — CIFP parser (Approach → Transition → Leg + coordinate index,
  optional SQLite emit). Everything below depends on it.
- `tool/approach_terrain.py` — terrain axis (FAF→threshold glidepath-corridor DEM
  clearance). `tool/complexity.py` — procedural axis (coded-path intricacy, 0-100,
  robust-scaled over the whole national CIFP). Keep the two axes separate.
- `is_ils` = `proc_ident.startswith("I")`. Glidepath angle comes from the MAP
  leg's vertical-angle field (col 103-106), default 3.0°.

## Working rules

- **Never trust ARINC 424 column offsets without verifying against real records** and the CIFP
  Readme first. Wrong offsets are the most common failure mode. Validate parses against golden
  Appalachian ILS airports (KAVL primary; also KTRI, KLWB, KBKW, KHTS).
- **Two analysis axes, kept separate:** terrain difficulty (DEM corridor) and procedural
  intricacy (coded path). Do not blend into a single index.
- ILS approaches have CIFP procedure idents starting with `I`.
- Elevations in feet, distances in NM for approach math (1 NM = 6076.12 ft), km for terrain
  sampling. Be explicit about units in variable names.
- **Branch, don't push to `main`.** Logical commits, open a PR for review.
- Keep hardcoded paths (e.g. the DEM) configurable via flag/env var, defaulting to the
  existing location for backwards compatibility.
- Every new scoring tool must emit the **component/feature breakdown** alongside any composite
  score — scores should be explainable, not opaque.
