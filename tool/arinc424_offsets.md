# ARINC 424-18 field offsets — verified against real `FAACIFP18` records

Source volume used for verification: **CIFP 2607** (effective 09 JUL 2026).
All offsets are **1-indexed, inclusive**, matching the CIFP Readme's ARINC 424-18
convention. Every field below was confirmed by slicing real KAVL (Asheville) records
and cross-checking against independently-known values (final course 167°, threshold
elevation 2164 ft, 3.00° glidepath, published FAF geometry). **Do not change these
without re-verifying against real records** — wrong offsets are the top failure mode.

Records are fixed 132 chars (+ newline). Read the file as `latin-1`.

## Common leading fields (all `S`/`P` records)

| Field | Cols | Notes |
|---|---|---|
| Record type | 1 | `S` standard, `T` tailored |
| Customer / area | 2–4 | `USA` |
| Section code | 5 | `P` airport, `D` navaid, `E` enroute |
| Airport ICAO ident | 7–10 | e.g. `KAVL` |
| ICAO region code | 11–12 | e.g. `K7` |
| Subsection code | 13 | `A` apt ref, `C` term wpt, `F` approach, `G` runway, `I` loc/GS |

## Approach procedure leg (`P..F`)

| Field | Cols | Verified value (KAVL I17 FAF) |
|---|---|---|
| Procedure ident | 14–19 | `I17   ` |
| Route type | 20 | `I` (blank transition = final) |
| Transition ident | 21–25 | blank on final segment; `SOT`, `SUG`… on feeders |
| Sequence number | 27–29 | `020` |
| Fix ident | 30–34 | `KEANS` |
| Fix ICAO region | 35–36 | `K7` |
| Fix section code | 37 | `P` |
| Fix subsection code | 38 | `C` (terminal waypoint) |
| Continuation record no | 39 | `0`/`1` = primary; `2`+ = continuation (skip) |
| Waypoint description | 40–43 | `E  F` — **col 43 is the fix role** |
| Path & termination | 48–49 | `CF` |
| Recommended navaid | 51–54 | `IIMO` |
| Rec navaid region | 55–56 | `K7` |
| Theta (bearing) | 63–66 | `3468` = 346.8° |
| Rho (distance) | 67–70 | `0071` = 7.1 NM |
| Magnetic course | 71–74 | `1670` = 167.0° ✓ (RWY 17 final) |
| Route/holding distance | 75–78 | `0030` = 3.0 NM |
| Altitude description | 83 | `+` at-or-above, `-` at-or-below, `H`/`J`/`V` glidepath-anchored |
| Altitude 1 | 85–89 | `04100` ft |
| Altitude 2 | 90–94 | `04012` ft |
| Speed limit | 100–102 | blank or e.g. `210` |
| Vertical (glidepath) angle | 103–106 | `-300` = 3.00° descent — **reliably present on the MAP leg** |

### Waypoint description code — col 43 (fix role)

Confirmed values in KAVL final segments:

| col 43 | Meaning |
|---|---|
| `A` | Initial approach fix (IAF) |
| `B` | IAF / intermediate with holding |
| `I` | Intermediate fix (IF) |
| `F` | **Final approach fix (FAF)** |
| `S` | Step-down fix |
| `M` | **Missed approach point (MAP)** |
| blank | ordinary leg |

The plan's hypothesis that FAF is flagged `E` was **wrong**; `E` sits in col 40
(essential waypoint) and appears on nearly every leg. FAF/MAP live in **col 43**.

## Runway record (`P..G`) — KAVL RW17

| Field | Cols | Value |
|---|---|---|
| Runway ident | 14–18 | `RW17 ` |
| Continuation no | 22 | `0` |
| Runway length (ft) | 23–27 | `08002` |
| Runway magnetic bearing | 28–31 | `1670` = 167.0° |
| Threshold latitude | 33–41 | `N35264714` |
| Threshold longitude | 42–51 | `W082324805` |
| Landing threshold elevation (ft) | 67–71 | `02164` |
| Displaced threshold dist | 72–75 | `0000` |
| Threshold crossing height (TCH, ft) | 76–77 | `55` |
| Runway width (ft) | 78–80 | `150` |

## Localizer / glide-slope record (`P..I`) — KAVL IIMO (RW17)

| Field | Cols | Value |
|---|---|---|
| Localizer ident | 14–17 | `IIMO` |
| Frequency (×100 kHz) | 23–27 | `11090` = 110.90 MHz |
| Runway ident | 28–32 | `RW17 ` |
| Localizer latitude | 33–41 | `N35252301` |
| Localizer longitude | 42–51 | `W082321027` |
| Localizer bearing | 52–55 | `1668` = 166.8° |
| GS latitude | 56–64 | `N35263616` |
| GS longitude | 65–74 | `W082324646` |

The GS-angle sub-field in the `PI` tail is ambiguous/packed; prefer the **vertical
angle on the MAP leg** (cols 103–106) as the glidepath source, defaulting to 3.00°.

## Packed coordinate format

`N DDMMSSss` / `W DDDMMSSss` where `ss` = hundredths of a second.
`parse_lat("N35320260")` → 35 + 32/60 + (02 + 60/100)/3600 = **35.5340°**.
