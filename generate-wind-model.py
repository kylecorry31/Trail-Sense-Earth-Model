from scripts import merra2
from scripts.harmonic_model import save_harmonic_model
from scripts.operators import process, ClimateNormal, Save

# INPUT
start_year = 1991
end_year = 2020
# The number of annual cycles (harmonics) kept for each month's wind, more are more accurate and larger
harmonics = 2
# The degree of the polynomial of the sine of the latitude that is removed from each mean (it narrows the range)
trend_degree = 4
# The size of the model, in bytes. The quality of each image is chosen to get the lowest error within it.
size_budget_bytes = 50_000
qualities = [10, 15, 20, 30, 40, 50, 60, 70, 80, 85, 90, 93, 96, 99]

######## Program, don't modify ########
merra2.download_wind(start_year, end_year)

for name in merra2.WIND_NAMES:
    process(
        [
            f"source/merra2/{year}-{month}-{name}.tif"
            for year in range(start_year, end_year + 1)
            for month in range(1, 13)
        ],
        ClimateNormal(),
        Save(f"images/{start_year}-{end_year}-{{i}}-{name}.tif"),
        show_progress=True,
    )

save_harmonic_model(
    merra2.WIND_NAMES, start_year, end_year, harmonics, trend_degree, size_budget_bytes, qualities,
    "output/wind/{name}-{index}.webp",
)
