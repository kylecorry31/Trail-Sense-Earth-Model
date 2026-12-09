"""Geometry helpers for the tide model points."""
import numpy as np
from scipy.spatial import cKDTree

EARTH_RADIUS_KM = 6371.0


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
