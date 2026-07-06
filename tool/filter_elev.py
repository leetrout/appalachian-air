import pandas as pd
import geopandas as gpd
from shapely.geometry import Point

from terrain import get_surrounding_elevation, open_dem

appalachia_polygon_lat_lon = [
    [35.2097, -80.7056],
    [34.6513, -85.3638],
    [38.9423, -85.9351],
    [42.9082, -80.9033],
    [45.3146, -74.3994],
    [49.5619, -66.1157],
    [47.8805, -60.6445],
    [45.2682, -57.8540],
    [36.4213, -76.0254],
]

# Example: Load airports CSV with lat, lon, elevation
airports = pd.read_csv("world-airports.csv")

print(f"Loaded {len(airports)} world airports")

# Create a polygon from the coordinates
appalachia_polygon = gpd.read_file('app_service_area.kml').geometry.iloc[0]

# Filter airports to only those within Appalachia polygon
airports['within_appalachia'] = airports.apply(
    lambda row: Point(row['longitude_deg'], row['latitude_deg']).within(appalachia_polygon),
    axis=1
)

airports = airports[airports['within_appalachia']]

# Filter out heliports and seaplane bases
airports = airports[~airports['type'].isin(['heliport', 'seaplane_base', 'closed'])]


print(f"Found {len(airports)} airports in Appalachia")

print(airports.head())

# Write filtered airports to CSV
airports.to_csv('appalachia_airports.csv', index=False)
print(f"Wrote {len(airports)} filtered airports to appalachia_airports.csv")

# Open DEM raster file once and reuse it for every sample (see tool/terrain.py).
dem = open_dem()

results = []
mountain_top_airports = []

for _, row in airports.iterrows():
    elevations = get_surrounding_elevation(row['longitude_deg'], row['latitude_deg'], radius_km=3, dem=dem)
    field_elev_ft = row['elevation_ft']
    height_delta = max(elevations) - field_elev_ft
    low_delta = field_elev_ft - min(elevations)
    if height_delta > 800:
        row['delta_high'] = height_delta
        results.append(row)
    if low_delta > 600:
        row['delta_low'] = low_delta
        mountain_top_airports.append(row)

# Output results
mountain_airports = pd.DataFrame(results)
print(f"Found {len(mountain_airports)} mountain airports")
mountain_airports.to_csv('mountain_airports.csv', index=False)

mountain_top_airports = pd.DataFrame(mountain_top_airports)
print(f"Found {len(mountain_top_airports)} mountain top airports")
mountain_top_airports.to_csv('mountain_top_airports.csv', index=False)
