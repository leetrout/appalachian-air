import argparse
import pandas as pd

from terrain import get_surrounding_elevation, is_in_appalachia, open_dem


def inspect_airport(airport_id: str, radius_km: float, step_km: float):
    """Inspect a single airport by *ident* and print elevation statistics."""

    airports = pd.read_csv("world-airports.csv")

    if airport_id not in airports["ident"].values:
        raise SystemExit(f"Airport ident '{airport_id}' not found in world-airports.csv")

    row = airports.loc[airports["ident"] == airport_id].iloc[0]

    lon = row["longitude_deg"]
    lat = row["latitude_deg"]
    field_elev_ft = row["elevation_ft"]

    if not is_in_appalachia(lon, lat):
        raise SystemExit(f"Airport {airport_id} is not in Appalachia")

    # Open DEM once and reuse for sampling
    with open_dem() as dem:
        surrounding_elevs = get_surrounding_elevation(lon, lat, radius_km=radius_km, step_km=step_km, dem=dem)

    max_elev = max(surrounding_elevs)
    min_elev = min(surrounding_elevs)

    def build_google_earth_url(lat: float, lon: float, altitude_m: int = 1000, distance_m: int = 5000):
        """Return a Google Earth web link centered at the given lat/lon.

        The URL schema follows the pattern observed when sharing a location
        from Google Earth Web: ::

            https://earth.google.com/web/@lat,lon,<altitude>a,<distance>d,0y,0h,0t,0r

        ``altitude_m`` and ``distance_m`` are kept modest so that the user gets
        a useful zoom level. They can be tweaked as desired.
        """

        return (
            f"https://earth.google.com/web/"
            f"@{lat},{lon},{altitude_m}a,{distance_m}d,0y,0h,0t,0r"
        )

    earth_url = build_google_earth_url(lat, lon, altitude_m=1000, distance_m=int(radius_km * 1000))
    faa_url = f"https://adip.faa.gov/agis/public/#/airportData/{row['local_code']}"

    print(
        f"Airport: {row['ident']} - {row['name']}\n"
        f"Latitude / Longitude : {lat:.6f}, {lon:.6f}\n"
        f"Field elevation      : {field_elev_ft:.1f} ft\n"
        f"Max elevation (3 km) : {max_elev:.1f} ft\n"
        f"Min elevation (3 km) : {min_elev:.1f} ft\n"
        f"Delta High (max - field)  : {max_elev - field_elev_ft:.1f} ft\n"
        f"Delta Low (field - min)  : {field_elev_ft - min_elev:.1f} ft\n"
        f"Google Earth link        : {earth_url}\n"
        f"FAA Airport Data         : {faa_url}"
    )


def parse_args():
    parser = argparse.ArgumentParser(description="Inspect surrounding terrain elevation of an airport.")
    parser.add_argument("airport_id", help="Airport ident to inspect (e.g. KATL)")
    parser.add_argument("--radius", type=float, default=3, help="Radius in km to sample elevation")
    parser.add_argument("--step", type=float, default=1.0, help="Step size in km to sample elevation")
    return parser.parse_args()


def main():
    args = parse_args()
    inspect_airport(args.airport_id, args.radius, args.step)

if __name__ == "__main__":
    main()
