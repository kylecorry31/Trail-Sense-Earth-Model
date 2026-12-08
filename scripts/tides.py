"""Helpers for the tide model that mirror how the app reads it (TideModel.kt)."""
import math
import numpy as np
from scipy.spatial import cKDTree

EARTH_RADIUS_KM = 6371.0


def nearest_label(labels, latitude, longitude, search_size=8):
    """
    The label the app uses for a location: the label of its pixel, or else of the closest labeled pixel in the square
    rings around it (GeographicImageUtils.getNearestPixelOfAsset). None if there is none within the search size.
    """
    height, width = labels.shape
    resolution = 360 / width
    offset = 0.25
    x = math.floor((longitude - (-180 + resolution * offset)) / resolution + 0.5)
    y = math.floor(((90 - resolution * offset) - latitude) / resolution + 0.5)
    x = int(min(max(x, 0), width - 1))
    y = int(min(max(y, 0), height - 1))

    def label(px, py):
        if py < 0 or py >= height:
            return 0
        return labels[py, px % width]

    if label(x, y) > 0:
        return int(label(x, y))
    for i in range(1, search_size):
        hits = []
        for j in range(-i, i + 1):
            hits += [(x + j, y - i), (x + j, y + i)]
        for j in range(-i, i + 1):
            hits += [(x - i, y + j), (x + i, y + j)]
        hits = [h for h in hits if label(*h) > 0]
        if hits:
            best = min(hits, key=lambda h: math.hypot(h[0] - x, h[1] - y))
            return int(label(*best))
    return None


def decode_cells(amplitude_pixels, phase_pixels, maximums, levels, references):
    """
    The complex phasor (cm) of each constituent of each cell, as the app decodes the images.

    amplitude_pixels, phase_pixels: per constituent, the stored values of every cell (in label order)
    maximums: per constituent, the amplitude (or ratio) that the top level is
    levels: per constituent, the top level
    references: the index of each relative constituent to the index of its reference
    """
    count = len(amplitude_pixels)
    cells = [None] * count
    for i in range(count):
        amplitude = (np.asarray(amplitude_pixels[i], np.float64) / levels[i]) ** 2 * maximums[i]
        phase = np.asarray(phase_pixels[i], np.float64) / levels[i] * 360 - 180
        cells[i] = (amplitude, phase)
    phasors = [None] * count
    for i in range(count):
        if i not in references:
            phasors[i] = cells[i][0] * np.exp(1j * np.radians(cells[i][1]))
    for i, reference in references.items():
        ratio, difference = cells[i]
        phasors[i] = ratio * phasors[reference] * np.exp(1j * np.radians(difference))
    return np.stack(phasors, 1)


def to_unit_vectors(latitudes, longitudes):
    latitudes, longitudes = np.radians(latitudes), np.radians(longitudes)
    return np.stack(
        [np.cos(latitudes) * np.cos(longitudes), np.cos(latitudes) * np.sin(longitudes), np.sin(latitudes)], -1
    )


def without_nearby(latitudes, longitudes, distance_km):
    """The indices of the points to keep so none are within distance_km of each other, preferring the first ones."""
    vectors = to_unit_vectors(latitudes, longitudes)
    tree = cKDTree(vectors)
    chord = 2 * np.sin(distance_km / 2 / EARTH_RADIUS_KM)
    taken = np.zeros(len(vectors), bool)
    kept = []
    for i in range(len(vectors)):
        if not taken[i]:
            taken[tree.query_ball_point(vectors[i], chord)] = True
            kept.append(i)
    return np.array(kept)
