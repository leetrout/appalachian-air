# Appalachain Mountain Airports

Find mountainous airports in Appalachia.

## Data Prep

### Airports

Get `world-airports.csv` from https://ourairports.com/data/

### Elevation

Get GeoTIF files from USGS or similar.

Use `prep_tifs.py` to create a mosaic.

## Filter list

```sh
uv run python tool/filter_elev.py
```

This will create 3 CSVs:

- `appalachia_airports.csv`
  - Airports located within the Appalachain region (`app_service_area.kml`)
- `mountain_airports.csv`
  - Airports where the delta between field elevation and highest terrain within 3km is greater than 800 feet
- `mountain_top_airports.csv`
  - Airports where the delta between field elevation and lowest terrain within 3km is greater than 600 feet

This will exclude many regional airport with schedule service such as KHTS and KCRW and include a large number
of private aiports with small turf fields.

## Inspect airport

Any airport in the service area can be inspected directly:

```sh
uv run python tool/inspect_airport.py KHTS
```

```text
Airport: KHTS - Tri-State Airport / Milton J. Ferguson Field
Latitude / Longitude : 38.366699, -82.557999
Field elevation      : 828.0 ft
Max elevation (3 km) : 849.7 ft
Min elevation (3 km) : 544.6 ft
Delta High (max - field)  : 21.7 ft
Delta Low (field - min)  : 283.4 ft
Google Earth link        : https://earth.google.com/web/@38.366699,-82.557999,1000a,3000d,0y,0h,0t,0r
FAA Airport Data         : https://adip.faa.gov/agis/public/#/airportData/HTS
```

## ILS approach analysis

Beyond mountainous *airports*, the repo scores mountainous / procedurally complex
**ILS approaches** along two deliberately separate axes (a terrain-hard approach
like the ones into Asheville is hard for different reasons than a spaghetti
RNP transition):

- **Terrain axis** (`tool/approach_terrain.py`) — reconstructs the FAF → landing
  threshold glidepath and samples the DEM along and beside that corridor, scoring
  terrain-to-glidepath clearance. Needs the DEM + `world-airports.csv`.
- **Procedural axis** (`tool/complexity.py`) — structural intricacy of the coded
  path itself (course reversals, DME arcs, heading legs, turns, step-downs,
  offsets, missed geometry). CIFP-only, no terrain.

Both are built on `tool/cifp.py`, a parser for the FAA CIFP (ARINC 424-18).

### Data prep — FAACIFP18

Download the current 28-day CIFP cycle (`FAACIFP18`, fixed-width ARINC 424-18)
from the FAA:
<https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/>.
Field layouts come from the [CIFP Readme](https://aeronav.faa.gov/Upload_313-d/cifp/CIFP%20Readme.pdf);
the offsets this repo actually relies on are verified against real records in
[`tool/arinc424_offsets.md`](tool/arinc424_offsets.md).

The file is **not committed**. Point the tools at it with `--cifp PATH`, the
`APPYAIR_CIFP` env var, or place it at `./FAACIFP18` or `./CIFP_260709/FAACIFP18`.
Read it as `latin-1`.

### Parse / inspect the CIFP

```sh
uv run python tool/cifp.py KAVL            # approaches, transitions, legs for an airport
uv run python tool/cifp.py --stats         # parse-wide counts
uv run python tool/cifp.py --sqlite cifp.db  # emit queryable SQLite tables
```

### Terrain axis — mountainous ILS corridors

```sh
uv run python tool/approach_terrain.py KAVL      # per-approach clearance printout
uv run python tool/approach_terrain.py --list    # -> mountain_ils_approaches.csv
```

Reports, per approach, the minimum glidepath clearance (beyond ~1 NM, so the
normal near-zero clearance of the flare zone doesn't mask intruding terrain),
the peak corridor terrain, and its rise above the threshold — plus a
`field_is_mountain` join against `mountain_airports.csv` (the cheap Level-A
signal) for comparison.

### Procedural axis — approach complexity

```sh
uv run python tool/complexity.py KAVL                 # per-approach breakdown
uv run python tool/complexity.py --list               # all US ILS, ranked, 0-100
uv run python tool/complexity.py --list --region appalachia
uv run python tool/complexity.py --list --all-types   # include LOC / RNAV / VOR
```

Features are robust-scaled over the **whole national CIFP** and combined into a
0-100 index that is always emitted **with** its component breakdown, so a high
score explains itself. Jackson Hole's hardest approach lands in the national top
~1%; plain straight-in ILS (KMEM/KATL/KMCO) sit in the bottom half. Note that
Aspen/Telluride score only mid-pack here — their difficulty is *terrain*, which
the DEM axis captures, not coded-path intricacy.

## Tests

```sh
uv run pytest
```

Unit tests always run; integration tests over the real `FAACIFP18` skip
automatically when the (uncommitted) data file is absent.
