"""
This script generates the data for testing the cloud model, it is not intended to be used for creating one.

It outputs output/cloud-tests/points.csv with the mean fraction of the sky covered by cloud (0 to 1) of each month at the
same points as the precipitation tests (so generate-precipitation-test-data.py must be run first). The reference is the
bilinear interpolation of the full precision MERRA-2 climate normals (generate-cloud-model.py creates them), which is how
the model is read, so the tests show the error added by shrinking the model.
"""

import csv
import os

import numpy as np
from scipy.ndimage import map_coordinates

from scripts import load_pixels
from scripts.files import monthly_files

# INPUT
start_year = 1991
end_year = 2020

######## Program, don't modify ########
output_directory = "output/cloud-tests"
os.makedirs(output_directory, exist_ok=True)

with open("output/precipitation-tests/points.csv") as f:
    points = [(float(row["latitude"]), float(row["longitude"])) for row in csv.DictReader(f)]

months = [load_pixels(path) for path in monthly_files(start_year, end_year, "CLDTOT")]
height, width = months[0].shape

# The grid has a row at each pole and wraps around
rows = [(90 - latitude) * (height - 1) / 180 for latitude, _ in points]
columns = [(longitude + 180) / 360 * width for _, longitude in points]


def sample(image):
    padded = np.concatenate([image, image[:, :1]], axis=1)
    return map_coordinates(padded, [rows, np.mod(columns, width)], order=1, mode="nearest")


with open(f"{output_directory}/points.csv", "w", newline="") as f:
    writer = csv.writer(f)
    names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    writer.writerow(["latitude", "longitude"] + names)
    cloud = np.array([sample(image) for image in months])
    for i, (latitude, longitude) in enumerate(points):
        writer.writerow([latitude, longitude] + [round(float(v), 3) for v in cloud[:, i]])
print(f"Points: {len(points)}")
