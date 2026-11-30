from scripts.files import monthly_files
from scripts.grid import area_weights
from scripts.report import print_stretch
from scripts.operators import (
    process,
    ClimateHarmonics,
    RemoveLatitudeTrend,
    WebpQualityOptions,
    Stretch,
    FitToBudget,
    Save,
)


def save_harmonic_model(names, start_year, end_year, harmonics, trend_degree, size_budget_bytes, qualities, path):
    """
    Saves the annual cycle of the monthly climate normals of each quantity (in images/) as 8-bit lossy WEBPs: the mean
    with a polynomial of sin(latitude) removed, then the cosine and sine of each harmonic. The quality of each image is
    chosen to get the lowest area-weighted error within the size budget, which the quantities share.

    path: the output path of each image from the quantity name and image index, like "output/x/{name}-{index}.webp"
    """
    mean_index = ClimateHarmonics.MEAN_INDEX
    images_per_quantity = 1 + 2 * harmonics

    # The mean counts in every month, while each cosine and sine counts in half of them on average
    importance_per_quantity = [1 if i == mean_index else 0.5 for i in range(images_per_quantity)]

    harmonic_images = []
    trends = {}
    for name in names:
        images, results = process(
            monthly_files(start_year, end_year, name),
            ClimateHarmonics(harmonics, trend_degree),
            show_progress=True,
        )
        harmonic_images += images
        trends[name] = results.of(RemoveLatitudeTrend)["trends"][mean_index]

    rows, columns = harmonic_images[0].shape
    # Errors are weighted by the ground area of each pixel
    weights = area_weights(rows, columns)

    _, results = process(
        harmonic_images,
        FitToBudget(
            WebpQualityOptions(qualities, Stretch(calculate_per_image=True), weights=weights),
            size_budget_bytes,
            importance=importance_per_quantity * len(names),
        ),
        Save(lambda i: path.format(name=names[i // images_per_quantity], index=i % images_per_quantity)),
    )
    chosen = results.of(FitToBudget)["chosen"]

    total_size = sum(len(option["data"]) for option in chosen)
    print(f"Saved {total_size / 1000:.0f} KB of the {size_budget_bytes / 1000:.0f} KB budget")
    print("Qualities:", [option["quality"] for option in chosen])
    print()

    # Each image is value = pixel / a - b
    coefficients = results.of(FitToBudget)["coefficients"]
    for index, name in enumerate(names):
        name_coefficients = coefficients[index * images_per_quantity:(index + 1) * images_per_quantity]
        print_stretch(
            name,
            name_coefficients,
            f"images 0 to {images_per_quantity - 1}: the mean, then the cosine and sine of each harmonic. value = pixel / a - b",
        )
        print("    mean latitude trend (lowest power of sin(latitude) first):", trends[name])
