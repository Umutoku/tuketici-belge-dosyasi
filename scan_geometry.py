"""Local raster geometry. All maps run from OCR pixels back to source pixels."""

import math
from statistics import median


def rotation_map(size, original_size, degrees):
    angle = math.radians(degrees)
    cosine, sine = math.cos(angle), math.sin(angle)
    cx, cy = size[0] / 2, size[1] / 2
    ox, oy = original_size[0] / 2, original_size[1] / 2

    def restore(x, y):
        dx, dy = x - cx, y - cy
        return ox + cosine * dx - sine * dy, oy + sine * dx + cosine * dy

    return restore


def map_box(bounds, point_map):
    left, top, right, bottom = bounds
    fractions = [index / 16 for index in range(17)]
    columns = [left + (right - left) * ratio for ratio in fractions]
    columns.extend(x for x in getattr(point_map, "column_knots", ()) if left < x < right)
    rows = [top + (bottom - top) * ratio for ratio in fractions]
    rows.extend(y for y in getattr(point_map, "row_knots", ()) if top < y < bottom)
    horizontal = [point_map(x, y) for x in columns for y in (top, bottom)]
    vertical = [point_map(x, y) for y in rows for x in (left, right)]
    xs, ys = zip(*(horizontal + vertical))
    return min(xs), min(ys), max(xs), max(ys)


def chain_inverse(maps):
    def restore(x, y):
        for point_map in reversed(maps):
            x, y = point_map(x, y)
        return x, y

    if maps:
        restore.column_knots = getattr(maps[-1], "column_knots", ())
        restore.row_knots = getattr(maps[-1], "row_knots", ())
    return restore


def area(corners):
    return sum(x * v - y * u for (x, y), (u, v) in zip(corners, corners[1:] + corners[:1])) / 2


def ordered_quad(corners):
    edges = [(u - x, v - y) for (x, y), (u, v) in zip(corners, corners[1:] + corners[:1])]
    return all(x * v - y * u > 0 for (x, y), (u, v) in zip(edges, edges[1:] + edges[:1]))


def paper_corners(image):
    """Find a centered light sheet with visible edges against a darker background."""
    from PIL import Image, ImageDraw, ImageFilter

    sample = image.copy()
    sample.thumbnail((360, 360), Image.Resampling.BILINEAR)
    width, height = sample.size
    if min(width, height) < 48:
        return None
    edge = [sample.getpixel((x, y)) for x in range(0, width, 3) for y in (0, height - 1)]
    edge += [sample.getpixel((x, y)) for y in range(0, height, 3) for x in (0, width - 1)]
    paper = sample.crop((width // 3, height // 3, width * 2 // 3, height * 2 // 3))
    center_tones = sorted(paper.tobytes())
    light = center_tones[int(len(center_tones) * .9)]
    background = median(edge)
    if light < 175 or light - background < 45:
        return None
    threshold = background + (light - background) * .58
    mask = sample.filter(ImageFilter.MedianFilter(3)).point([255 if level >= threshold else 0 for level in range(256)])
    center = [(round(width * x), round(height * y)) for x, y in (
        (.5, .5), (.45, .45), (.55, .45), (.45, .55), (.55, .55), (.5, .36), (.5, .64))]
    start = next((point for point in center if mask.getpixel(point) == 255), None)
    if start is None:
        return None
    ImageDraw.floodfill(mask, start, 128)
    points = [(index % width, index // width) for index, level in enumerate(mask.tobytes()) if level == 128]
    if len(points) < width * height * .24:
        return None
    corners = [min(points, key=lambda p: p[0] + p[1]), max(points, key=lambda p: p[0] - p[1]),
               max(points, key=lambda p: p[0] + p[1]), min(points, key=lambda p: p[0] - p[1])]
    if not ordered_quad(corners):
        return None
    surface = area(corners)
    if not .26 * width * height <= surface <= .91 * width * height or not .77 <= len(points) / surface <= 1.1:
        return None
    if any(not (1 < x < width - 2 and 1 < y < height - 2) for x, y in corners):
        return None
    return [(x * image.width / width, y * image.height / height) for x, y in corners]


def perspective_coefficients(corners, size):
    """Homography from output rectangle corners to an ordered source quadrilateral."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = corners
    ux, uy = bx - cx, by - cy
    vx, vy = dx - cx, dy - cy
    sx, sy = ax - bx + cx - dx, ay - by + cy - dy
    determinant = ux * vy - vx * uy
    if abs(determinant) < 1e-6:
        return None
    g = (sx * vy - vx * sy) / determinant
    h = (ux * sy - sx * uy) / determinant
    if min(1 + g, 1 + h, 1 + g + h) <= .05:
        return None
    w, hgt = size
    return ((bx - ax + g * bx) / w, (dx - ax + h * dx) / hgt, ax,
            (by - ay + g * by) / w, (dy - ay + h * dy) / hgt, ay, g / w, h / hgt)


def projective_map(coefficients):
    a, b, c, d, e, f, g, h, *constant = coefficients
    i = constant[0] if constant else 1

    def restore(x, y):
        scale = g * x + h * y + i
        return (a * x + b * y + c) / scale, (d * x + e * y + f) / scale

    return restore


def rectified_traces(corners, traces):
    """Map control points on the original raster to unit-square page coordinates."""
    coefficients = perspective_coefficients(corners, (1, 1))
    if coefficients is None:
        return None
    a, b, c, d, e, f, g, h = coefficients
    # For homogeneous points the scale of the inverse matrix cancels out.
    forward = projective_map((e - f * h, c * h - b, b * f - c * e,
                              f * g - d, a - c * g, c * d - a * f,
                              d * h - e * g, b * g - a * h, a * e - b * d))
    try:
        projected = [[forward(x, y) for x, y in line] for line in traces]
    except ZeroDivisionError:
        return None
    if any(not -1e-7 <= value <= 1 + 1e-7 for line in projected for point in line for value in point):
        return None
    return [[(min(1, max(0, x)), min(1, max(0, y))) for x, y in line] for line in projected]


def rectify(image, corners, max_side):
    from PIL import Image

    a, b, c, d = corners
    width = (math.dist(a, b) + math.dist(d, c)) / 2
    height = (math.dist(a, d) + math.dist(b, c)) / 2
    scale = min(1, max_side / max(width, height))
    size = (round(width * scale), round(height * scale))
    if min(size) < 48:
        return None
    coefficients = perspective_coefficients(corners, size)
    if coefficients is None:
        return None
    return (image.transform(size, Image.Transform.PERSPECTIVE, coefficients,
                            Image.Resampling.BICUBIC, fillcolor=255),
            projective_map(coefficients))

