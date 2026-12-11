import heapq
import os
import subprocess

import geopandas as gpd
import numpy as np
import rasterio.transform
import shapely
from rasterio.features import shapes

LAND_FILES = ["ne_10m_land", "ne_10m_minor_islands"]
LAKE_FILES = ["ne_10m_lakes"]

STEPS_PER_DEGREE = 100
# Rings with less area than this (square degrees on the ground, times the polar weight) are dropped, about 15 km²
MIN_RING_AREA = 1.25e-3
# Points with a Visvalingam-Whyatt effective area below this (times the polar weight) are never kept, and each kept
# point is chosen from the next this many candidates, to keep the point choice fast
CANDIDATE_AREA = 1e-5
CANDIDATE_WINDOW = 96
# The kept points are moved by these grid steps when optimizing their positions
OPTIMIZER_STEPS = (4, 2, 1)


def __polygons(names):
    polygons = []
    for name in names:
        for geometry in gpd.read_file(f"source/natural-earth/{name}.shp").geometry:
            polygons.extend(getattr(geometry, "geoms", [geometry]))
    return polygons


def __ring_points(ring):
    points = np.round(np.array(ring.coords)[:-1] * STEPS_PER_DEGREE).astype(np.int64)
    keep = np.any(points != np.roll(points, 1, axis=0), axis=1)
    return points[keep]


def __simplify(polygons, tolerance):
    min_area = (tolerance * 2) ** 2
    output = []
    for polygon in polygons:
        simplified = polygon.simplify(tolerance, preserve_topology=True)
        for part in getattr(simplified, "geoms", [simplified]):
            if part.is_empty or part.area < min_area:
                continue
            holes = [hole for hole in part.interiors if shapely.Polygon(hole).area >= min_area]
            rings = [__ring_points(ring) for ring in [part.exterior, *holes]]
            rings = [ring for ring in rings if len(ring) >= 3]
            if rings:
                output.append(rings)
    return output


def __triangle_area(a, b, c):
    # The area on the ground, so longitude is scaled by the cosine of latitude
    scale = np.cos(np.radians(b[1]))
    return abs((b[0] - a[0]) * scale * (c[1] - a[1]) - (c[0] - a[0]) * scale * (b[1] - a[1])) / 2


def __effective_areas(points):
    """
    The Visvalingam-Whyatt effective area of each point of a ring: the area at which it is removed when the point
    with the smallest triangle is removed repeatedly. Keeping the points above an area simplifies the ring.
    """
    count = len(points)
    effective = np.full(count, np.inf)
    if count <= 3:
        return effective
    previous = [(i - 1) % count for i in range(count)]
    following = [(i + 1) % count for i in range(count)]
    areas = [__triangle_area(points[previous[i]], points[i], points[following[i]]) for i in range(count)]
    heap = [(area, i) for i, area in enumerate(areas)]
    heapq.heapify(heap)
    removed = [False] * count
    remaining = count
    largest = 0.0
    while heap and remaining > 3:
        area, i = heapq.heappop(heap)
        if removed[i] or area != areas[i]:
            continue
        largest = max(largest, area)
        effective[i] = largest
        removed[i] = True
        remaining -= 1
        before, after = previous[i], following[i]
        following[before], previous[after] = after, before
        for j in (before, after):
            areas[j] = __triangle_area(points[previous[j]], points[j], points[following[j]])
            heapq.heappush(heap, (areas[j], j))
    return effective


class __PreparedRing:
    """
    A ring ready for choosing its points: the points start at the most important one and end with it repeated, and
    longitude is scaled by the cosine of latitude. The moments are cumulative sums of each point's spacing times
    1, x, y, x², y² and xy, which give the line fit error of any run of points in constant time.
    """

    def __init__(self, points, weights, effective_areas):
        start = int(np.argmax(effective_areas))
        order = np.r_[start:len(points), 0:start]
        self.points = points[order]
        self.scale = np.cos(np.radians(points[:, 1].mean()))
        looped = np.vstack([self.points, self.points[:1]]) * [self.scale, 1]
        self.weights = np.append(weights[order], weights[order][0])
        edges = np.hypot(*np.diff(looped, axis=0).T)
        spacing = (np.append(0, edges) + np.append(edges, 0)) / 2
        x, y = looped[:, 0], looped[:, 1]
        moments = np.stack([spacing, spacing * x, spacing * y, spacing * x * x, spacing * y * y, spacing * x * y])
        self.moments = np.concatenate([np.zeros((6, 1)), np.cumsum(moments, axis=1)], axis=1)
        importance = np.append(effective_areas[order] * weights[order], np.inf)
        self.candidates = np.nonzero(importance >= CANDIDATE_AREA)[0]


def __prepared_polygons(names, polar_weight, polar_latitudes):
    south, north = polar_latitudes
    output = []
    for polygon in __polygons(names):
        rings = []
        for ring in [polygon.exterior, *polygon.interiors]:
            points = np.array(ring.coords)[:-1]
            latitudes = points[:, 1]
            weights = np.where((latitudes < south) | (latitudes > north), polar_weight, 1.0)
            area = shapely.Polygon(points).area * np.cos(np.radians(latitudes.mean())) * weights.mean()
            if area >= MIN_RING_AREA:
                rings.append(__PreparedRing(points, weights, __effective_areas(points)))
            elif not rings:
                break
        if rings:
            output.append(rings)
    return output


def __line_fit_error(ring, starts, end):
    """
    For each start, the spacing weighted sum of the squared distances of the points from the start to the end from
    their best fit line.
    """
    total, x, y, xx, yy, xy = ring.moments[:, end + 1][:, None] - ring.moments[:, starts]
    mean_x, mean_y = x / total, y / total
    var_x, var_y, cov = xx / total - mean_x**2, yy / total - mean_y**2, xy / total - mean_x * mean_y
    half_trace = (var_x + var_y) / 2
    smallest_variance = half_trace - np.sqrt(np.maximum(half_trace**2 - (var_x * var_y - cov**2), 0))
    return np.maximum(smallest_variance, 0) * total


def __choose_points(ring, cost_per_point):
    """
    The indices of the points that minimize the line fit error of the runs between them (weighted by the point
    weights) plus the cost per point, by dynamic programming over the candidate points.
    """
    candidates = ring.candidates
    cost = np.full(len(candidates), np.inf)
    cost[0] = 0
    previous = np.zeros(len(candidates), np.int64)
    for i in range(1, len(candidates)):
        first = max(0, i - CANDIDATE_WINDOW)
        end = candidates[i]
        totals = cost[first:i] + __line_fit_error(ring, candidates[first:i], end) * ring.weights[end]
        best = int(np.argmin(totals))
        cost[i] = totals[best] + cost_per_point
        previous[i] = first + best
    chosen = []
    i = len(candidates) - 1
    while i > 0:
        i = previous[i]
        chosen.append(candidates[i])
    return np.array(chosen[::-1])


def __refit(points, kept):
    """
    The kept points of a ring, moved so each simplified edge has as much of the original coast on one side as on the
    other. Edges between original points cut across headlands and shrink the land; moved edges follow the coast more
    closely for the same number of points. A point stays where it was when its edges are nearly parallel or it would
    move over half an edge.
    """
    if len(kept) < 3:
        return points[kept]
    count = len(points)
    scale = [np.cos(np.radians(points[:, 1].mean())), 1]
    looped = np.vstack([points, points]) * scale
    x, y = looped[:, 0], looped[:, 1]
    starts, ends = kept, np.append(kept[1:], kept[0] + count)
    start, end = looped[starts], looped[ends]

    cross = np.concatenate([[0], np.cumsum(x[:-1] * y[1:] - x[1:] * y[:-1])])
    double_area = cross[ends] - cross[starts] + end[:, 0] * start[:, 1] - start[:, 0] * end[:, 1]
    length = np.hypot(*(end - start).T)
    length[length == 0] = 1
    direction = (end - start) / length[:, None]
    normal = np.stack([direction[:, 1], -direction[:, 0]], axis=1)
    origin = start + normal * (double_area / 2 / length)[:, None]

    previous_direction, previous_origin = np.roll(direction, 1, axis=0), np.roll(origin, 1, axis=0)
    sine = previous_direction[:, 0] * direction[:, 1] - previous_direction[:, 1] * direction[:, 0]
    offset = origin - previous_origin
    along = (offset[:, 0] * direction[:, 1] - offset[:, 1] * direction[:, 0]) / np.where(sine == 0, 1, sine)
    moved = previous_origin + previous_direction * along[:, None]

    original = looped[kept]
    max_move = 0.5 * np.minimum(length, np.roll(length, 1))
    unstable = (np.abs(sine) < np.sin(np.radians(15))) | (np.hypot(*(moved - original).T) > max_move)
    moved[unstable] = original[unstable]
    return moved / scale


def __optimize(rings, positions):
    """
    Moves the points of the simplified rings by whole grid steps while that lowers the area between the simplified
    edges and the original rings: the sum over the original points of their spacing times their distance from the
    edge that replaced them. Alternate points move together so neighbors never move at once.
    rings: the original points and kept indices of each ring; positions: the kept points in hundredths of a degree
    """
    originals, original_edges, spacings, starts, ends, groups, scales = [], [], [], [], [], [], []
    offset = 0
    for (points, kept), position in zip(rings, positions):
        count, kept_count = len(points), len(kept)
        scale = np.cos(np.radians(points[:, 1].mean()))
        scaled = points * [scale, 1] * STEPS_PER_DEGREE
        edges = np.hypot(*(np.roll(scaled, -1, axis=0) - scaled).T)
        spacing = (edges + np.roll(edges, 1)) / 2
        for i in range(kept_count):
            start, end = kept[i], kept[(i + 1) % kept_count]
            run = np.arange(start, end + 1) if end > start else np.r_[start:count, 0 : end + 1]
            originals.append(scaled[run])
            spacings.append(spacing[run])
            original_edges.append(np.full(len(run), offset + i))
        starts.append(offset + np.arange(kept_count))
        ends.append(offset + (np.arange(kept_count) + 1) % kept_count)
        group = np.arange(kept_count) % 2
        if kept_count % 2:
            group[-1] = 2
        groups.append(group)
        scales.append(np.full(kept_count, scale))
        offset += kept_count
    original, edge, spacing = np.concatenate(originals), np.concatenate(original_edges), np.concatenate(spacings)
    start, end, group = np.concatenate(starts), np.concatenate(ends), np.concatenate(groups)
    scale = np.stack([np.concatenate(scales), np.ones(offset)], axis=1)
    incoming = np.empty(offset, np.int64)
    incoming[end] = np.arange(offset)

    def point_errors(position):
        """The error of the edges into and out of each point."""
        a, b = position[start] * scale, position[end] * scale
        direction = b - a
        length_squared = np.maximum((direction**2).sum(axis=1), 1e-12)
        a, direction = a[edge], direction[edge]
        t = np.clip(((original - a) * direction).sum(axis=1) / length_squared[edge], 0, 1)
        distance = np.hypot(*(original - a - t[:, None] * direction).T)
        edge_errors = np.bincount(edge, weights=distance * spacing, minlength=offset)
        return edge_errors + edge_errors[incoming]

    position = np.concatenate(positions).astype(np.float64)
    # Points on the antimeridian or the south pole stay there so the polygons split by them still meet
    on_edge = (np.abs(position[:, 0]) >= 180 * STEPS_PER_DEGREE) | (position[:, 1] <= -90 * STEPS_PER_DEGREE)
    moves = [(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]
    for step in OPTIMIZER_STEPS:
        for _ in range(2):
            for moving_group in range(3):
                moving = (group == moving_group) & ~on_edge
                for x, y in moves:
                    trial = position.copy()
                    trial[moving] += [x * step, y * step]
                    better = moving & (point_errors(trial) < point_errors(position))
                    position[better] = trial[better]
    return np.split(np.round(position).astype(np.int64), np.cumsum([len(p) for p in positions])[:-1])


def __simplify_ranked(prepared, cost_per_point):
    chosen = [[(ring, __choose_points(ring, cost_per_point)) for ring in rings] for rings in prepared]
    rings = [(ring.points, kept) for polygon in chosen for ring, kept in polygon if len(kept) >= 3]
    positions = [np.round(__refit(points, kept) * STEPS_PER_DEGREE).astype(np.int64) for points, kept in rings]
    optimized = iter(__optimize(rings, positions))
    output = []
    for polygon in chosen:
        selected = []
        for i, (_, kept) in enumerate(polygon):
            ring = next(optimized) if len(kept) >= 3 else np.empty((0, 2), np.int64)
            ring = ring[np.any(ring != np.roll(ring, 1, axis=0), axis=1)]
            if len(ring) >= 3:
                selected.append(ring)
            elif i == 0:
                for _, other in polygon[1:]:
                    if len(other) >= 3:
                        next(optimized)
                break
        if selected:
            output.append(selected)
    return output


def __chaikin(ring, iterations):
    points = np.array(ring.coords)[:-1]
    for _ in range(iterations):
        following = np.roll(points, -1, axis=0)
        points = np.stack([0.75 * points + 0.25 * following, 0.25 * points + 0.75 * following], axis=1).reshape(-1, 2)
    return points


def __smooth(polygon, iterations=3):
    """Rounds the pixel steps of a traced polygon."""
    return shapely.Polygon(
        __chaikin(polygon.exterior, iterations), [__chaikin(hole, iterations) for hole in polygon.interiors]
    ).buffer(0)


def __biome_polygons(image, tolerance):
    image = np.asarray(image)[..., :3].astype(np.int64)
    colors = (image[..., 0] << 16) | (image[..., 1] << 8) | image[..., 2]
    unique, classes = np.unique(colors, return_inverse=True)
    classes = classes.reshape(colors.shape).astype(np.uint8)
    background = int(np.argmax(np.bincount(classes.ravel())))
    height, width = classes.shape
    transform = rasterio.transform.from_origin(-180, 90, 360 / width, 180 / height)
    groups = []
    for index, color in enumerate(unique):
        if index == background:
            continue
        mask = classes == index
        polygons = [
            __smooth(shapely.geometry.shape(geometry))
            for geometry, _ in shapes(classes, mask=mask, transform=transform)
        ]
        polygons = [part for polygon in polygons for part in getattr(polygon, "geoms", [polygon])]
        groups.append((int(color), __simplify(polygons, tolerance)))
    return int(unique[background]), groups


def __varints(values):
    output = bytearray()
    for value in values:
        value = int(value)
        while value >= 0x80:
            output.append((value & 0x7F) | 0x80)
            value >>= 7
        output.append(value)
    return output


def __zigzag(values):
    return (values << 1) ^ (values >> 63)


def __encode_counts(polygons):
    output = bytearray(__varints([len(polygons)]))
    for rings in polygons:
        output += __varints([len(rings)])
        for ring in rings:
            output += __varints([len(ring)])
    return output


def __encode_coordinates(sections, axis):
    values = np.concatenate([ring[:, axis] for polygons in sections for rings in polygons for ring in rings])
    return __varints(__zigzag(np.diff(values, prepend=0)))


def __z_order(point):
    """The position of a point (hundredths of a degree) along a Z-order curve over half degree cells."""
    x, y = (int(point[0]) + 18000) // 50, (int(point[1]) + 9000) // 50
    order = 0
    for bit in range(10):
        order |= ((x >> bit) & 1) << (2 * bit) | ((y >> bit) & 1) << (2 * bit + 1)
    return order


def __map_order(polygons):
    return sorted(polygons, key=lambda rings: __z_order(rings[0][0]))


def __compress(data):
    # Zopfli (pigz -11) makes a smaller zlib stream than zlib, which any inflater reads
    return subprocess.run(["pigz", "-11", "-z", "-c"], input=data, capture_output=True, check=True).stdout


def encode(land, lakes, background, colored_areas):
    """
    The file contents. The file is a zlib stream of unsigned LEB128 varints: the counts of the land polygons, the counts
    of the lake polygons, the most common land color, the number of other land colors, and for each of those its color
    (0xRRGGBB) and the counts of its polygons; then the longitudes of every ring in that order, then the latitudes.

    The counts of a list of polygons are: the polygon count, then for each polygon its ring count (the first ring is the
    exterior, the rest are holes) and the point count of each ring. The longitudes (or latitudes) of a ring are the
    zigzag encoded changes in hundredths of a degree from the previous value in the stream (the first from 0), so the
    first point of a ring is a change from the last point of the ring before it. Polygons are in Z-order of their
    first point, which keeps those changes small.

    The colored polygons extend past the coast, so they are only drawn over land.
    """
    land, lakes = __map_order(land), __map_order(lakes)
    colored_areas = [(color, __map_order(polygons)) for color, polygons in colored_areas]
    sections = [land, lakes, *[polygons for _, polygons in colored_areas]]
    data = __encode_counts(land) + __encode_counts(lakes) + __varints([background, len(colored_areas)])
    for color, polygons in colored_areas:
        data += __varints([color]) + __encode_counts(polygons)
    for axis in (0, 1):
        data += __encode_coordinates(sections, axis)
    return __compress(bytes(data))


def save(path, budget_bytes, polar_weight, polar_latitudes, biomes, biome_tolerance):
    """
    Saves the Natural Earth land and lake polygons, simplified to fit in the budget, and the land colors of the biomes
    image (equirectangular, 90N 180W to 90S 180E, with water filled by the nearest land color), traced and simplified by
    the biome tolerance (degrees). See encode for the format.

    The points of each ring are chosen to minimize their line fit error plus a cost per point, which is shared by the
    whole globe so complex coasts get more points than straight ones. The chosen points are then moved off the coast to
    fit it better (see __refit and __optimize). Points south of the first polar latitude or north of the second count
    for polar weight times their error, and rings there for polar weight times their area.
    """
    land = __prepared_polygons(LAND_FILES, polar_weight, polar_latitudes)
    lakes = __prepared_polygons(LAKE_FILES, polar_weight, polar_latitudes)
    background, colored_areas = __biome_polygons(biomes, biome_tolerance)

    def encode_with(cost_per_point):
        simplified_land = __simplify_ranked(land, cost_per_point)
        simplified_lakes = __simplify_ranked(lakes, cost_per_point)
        return encode(simplified_land, simplified_lakes, background, colored_areas)

    # The smallest cost per point that fits, by bisection on a log scale
    low, high = 1e-12, 1e-3
    data = encode_with(high)
    while high / low > 1.03:
        middle = (low * high) ** 0.5
        candidate = encode_with(middle)
        if len(candidate) > budget_bytes:
            low = middle
        else:
            high, data = middle, candidate

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
