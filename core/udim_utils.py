"""UDIM tile coverage of polygons in the active UV layer."""

import math

import numpy as np


def _clip_polygon(points, axis, edge, direction):
    if not points:
        return points
    output = []
    previous = points[-1]
    previous_distance = (previous[axis] - edge) * direction
    for current in points:
        distance = (current[axis] - edge) * direction
        if (distance >= 0) != (previous_distance >= 0):
            ratio = previous_distance / (previous_distance - distance)
            output.append(tuple(a + (b - a) * ratio for a, b in zip(previous, current)))
        if distance >= 0:
            output.append(current)
        previous, previous_distance = current, distance
    return output


def _polygon_area(points):
    return abs(sum(
        a[0] * b[1] - a[1] * b[0]
        for a, b in zip(points, points[1:] + points[:1])
    )) * 0.5


def get_tile_coverage(obj):
    """Map used tiles to UV surface area, excluding edge-only intersections."""
    if obj.type != "MESH" or not obj.data.uv_layers.active or not obj.data.loops:
        return {}
    mesh = obj.data
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers.active.data.foreach_get("uv", coords)
    coords = coords.reshape(-1, 2)
    coverage = {}
    for polygon in mesh.polygons:
        points = coords[polygon.loop_start:polygon.loop_start + polygon.loop_total]
        if not np.isfinite(points).all():
            continue
        low_u, low_v = points.min(axis=0)
        high_u, high_v = points.max(axis=0)
        vertices = points.tolist()
        for v in range(max(0, math.floor(low_v)), min(100, math.ceil(high_v))):
            for u in range(max(0, math.floor(low_u)), min(10, math.ceil(high_u))):
                clipped = vertices
                for axis, edge, direction in ((0, u, 1), (0, u + 1, -1), (1, v, 1), (1, v + 1, -1)):
                    clipped = _clip_polygon(clipped, axis, edge, direction)
                area = _polygon_area(clipped)
                if area > 1e-10:
                    tile = 1001 + u + 10 * v
                    coverage[tile] = coverage.get(tile, 0.0) + area
    return coverage


def detect_object_udim_tile(obj):
    """Return the tile with the most UV coverage; ties favor the lower tile."""
    coverage = get_tile_coverage(obj)
    return max(coverage, key=lambda tile: (coverage[tile], -tile), default=1001)
