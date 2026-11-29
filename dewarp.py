"""Estimate smooth cross-page bending from multiple text rows."""

from bisect import bisect_right
from functools import lru_cache


def trace_height(trace, x):
    for (left, top), (right, bottom) in zip(trace, trace[1:]):
        if x <= right:
            weight = min(1, max(0, (x - left) / (right - left)))
            return top + (bottom - top) * weight
    return trace[-1][1]


def trace_error(lines):
    for line in lines:
        if any(b[0] - a[0] < .005 for a, b in zip(line, line[1:])) or line[-1][0] - line[0][0] < .25:
            return "Noktaları soldan sağa seçin ve satır yatayda sayfanın en az dörtte birine yayılsın."
    for x in {x for line in lines for x, _ in line} | {0, 1}:
        heights = [0, *(trace_height(line, x) for line in lines), 1]
        if any(b - a < .01 for a, b in zip(heights, heights[1:])):
            return "Satırları yukarıdan aşağıya seçin. Satırlar birbirini kesmemeli veya sayfa kenarına değmemeli."
    return None


def manual_flatten(image, traces, background):
    """Straighten traced baselines with a piecewise bilinear pixel map."""
    from PIL import Image

    width, height = image.size
    columns = sorted({0, width, *(round(x * width) for trace in traces for x, _ in trace)})
    rows = [0, *(round(trace_height(trace, .5) * height) for trace in traces), height]
    if any(right <= left for left, right in zip(rows, rows[1:])):
        return None
    source_rows = [[0, *(trace_height(trace, x / width) * height for trace in traces), height]
                   for x in columns]
    mesh = []
    for col, (left, right) in enumerate(zip(columns, columns[1:])):
        for row, (top, bottom) in enumerate(zip(rows, rows[1:])):
            a, b = source_rows[col], source_rows[col + 1]
            mesh.append(((left, top, right, bottom),
                         (left, a[row], left, a[row + 1], right, b[row + 1], right, b[row])))
    flattened = image.transform(image.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC,
                                fillcolor=background)

    def restore(x, y):
        col = min(len(columns) - 2, max(0, bisect_right(columns, x) - 1))
        row = min(len(rows) - 2, max(0, bisect_right(rows, y) - 1))
        horizontal = (x - columns[col]) / (columns[col + 1] - columns[col])
        vertical = (y - rows[row]) / (rows[row + 1] - rows[row])
        a, b = source_rows[col], source_rows[col + 1]
        left = a[row] + (a[row + 1] - a[row]) * vertical
        right = b[row] + (b[row + 1] - b[row]) * vertical
        return x, left + (right - left) * horizontal

    restore.column_knots = columns
    restore.row_knots = rows
    return flattened, restore


def flatten_curve(image, mask, background):
    """Return a temporary flattened image and a map into the unflattened image."""
    from PIL import Image

    if mask is None:
        return None
    sample = mask.copy()
    sample.thumbnail((420, 420), Image.Resampling.BOX)
    width, height = sample.size
    if min(width, height) < 100:
        return None
    profiles = []
    for index in range(17):
        left = round(width * (index + 1) / 19)
        right = round(width * (index + 2) / 19)
        rows = sample.crop((left, 0, right, height)).resize((1, height), Image.Resampling.BOX).tobytes()
        if sum(rows) >= 255 * 2:
            x = (left + right) / width - 1
            profiles.append((x, x * x, [(i, value) for i, value in enumerate(rows) if value >= 8]))
    if len(profiles) < 12:
        return None
    margin = height // 4

    @lru_cache(maxsize=400)
    def score(bow, tilt):
        projection = [0] * (height + 2 * margin)
        for x, square, rows in profiles:
            shift = margin - round(bow * square + tilt * x)
            for row, value in rows:
                target = row + shift
                if 0 <= target < len(projection):
                    projection[target] += value
        return sum(value * value for value in projection)

    max_bow = round(height * .12)
    max_tilt = round(height * .08)
    step = max(2, round(height * .012))
    tilts = range(-max_tilt, max_tilt + 1, step)
    straight = max(score(0, tilt) for tilt in (*tilts, 0))
    _, bow, tilt = max((score(bow, tilt), bow, tilt)
                       for bow in range(-max_bow, max_bow + 1, step)
                       for tilt in (*tilts, 0))
    best, bow, tilt = max((score(c, t), c, t)
                         for c in range(bow - step, bow + step + 1)
                         for t in range(tilt - step, tilt + step + 1))
    if abs(bow) < max(6, .022 * height) or best < straight * 1.23:
        return None

    scale = image.height / height
    bow *= scale
    tilt *= scale
    columns = sorted({round(image.width * i / 64) for i in range(65)})

    def shift(x):
        position = 2 * x / image.width - 1
        return bow * position ** 2 + tilt * position

    shifts = [shift(x) for x in columns]
    mesh = [((left, 0, right, image.height),
             (left, a, left, image.height + a, right, image.height + b, right, b))
            for left, right, a, b in zip(columns, columns[1:], shifts, shifts[1:])]
    flattened = image.transform(image.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC,
                                fillcolor=background)

    def restore(x, y):
        col = min(len(columns) - 2, max(0, bisect_right(columns, x) - 1))
        left, right = columns[col], columns[col + 1]
        weight = (x - left) / (right - left)
        return x, y + shifts[col] + (shifts[col + 1] - shifts[col]) * weight

    restore.column_knots = columns
    return flattened, restore, round(bow / image.height, 4)

