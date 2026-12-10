import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import geo_points
from scripts.geo_points import Field, GeoPointFormat


def test_round_trips_positions_and_values():
    rng = np.random.default_rng(1)
    latitudes = rng.uniform(-90, 90, 5000)
    longitudes = rng.uniform(-180, 180, 5000)
    values = rng.uniform(0, 1000, 5000)
    file_format = GeoPointFormat(
        steps_per_degree=10_000,
        fields=(Field("value", bytes=2, step=0.5, offset=-10),),
        block_points=256,
        properties={"a": 1},
    )

    metadata, read_latitudes, read_longitudes, read_values = geo_points.read(
        file_format.pack(latitudes, longitudes, {"value": values})
    )

    # Sorted by the stored position, since points can round to the same latitude
    order = np.lexsort((longitudes.round(4), latitudes.round(4)))
    read_order = np.lexsort((read_longitudes.round(4), read_latitudes.round(4)))
    assert metadata["count"] == 5000 and metadata["properties"] == {"a": 1}
    np.testing.assert_allclose(read_latitudes[read_order], latitudes[order], atol=0.5e-4 + 1e-9)
    np.testing.assert_allclose(read_longitudes[read_order], longitudes[order], atol=0.5e-4 + 1e-9)
    np.testing.assert_allclose(read_values["value"][read_order], values[order], atol=0.25 + 1e-9)


def test_keeps_exact_decimals_and_wraps_the_edges():
    file_format = GeoPointFormat(steps_per_degree=10_000_000)
    _, latitudes, longitudes, _ = geo_points.read(
        file_format.pack([44.2705803, -90, 90, 10], [-71.3033311, -180, 179.9999999, 180])
    )

    assert sorted(zip(latitudes.round(7), longitudes.round(7))) == [
        (-90.0, -180.0),
        (10.0, -180.0),
        (44.2705803, -71.3033311),
        (89.9999999, 179.9999999),
    ]


def test_round_trips_clustered_and_sparse_points():
    rng = np.random.default_rng(2)
    # Clustered points give small differences, and sparse points give large ones
    for spread in (0.001, 5):
        latitudes = 10 + rng.uniform(0, spread, 500)
        longitudes = 20 + rng.uniform(0, spread, 500)
        _, read_latitudes, read_longitudes, _ = geo_points.read(
            GeoPointFormat(steps_per_degree=10_000).pack(latitudes, longitudes)
        )
        assert sorted(zip(read_latitudes.round(4), read_longitudes.round(4))) == sorted(
            zip(latitudes.round(4), longitudes.round(4))
        )


def test_round_trips_delta_fields():
    rng = np.random.default_rng(3)
    latitudes, longitudes = rng.uniform(-60, 60, 3000), rng.uniform(-180, 180, 3000)
    small, large = rng.integers(0, 256, 3000), rng.integers(0, 65536, 3000)
    file_format = GeoPointFormat(
        fields=(Field("small", bytes=1, delta=True), Field("large", bytes=2, delta=True)), block_points=500
    )

    _, read_latitudes, read_longitudes, values = geo_points.read(
        file_format.pack(latitudes, longitudes, {"small": small, "large": large})
    )

    order = np.lexsort((longitudes.round(4), latitudes.round(4)))
    read_order = np.lexsort((read_longitudes.round(4), read_latitudes.round(4)))
    np.testing.assert_array_equal(values["small"][read_order], small[order])
    np.testing.assert_array_equal(values["large"][read_order], large[order])


def test_stores_pixel_centers_exactly():
    pixels = np.array([[0, 0], [359, 4319], [21_599, 43_199], [12_345, 6_789]])
    # The closest doubles to the centers, which are what the source's pixel math gives only up to rounding
    latitudes, longitudes = (pixels[:, 0] + 0.5 - 90 * 120) / 120, (pixels[:, 1] + 0.5 - 180 * 120) / 120

    _, read_latitudes, read_longitudes, _ = geo_points.read(
        GeoPointFormat(steps_per_degree=120, centered=True).pack(
            (pixels[:, 0] + 0.5) / 120 - 90, (pixels[:, 1] + 0.5) / 120 - 180
        )
    )

    assert sorted(zip(read_latitudes, read_longitudes)) == sorted(zip(latitudes, longitudes))


def test_zopfli_and_zlib_files_hold_the_same_points():
    rng = np.random.default_rng(4)
    latitudes, longitudes, values = rng.uniform(-60, 60, 3000), rng.uniform(-180, 180, 3000), rng.integers(0, 256, 3000)
    file_format = GeoPointFormat(fields=(Field("value", bytes=1, delta=True),), block_points=500)

    zopfli = file_format.pack(latitudes, longitudes, {"value": values})
    deflated = file_format.pack(latitudes, longitudes, {"value": values}, zopfli=False)

    _, zopfli_latitudes, zopfli_longitudes, zopfli_values = geo_points.read(zopfli)
    _, zlib_latitudes, zlib_longitudes, zlib_values = geo_points.read(deflated)
    assert len(zopfli) < len(deflated)
    np.testing.assert_array_equal(zopfli_latitudes, zlib_latitudes)
    np.testing.assert_array_equal(zopfli_longitudes, zlib_longitudes)
    np.testing.assert_array_equal(zopfli_values["value"], zlib_values["value"])


def test_limits_values_to_what_fits():
    file_format = GeoPointFormat(fields=(Field("value", bytes=1),))
    _, _, _, values = geo_points.read(file_format.pack([0, 1], [0, 1], {"value": [-5, 300]}))
    assert sorted(values["value"]) == [0, 255]


def test_fits_as_many_points_as_the_budget_allows():
    rng = np.random.default_rng(2)
    latitudes, longitudes = rng.uniform(-60, 60, 2000), rng.uniform(-180, 180, 2000)
    file_format = GeoPointFormat()

    data, count = file_format.fit(latitudes, longitudes, {}, 4000)

    # The budget is measured with zlib, and the file is written with Zopfli
    zlib_size = len(file_format.pack(latitudes[:count], longitudes[:count], zopfli=False))
    next_zlib_size = len(file_format.pack(latitudes[: count + 1], longitudes[: count + 1], zopfli=False))
    assert len(data) <= zlib_size <= 4000 < next_zlib_size
    assert geo_points.read(data)[0]["count"] == count


def test_an_empty_file_has_no_blocks():
    data = GeoPointFormat().pack([], [])
    assert geo_points.read(data)[1].size == 0
    metadata_length = struct.unpack_from("<I", data, 8)[0]
    assert len(data) == geo_points.HEADER_BYTES + metadata_length + geo_points.DIRECTORY_ENTRY_BYTES


def test_rejects_unsupported_shapes():
    for arguments in ({"cell_degrees": 7}, {"steps_per_degree": 10**8}, {"steps_per_degree": 0}, {"fields": (Field("value", bytes=5),)}):
        try:
            GeoPointFormat(**arguments)
        except ValueError:
            continue
        raise AssertionError(f"{arguments} was accepted")


if __name__ == "__main__":
    # Runs without pytest: python tests/test_geo_points.py
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"passed {name}")
