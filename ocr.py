"""Local image preparation, PDF page rendering and OCR transport."""

import io
import json
import math
import os
import shutil
import subprocess
from collections import deque
from pathlib import Path

from dewarp import flatten_curve, manual_flatten, trace_error
from scan_geometry import chain_inverse, map_box, paper_corners, rectified_traces, rectify, rotation_map

MAX_SIDE = 2600
MAX_IMAGE_PIXELS = 32_000_000
MAX_SCAN_PAGES = 12
LOW_CONFIDENCE = 85
WORKER = Path(__file__).with_name("ocr_worker.cjs")


class RasterError(ValueError):
    pass


class OcrError(RuntimeError):
    pass


class ControlPointError(ValueError):
    pass


def hybrid_enabled():
    return os.environ.get("TUKETICI_OCR") != "tesseract"


def png_bytes(image):
    with io.BytesIO() as output:
        image.save(output, format="PNG")
        return output.getvalue()


def image_input(data):
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise RasterError("OCR için Pillow kurulumu eksik.") from error

    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise RasterError("Görsel otomatik okuma için fazla büyük.")
            oriented = ImageOps.exif_transpose(source)
            oriented.thumbnail((MAX_SIDE, MAX_SIDE))
            rgba = oriented.convert("RGBA")
            with Image.new("RGB", rgba.size, "white") as image:
                image.paste(rgba, mask=rgba.getchannel("A"))
                return png_bytes(image), image.size
    except (OSError, Image.DecompressionBombError) as error:
        raise RasterError("Görsel otomatik okuma için açılamadı.") from error


def pdf_page(data, number):
    try:
        import pypdfium2 as pdfium
        import PIL.Image  # Required by the PDFium bitmap adapter.
    except ImportError as error:
        raise RasterError("PDF görüntüsü için pypdfium2 veya Pillow kurulumu eksik.") from error

    try:
        with pdfium.PdfDocument(data) as document:
            if not 1 <= number <= len(document):
                raise RasterError("PDF sayfası bulunamadı.")
            page = document[number - 1]
            try:
                width, height = page.get_size()
                if min(width, height) <= 0:
                    raise RasterError("PDF sayfasının boyutu geçersiz.")
                scale = min(200 / 72, MAX_SIDE / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    return png_bytes(image), image.size
                finally:
                    bitmap.close()
            finally:
                page.close()
    except (pdfium.PdfiumError, OSError, OverflowError) as error:
        raise RasterError("PDF sayfası görüntüye dönüştürülemedi.") from error


def read_words(png, *, segmentation=None):
    node = shutil.which("node")
    if not node:
        raise OcrError("OCR için Node.js bulunamadı. README'deki yerel kurulumu kontrol edin.")
    try:
        command = [node, str(WORKER)]
        if segmentation:
            command.append("--" + segmentation)
        result = subprocess.run(command, input=png, capture_output=True,
                                check=True, timeout=25,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired as error:
        raise OcrError("Yerel OCR zaman sınırını aştı.") from error
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        raise OcrError("Yerel OCR çalışmadı. Türkçe dil verisini ve npm kurulumunu kontrol edin.") from error


def read_region(png, region, *, margin, scale, segmentation):
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(png)) as image:
        x, y, width, height = region
        left = max(0, int(x * image.width) - margin)
        top = max(0, int(y * image.height) - margin)
        right = min(image.width, round((x + width) * image.width) + margin)
        bottom = min(image.height, round((y + height) * image.height) + margin)
        crop_width, crop_height = right - left, bottom - top
        if not (1 <= crop_width <= 1024 and 1 <= crop_height <= 256):
            return None
        crop = image.crop((left, top, right, bottom)).convert("L")
        enlarged = crop.resize((crop_width * scale, crop_height * scale), Image.Resampling.LANCZOS)
        words = read_words(png_bytes(ImageOps.expand(enlarged, border=15, fill=255)), segmentation=segmentation)
    if len(words) == 1:
        line = words[0]
        text, _ = word_spans(line)
        return {"text": text, "confidence": min(word["confidence"] for word in line)}
    return None


def image_quantile(histogram, fraction):
    target = max(1, math.ceil(sum(histogram) * fraction))
    for value, count in enumerate(histogram):
        target -= count
        if target <= 0:
            return value
    return 255


def ink_mask(image):
    from PIL import Image

    sample = image.copy()
    sample.thumbnail((760, 760), Image.Resampling.LANCZOS)
    histogram = sample.histogram()
    dark = image_quantile(histogram, .003)
    background = image_quantile(histogram, .9)
    if background - dark < 10:
        return None, dark, background
    threshold = dark + (background - dark) * .48
    mask = sample.point([255 if value <= threshold else 0 for value in range(256)])
    return (mask if mask.histogram()[255] >= 80 else None), dark, background


def pale_text(png):
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        _, dark, background = ink_mask(image.convert("L"))
    return background >= 230 and 10 <= background - dark <= 35


def grayscale_png(png):
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        return png_bytes(image.convert("L"))


def isolated_regions(mask):
    width, height = mask.size
    ink = bytearray(mask.tobytes())
    if ink.count(255) > width * height * .15:
        return []

    regions = []
    for start, value in enumerate(ink):
        if not value:
            continue
        ink[start] = 0
        queue = deque([start])
        top, left = divmod(start, width)
        bottom, right = top, left
        while queue:
            index = queue.popleft()
            y, x = divmod(index, width)
            left, right = min(left, x), max(right, x)
            top, bottom = min(top, y), max(bottom, y)
            neighbors = (index - width, index + width,
                         index - 1 if x else -1, index + 1 if x < width - 1 else -1)
            for neighbor in neighbors:
                if 0 <= neighbor < len(ink) and ink[neighbor]:
                    ink[neighbor] = 0
                    queue.append(neighbor)
        region_width, region_height = right - left + 1, bottom - top + 1
        if (24 <= region_width <= width * .65 and 7 <= region_height <= height * .16
                and region_width >= region_height * 1.5):
            regions.append((left, top, right + 1, bottom + 1))
            if len(regions) > 10:
                return []
    return regions


def read_isolated_words(png):
    from PIL import Image, ImageChops, ImageFilter, ImageOps

    with Image.open(io.BytesIO(png)) as image:
        gray = image.convert("L")
    background = image_quantile(gray.histogram(), .9)
    if background < 230:
        return []
    mask = gray.point([255 if value < background - 6 else 0 for value in range(256)])
    regions = isolated_regions(mask.filter(ImageFilter.MaxFilter(3)))
    if len(regions) < 2:
        return []

    recognized = []
    scale, border = 3, 15
    for left, top, right, bottom in regions:
        tile = gray.crop((left, top, right, bottom))
        local_ink = ImageChops.subtract(tile.filter(ImageFilter.GaussianBlur(4)), tile)
        contrast = ImageOps.invert(ImageOps.autocontrast(local_ink))
        enlarged = contrast.resize((tile.width * scale, tile.height * scale), Image.Resampling.LANCZOS)
        segmentation = "line" if tile.width >= tile.height * 2 else None
        lines = read_words(png_bytes(ImageOps.expand(enlarged, border=border, fill=255)),
                           segmentation=segmentation)
        for line in lines:
            for word in line:
                word["box"] = [offset + (coordinate - border) / scale
                               for offset, coordinate in zip((left, top, left, top), word["box"])]
        recognized.extend(lines)
    return recognized


def projection_score(mask, angle):
    from PIL import Image

    rotated = mask.rotate(angle, Image.Resampling.BILINEAR, expand=True)
    rows = rotated.resize((1, rotated.height), Image.Resampling.BOX).tobytes()
    return sum((value * rotated.width) ** 2 for value in rows)


def deskew_angle(mask):
    if mask is None:
        return 0
    straight = projection_score(mask, 0)
    score, angle = max((projection_score(mask, step / 2), step / 2) for step in range(-20, 21))
    return angle if abs(angle) >= 1 and score > straight * 1.15 else 0


def traced_raster(base, manual_corners, traces):
    width, height = base.size
    if manual_corners:
        corners = [(x * width, y * height) for x, y in manual_corners]
        normalized = manual_corners
    else:
        corners = paper_corners(base)
        normalized = [(x / width, y / height) for x, y in corners] if corners else None
    if normalized:
        projected = rectified_traces(normalized, traces)
        if projected is not None and not trace_error(projected):
            perspective = rectify(base, corners, MAX_SIDE)
            if perspective:
                rectified, camera_map = perspective
                _, _, background = ink_mask(rectified)
                result = manual_flatten(rectified, projected, background)
                if result:
                    flattened, restore = result
                    return flattened, chain_inverse((camera_map, restore)), "manual" if manual_corners else "automatic"
        if manual_corners:
            return None
    error = trace_error(traces)
    if error:
        raise ControlPointError(error)
    _, _, background = ink_mask(base)
    result = manual_flatten(base, traces, background)
    if result:
        return (*result, None)
    return None


def preprocess(png, try_upside_down=False, manual_corners=None, manual_lines=None):
    """Rectify detected or selected corners before flattening text on that raster."""
    from PIL import Image

    with Image.open(io.BytesIO(png)) as source:
        base = source.convert("L")
    if manual_lines:
        result = traced_raster(base, manual_corners, manual_lines)
        if result:
            flat, mapping, perspective_source = result
            settings = {"rotation_degrees": 0, "perspective": bool(perspective_source),
                        "deskew_degrees": 0, "contrast": False, "dewarp": True, "dewarp_source": "manual"}
            if perspective_source:
                settings["perspective_source"] = perspective_source
            yield png_bytes(flat), mapping, settings
        return
    corners = ([(x * base.width, y * base.height) for x, y in manual_corners]
               if manual_corners else paper_corners(base))
    perspective = rectify(base, corners, MAX_SIDE) if corners else None
    if manual_corners and perspective is None:
        return
    base_maps = []
    if perspective:
        base, camera_map = perspective
        base_maps.append(camera_map)
    mask, dark, background = ink_mask(base)
    sideways = (not manual_corners and mask is not None
                and projection_score(mask, 90) > projection_score(mask, 0) * 1.25)
    turns = [0]
    if sideways:
        turns.extend((-90, 90))
    elif not manual_corners and try_upside_down and mask is not None:
        turns.append(180)
    for turn in turns:
        if sideways and turn == 0 and not perspective:
            continue
        maps = list(base_maps)
        image = base
        oriented_mask = mask
        if turn:
            image = base.rotate(turn, expand=True)
            maps.append(rotation_map(image.size, base.size, turn))
            oriented_mask = mask.rotate(turn, expand=True)
        angle = deskew_angle(oriented_mask)
        contrast = dark >= 145 and background >= 180 and 10 <= background - dark < 100
        settings = {"rotation_degrees": turn, "perspective": bool(perspective),
                    "deskew_degrees": angle, "contrast": contrast, "dewarp": False}
        if manual_corners:
            settings["perspective_source"] = "manual"
        elif perspective:
            settings["perspective_source"] = "automatic"
        projection = flatten_curve(image, oriented_mask, background)
        if projection:
            flat, restore, strength = projection
            if contrast:
                flat = strengthen_contrast(flat)
            curved_settings = dict(settings, deskew_degrees=0, dewarp=True,
                                   dewarp_source="automatic", dewarp_fraction=strength)
            yield png_bytes(flat), chain_inverse([*maps, restore]), curved_settings
        if not (turn or angle or contrast or perspective):
            continue
        if angle:
            previous_size = image.size
            image = image.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=background)
            maps.append(rotation_map(image.size, previous_size, angle))
        if contrast:
            image = strengthen_contrast(image)
        yield png_bytes(image), chain_inverse(maps), settings


def strengthen_contrast(image):
    from PIL import ImageFilter, ImageOps

    normalized = ImageOps.autocontrast(image, cutoff=(.1, 0))
    kernel = 7 if min(image.size) >= 800 else 3
    return normalized.filter(ImageFilter.MinFilter(kernel))


def word_spans(words):
    """Build the exact line the date/amount patterns match, with character offsets."""
    parts = []
    spans = []
    offset = 0
    for word in words:
        text = word["text"]
        spans.append((offset, offset + len(text), word))
        parts.append(text)
        offset += len(text) + 1
    return " ".join(parts), spans


def location(spans, match, size, point_map=None):
    words = [word for start, end, word in spans if start < match.end() and end > match.start()]
    width, height = size
    bounds = (min(word["box"][0] for word in words), min(word["box"][1] for word in words),
              max(word["box"][2] for word in words), max(word["box"][3] for word in words))
    left, top, right, bottom = map_box(bounds, point_map) if point_map else bounds
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(width, right), min(height, bottom)
    if x1 <= x0 or y1 <= y0:
        return None
    confidence = round(min(word["confidence"] for word in words), 1)
    return {"region": [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height],
            "confidence": confidence, "low_confidence": confidence < LOW_CONFIDENCE, "method": "ocr"}

