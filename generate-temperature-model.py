from scripts import etopo, merra2
from scripts.harmonic_model import save_harmonic_model
from scripts.operators import (
    process,
    Replace,
    GridCellMean,
    AdjustForElevation,
    ClimateNormal,
    Save,
)

# INPUT
start_year = 1991
end_year = 2020
# Set to False to reuse the climate normals saved by a previous run
recalculate_normals = True
# The number of annual cycles (harmonics) kept for each month's temperatures, more are more accurate and larger
harmonics = 4
# The degree of the polynomial of the sine of the latitude that is removed from each mean (it narrows the range)
trend_degree = 4
# The size of the model, in bytes. The quality of each image is chosen to get the lowest error within it.
size_budget_bytes = 150_000
qualities = [20, 30, 40, 50, 60, 70, 80, 85, 90, 93, 96, 99]

######## Program, don't modify ########
merra2.download(start_year, end_year)
etopo.download()

rows, columns = 361, 576
elevation_invalid_value = -99999
# The temperature drops 6.5 degrees per km of elevation
lapse_rate = 0.0065

names = ["T2MMAX", "T2MMIN"]


def calculate_climate_normals():
    """Saves the climate normals at sea level at full precision (they are also the reference for the test data)."""
    etopo.process_dem()

    # Each MERRA-2 temperature is the mean of its whole cell, so it is brought to sea level with the mean elevation of
    # the cell
    elevations, _ = process(
        [etopo.dem_land_path],
        Replace(elevation_invalid_value),
        GridCellMean((rows, columns)),
        show_progress=True,
    )
    for name in names:
        process(
            [
                f"source/merra2/{year}-{month}-{name}.tif"
                for year in range(start_year, end_year + 1)
                for month in range(1, 13)
            ],
            AdjustForElevation(elevations[0], lapse_rate),
            ClimateNormal(),
            Save(f"images/{start_year}-{end_year}-{{i}}-{name}.tif"),
            show_progress=True,
        )


if recalculate_normals:
    calculate_climate_normals()

save_harmonic_model(
    names, start_year, end_year, harmonics, trend_degree, size_budget_bytes, qualities,
    "output/temperatures/{name}-{index}.webp",
)
