"""Yerel belge inceleme, kronoloji ve paket motoru."""

import hashlib
import html
import io
import json
import logging
import ntpath
import re
import unicodedata
import zipfile
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import chain, islice
from pathlib import PureWindowsPath
from urllib.parse import quote

from pypdf import PdfReader

import ocr
from dewarp import trace_error
from scan_geometry import area, ordered_quad, rectified_traces

pdf_logger = logging.getLogger("pypdf")
pdf_logger.addHandler(logging.NullHandler())
pdf_logger.propagate = False

LIMIT = 12 * 1024 * 1024
MAX_CANDIDATES = 300
MAX_DOCUMENTS = 20
DATE_RECHECK_BELOW = 90
TYPES = ("Fiş", "Fatura", "Servis fişi", "Yazışma", "Ekran görüntüsü", "Diğer")
MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".txt": "text/plain"}
DATE = re.compile(r"(?<![\w/.-])(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})(?![\w/.-])")
DECIMAL_AMOUNT = r"-?(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}"
AMOUNT = re.compile(r"(?<![\w.,+-])(?P<value>" + DECIMAL_AMOUNT + r")\s*(?:TL\b|TRY\b|₺)", re.I)
SERVICE_PRICE_LABEL = re.compile(r"^(?:servis|onarım)\s+bedeli\s*:\s*", re.I)
TOTAL_LABEL = re.compile(r"^(?:GENEL\s+)?TOPLAM(?=\s|:|\*|$)\s*:?\s*", re.I)
THERMAL_AMOUNT = re.compile(r"\*\s*(?P<value>" + DECIMAL_AMOUNT + r")")
KEY = re.compile(r"[a-zA-Z0-9_-]{1,64}")
SHA = re.compile(r"[0-9a-f]{64}")


class InputError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InputError(message)


def fields(value, allowed, required=()):
    require(isinstance(value, dict) and value.keys() <= set(allowed)
            and set(required) <= value.keys(), "JSON alanları beklenen biçimde değil.")
    return value


def string(value, label, limit=500, empty=False):
    require(isinstance(value, str) and len(value) <= limit
            and (empty or value.strip())
            and not re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", value),
            f"{label} geçersiz.")
    return value.strip()


def key(value):
    value = string(value, "Kayıt kimliği", 64)
    require(KEY.fullmatch(value), "Kayıt kimliğinde yalnız harf, rakam, tire ve alt çizgi kullanın.")
    return value


def windows_reserved(name):
    check = getattr(ntpath, "isreserved", None)
    return check(name) if check else PureWindowsPath(name).is_reserved()


def filename(value):
    name = string(value, "Dosya adı", 180)
    path = PureWindowsPath(name)
    require(path.name == name and not re.search(r'[<>:"/\\|?*\n]', name)
            and not windows_reserved(name) and path.suffix.lower() in MEDIA,
            "PDF, PNG, JPG veya UTF-8 TXT dosyası seçin.")
    return name


def document_date(value):
    try:
        parts = re.split(r"[./-]", value)
        if len(parts[0]) != 4:
            parts.reverse()
        return date(*map(int, parts)).isoformat()
    except (ValueError, TypeError):
        raise InputError("Tarih geçersiz. YYYY-AA-GG veya GG.AA.YYYY biçimini kullanın.") from None


def money(value):
    value = string(value, "Tutar", 24)
    require(re.fullmatch(r"-?\d{1,14}(?:[.,]\d{1,2})?", value),
            "Tutarı binlik ayırıcı olmadan, en fazla iki ondalıkla girin.")
    return format(Decimal(value.replace(",", ".")).quantize(Decimal("0.01")), "f")


def line_candidates(line, thermal_match=None):
    dates = ((match, "date", match[0]) for match in DATE.finditer(line))
    amounts = ((match, "amount", match[0]) for match in AMOUNT.finditer(line))
    thermal = [(thermal_match, "amount", thermal_match["value"])] if thermal_match else []
    for match, field, text in chain(dates, amounts, thermal):
        try:
            if field == "date":
                value = document_date(text)
            else:
                whole, fraction = text.split(",", 1)
                value = money(whole.replace(".", "") + "." + fraction[:2])
        except InputError:
            continue
        yield {field: value, "quote": line.strip()[:500]}, match


def extract_candidates(lines, page, located=None, thermal_totals=None):
    thermal_totals = thermal_totals or {}
    for number, line in enumerate(lines, 1):
        for candidate, match in line_candidates(line, thermal_totals.get(number - 1)):
            if page is not None:
                candidate.update(page=page, line=number)
            if located is not None:
                spans, size, point_map = located
                region = ocr.location(spans[number - 1], match, size, point_map)
                if region is None:
                    continue
                candidate.update(region)
            yield candidate


def add_candidates(info, candidates):
    result = info["candidates"]
    remaining = MAX_CANDIDATES - len(result)
    entries = list(islice(candidates, remaining + 1))
    result.extend(entries[:remaining])
    warning = f"İlk {MAX_CANDIDATES} tarih/tutar adayı gösteriliyor."
    if len(entries) > remaining and warning not in info["warnings"]:
        info["warnings"].append(warning)


def thermal_total_matches(lines, words_by_line):
    """Locate starred amounts beside a total label, including separately segmented blocks."""
    matches = {}
    standalone = [(index, match) for index, line in enumerate(lines)
                  if (match := THERMAL_AMOUNT.fullmatch(line))]
    for index, line in enumerate(lines):
        label = TOTAL_LABEL.match(line)
        if not label:
            continue
        if match := THERMAL_AMOUNT.fullmatch(line, label.end()):
            matches[index] = match
        if label.end() != len(line):
            continue
        _, top, right, bottom = words_by_line[index][-1]["box"]
        height = bottom - top
        aligned = []
        for other, match in standalone:
            left, amount_top, _, amount_bottom = words_by_line[other][0]["box"]
            gap = abs((amount_top + amount_bottom) - (top + bottom)) / 2
            if left >= right and gap <= max(height, amount_bottom - amount_top):
                aligned.append((gap, left - right, other, match))
        if aligned:
            _, _, other, match = min(aligned)
            matches[other] = match
    return matches


def read_raster(png, size, page, point_map=None, *, sparse=False, reader=None):
    words_by_line = (reader or ocr.read_words)(png, segmentation="sparse" if sparse else None)
    return parse_raster_words(words_by_line, size, page, point_map)


def parse_raster_words(words_by_line, size, page, point_map=None):
    recognized = [ocr.word_spans(words) for words in words_by_line]
    lines = [line for line, _ in recognized]
    located = ([spans for _, spans in recognized], size, point_map)
    totals = thermal_total_matches(lines, words_by_line)
    candidates = list(islice(extract_candidates(lines, page, located, totals), MAX_CANDIDATES + 1))
    word_scores = [word["confidence"] for words in words_by_line for word in words]
    word_score = sum(word_scores) / max(1, len(word_scores))
    return lines, candidates, word_score


def candidate_quality(rows, word_score):
    strong = sum(not row["low_confidence"] for row in rows)
    return strong, len(rows), sum(row["confidence"] for row in rows), word_score


def promote_confidence(row, reading):
    confidence = round(reading["confidence"], 1)
    if confidence > row["confidence"]:
        row.update(confidence=confidence, low_confidence=confidence < ocr.LOW_CONFIDENCE)


def refine_dates(png, rows):
    borderline = (row for row in rows if "date" in row
                  and ocr.LOW_CONFIDENCE <= row["confidence"] < DATE_RECHECK_BELOW)
    for row in islice(borderline, 3):
        try:
            reading = ocr.read_region(png, row["region"], margin=3, scale=2, segmentation="line")
            if reading and DATE.fullmatch(reading["text"]) and document_date(reading["text"]) == row["date"]:
                promote_confidence(row, reading)
        except ocr.OcrError:
            return
        except InputError:
            continue


def refine_totals(png, rows):
    attempts = 0
    for row in rows:
        if "amount" not in row or not row["low_confidence"]:
            continue
        quote = row["quote"]
        label = TOTAL_LABEL.match(quote)
        thermal = THERMAL_AMOUNT.fullmatch(quote, label.end() if label else 0) is not None
        if not thermal and not (label and AMOUNT.fullmatch(quote, label.end())):
            continue
        if attempts == 3:
            return rows
        attempts += 1
        try:
            margin, scale, segmentation = (2, 2, "word") if thermal else (1, 3, "line")
            reading = ocr.read_region(png, row["region"], margin=margin, scale=scale, segmentation=segmentation)
            pattern = THERMAL_AMOUNT if thermal else AMOUNT
            match = pattern.fullmatch(reading["text"]) if reading else None
            amount = money(match["value"].replace(".", "")) if match else None
        except ocr.OcrError:
            return rows
        except InputError:
            continue
        if amount != row["amount"]:
            continue
        promote_confidence(row, reading)
    return rows


def refine_service_prices(png, lines, rows):
    candidates = ((row, label) for row in rows if "amount" in row and row["low_confidence"]
                  if (label := SERVICE_PRICE_LABEL.match(row["quote"]))
                  if AMOUNT.fullmatch(row["quote"], label.end()))
    for row, label in islice(candidates, 3):
        readings = []
        try:
            for scale in (2, 3):
                reading = ocr.read_region(png, row["region"], margin=1, scale=scale, segmentation="line")
                if not reading or reading["confidence"] < ocr.LOW_CONFIDENCE:
                    break
                match = AMOUNT.fullmatch(reading["text"])
                if not match:
                    break
                readings.append((money(match["value"].replace(".", "")), reading))
        except ocr.OcrError:
            return
        except InputError:
            continue
        if len(readings) != 2 or readings[0][0] != readings[1][0]:
            continue
        amount, reading = readings[1]
        quote = row["quote"][:label.end()] + reading["text"]
        row.update(amount=amount, quote=quote)
        promote_confidence(row, min((item for _, item in readings), key=lambda item: item["confidence"]))
        if "line" in row:
            lines[row["line"] - 1] = quote


def contained_refinement(region, candidate):
    x, y, width, height = region
    left, top, candidate_width, candidate_height = candidate
    center_x, center_y = left + candidate_width / 2, top + candidate_height / 2
    if not (x <= center_x <= x + width and y <= center_y <= y + height):
        return None
    right = min(x + width, left + candidate_width)
    bottom = min(y + height, top + candidate_height)
    left, top = max(x, left), max(y, top)
    area = (right - left) * (bottom - top)
    if not (.85 * candidate_width * candidate_height <= area < width * height):
        return None
    return [left, top, right - left, bottom - top]


def refine_hybrid_regions(info, png, size, page, rows):
    original_regions = [row["region"] for row in rows]
    unresolved = list(range(len(rows)))
    for row in rows:
        row["region_engine"] = "rapidocr"
    for sparse in (False, True):
        if not unresolved:
            break
        try:
            _, locations, _ = read_raster(png, size, page, sparse=sparse)
        except ocr.OcrError:
            info["warnings"].append("Tesseract kaynak kutularını daraltamadı. RapidOCR kaynakları kullanılabilir.")
            break
        links = []
        for row, original_region in zip(rows, original_regions):
            field = "date" if "date" in row else "amount"
            links.append([(index, region) for index, other in enumerate(locations)
                          if other.get(field) == row[field]
                          if (region := contained_refinement(original_region, other["region"])) is not None])
        uses = Counter(index for matches in links for index, _ in matches)
        remaining = []
        for index in unresolved:
            matches = links[index]
            if len(matches) == 1 and uses[matches[0][0]] == 1:
                rows[index].update(region=matches[0][1], region_engine="tesseract")
            else:
                remaining.append(index)
        unresolved = remaining
    return rows


def finish_ocr_candidates(info, png, size, page, lines, rows, *, hybrid):
    if hybrid:
        add_candidates(info, refine_hybrid_regions(info, png, size, page, rows))
    else:
        refine_dates(png, rows)
        refine_service_prices(png, lines, rows)
        add_candidates(info, refine_totals(png, rows))


def scan_raster(info, raster, page=None, corners=None, traces=None):
    png, size = raster
    reader = None
    if ocr.hybrid_enabled() and not info.get("ocr_fallback"):
        from rapid_reader import read_words

        reader = read_words
    try:
        manual_variants = list(ocr.preprocess(png, manual_corners=corners, manual_lines=traces)) if traces else None
    except ocr.ControlPointError as error:
        raise InputError(str(error)) from error
    if reader is not None:
        try:
            baseline_lines, baseline, baseline_words = read_raster(png, size, page, reader=reader)
        except ocr.OcrError:
            info["ocr_fallback"] = "rapidocr_unavailable"
            reader = None
    active_engine = "hybrid" if reader is not None else "tesseract"
    previous = info.get("ocr_engine", active_engine)
    info["ocr_engine"] = active_engine if previous == active_engine else "mixed"
    if reader is None:
        baseline_lines, baseline, baseline_words = read_raster(png, size, page)
    try_upside_down = baseline_words < 68 and not any(not row["low_confidence"] for row in baseline)
    best = None
    variants = manual_variants if traces else ocr.preprocess(png, try_upside_down, corners)
    for corrected_png, point_map, settings in variants:
        try:
            lines, rows, word_score = read_raster(corrected_png, size, page, point_map, reader=reader)
        except ocr.OcrError:
            prefix = f"Sayfa {page} · " if page is not None else ""
            info["warnings"].append(prefix + "Bir OCR düzeltmesi tamamlanamadı. Tamamlanan okumalar kullanılabilir.")
            break
        quality = candidate_quality(rows, word_score)
        if best is None or quality > best[0]:
            best = quality, lines, rows, settings
    baseline_quality = candidate_quality(baseline, baseline_words)
    strongest_rows = best[2] if best and best[0] > baseline_quality else baseline
    few_lines_without_fields = not strongest_rows and 0 < len(baseline_lines) <= 12
    unresolved_total = (not any("amount" in row for row in strongest_rows)
                        and any(TOTAL_LABEL.match(line) for line in baseline_lines))
    can_retry = reader is None and not (corners or traces)
    pale_missing_amount = (can_retry and any("date" in row for row in strongest_rows)
                           and not any("amount" in row for row in strongest_rows) and ocr.pale_text(png))
    if can_retry and (few_lines_without_fields or unresolved_total or pale_missing_amount):
        try:
            sparse_png = ocr.grayscale_png(png) if pale_missing_amount else png
            lines, rows, word_score = read_raster(sparse_png, size, page, sparse=True)
        except ocr.OcrError:
            prefix = f"Sayfa {page} · " if page is not None else ""
            info["warnings"].append(prefix + "Seyrek metin OCR denemesi tamamlanamadı.")
        else:
            quality = candidate_quality(rows, word_score)
            if quality > baseline_quality and (best is None or quality > best[0]):
                settings = {"rotation_degrees": 0, "perspective": False, "deskew_degrees": 0,
                            "contrast": False, "dewarp": False, "segmentation": "sparse"}
                best = quality, lines, rows, settings
                strongest_rows = rows
    if can_retry and not strongest_rows:
        try:
            lines, rows, word_score = parse_raster_words(ocr.read_isolated_words(png), size, page)
        except ocr.OcrError:
            prefix = f"Sayfa {page} · " if page is not None else ""
            info["warnings"].append(prefix + "Ayrı metin bölgelerinde OCR tamamlanamadı.")
        else:
            if rows:
                settings = {"rotation_degrees": 0, "perspective": False, "deskew_degrees": 0,
                            "contrast": True, "dewarp": False, "segmentation": "isolated"}
                best = candidate_quality(rows, word_score), lines, rows, settings
    if best is None:
        if corners or traces:
            prefix = f"Sayfa {page} · " if page is not None else ""
            info["warnings"].append(prefix + "Elle seçilen ayarlardan OCR görünümü oluşturulamadı.")
        finish_ocr_candidates(info, png, size, page, baseline_lines, baseline, hybrid=reader is not None)
        return baseline_lines
    quality, processed_lines, processed, settings = best
    prefer_processed = bool(processed) if corners or traces else quality > baseline_quality
    preferred, alternate = (processed, baseline) if prefer_processed else (baseline, processed)
    primary_lines, alternate_lines = ((processed_lines, baseline_lines) if prefer_processed
                                      else (baseline_lines, processed_lines))
    comparison = {"page": page, **settings, "preferred": "processed" if prefer_processed else "baseline"}
    comparison["alternate_candidates"] = alternate[:MAX_CANDIDATES]
    info["ocr_comparisons"].append(comparison)
    if page is not None:
        info["alternate_ocr_lines"][page] = alternate_lines
    finish_ocr_candidates(info, png, size, page, primary_lines, preferred, hybrid=reader is not None)
    return primary_lines or alternate_lines


def scan_result(info):
    return {name: value for name, value in info.items() if name not in ("pages", "alternate_ocr_lines")}


def scan(name, data, manual_perspective=None, manual_dewarp=None):
    name = filename(name)
    require(0 < len(data) <= LIMIT, "Belge boş veya 12 MiB sınırını aşıyor.")
    extension = PureWindowsPath(name).suffix.lower()
    media = MEDIA[extension]
    perspective = normalize_perspective([] if manual_perspective is None else manual_perspective, media)
    dewarp = normalize_dewarp([] if manual_dewarp is None else manual_dewarp, media)
    manual_pages = configured_pages(perspective, dewarp)
    corners_by_page = {entry["page"]: entry["corners"] for entry in perspective}
    traces_by_page = {entry["page"]: entry["lines"] for entry in dewarp}
    info = {"name": name, "sha256": hashlib.sha256(data).hexdigest(), "media": media,
            "pages": [], "ocr_pages": [], "candidates": [], "warnings": [],
            "ocr_comparisons": [], "alternate_ocr_lines": {}, "manual_perspective": perspective,
            "manual_dewarp": dewarp}
    if media.startswith("image/"):
        signature = b"\x89PNG\r\n\x1a\n" if media == "image/png" else b"\xff\xd8\xff"
        require(data.startswith(signature), "Dosya içeriği görsel biçimiyle eşleşmiyor.")
        try:
            lines = scan_raster(info, ocr.image_input(data), corners=corners_by_page.get(1),
                                traces=traces_by_page.get(1))
            if not lines:
                info["warnings"].append("OCR görselde okunabilir metin bulamadı.")
            else:
                info["ocr_pages"].append(1)
        except (ocr.RasterError, ocr.OcrError) as error:
            info["warnings"].append(str(error))
        return info
    if extension == ".txt":
        try:
            pages = [data.decode("utf-8-sig")]
        except UnicodeDecodeError:
            pages = [None]
    else:
        require(data.startswith(b"%PDF-"), "Dosya içeriği PDF biçimiyle eşleşmiyor.")
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                info["warnings"].append("Şifreli PDF. Özgün dosyayı açıp sayfayı elle belirtin.")
                return info
            page_count = len(reader.pages)
        except Exception:
            info["warnings"].append("PDF sayfaları okunamadı. Özgün dosyayı kontrol edin.")
            return info
        pages = []
        info["page_count"] = page_count
        require(not any(page > page_count for page in manual_pages), "Elle düzeltme için seçilen sayfa belgede bulunamadı.")
        for index in range(min(page_count, 100)):
            try:
                pages.append(reader.pages[index].extract_text())
            except Exception:
                pages.append(None)
        if page_count > 100:
            info["warnings"].append("Yalnızca ilk 100 PDF sayfası otomatik incelendi.")
    automatic_remaining = ocr.MAX_SCAN_PAGES - len(manual_pages)
    ocr_stopped = False
    ocr_limited = False
    for page, content in enumerate(pages, 1):
        lines = content.splitlines() if content else []
        if len(lines) > 2000 or any(len(line) > 1000 for line in lines[:2000]):
            info["warnings"].append(f"Sayfa {page} için metin çıktısı kısaltıldı.")
        lines = [re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", " ", line[:1000])
                 for line in lines[:2000]]
        corners = corners_by_page.get(page)
        traces = traces_by_page.get(page)
        native = any(character.isalnum() for line in lines for character in line)
        recognized = []
        if extension == ".pdf" and not ocr_stopped and (page in manual_pages or not native):
            if page in manual_pages or automatic_remaining > 0:
                if page not in manual_pages:
                    automatic_remaining -= 1
                try:
                    recognized = scan_raster(info, ocr.pdf_page(data, page), page, corners, traces)
                except ocr.RasterError as error:
                    info["warnings"].append(f"Sayfa {page} · {error}")
                except ocr.OcrError as error:
                    info["warnings"].append(f"Sayfa {page} · {error}")
                    ocr_stopped = True
            else:
                ocr_limited = True
        if recognized:
            lines = recognized
            info["ocr_pages"].append(page)
        elif native:
            add_candidates(info, extract_candidates(lines, page))
        if not any(line.strip() for line in lines):
            info["warnings"].append(f"Sayfa {page} metin olarak okunamadı.")
        info["pages"].append(lines)
    if ocr_limited:
        info["warnings"].append(f"Bir belge için en fazla {ocr.MAX_SCAN_PAGES} metinsiz sayfa OCR ile okunur.")
    return info


def items(value, label, limit):
    require(isinstance(value, list) and len(value) <= limit, f"{label} listesi geçersiz.")
    return value


def integer(value, label):
    require(type(value) is int and 1 <= value <= 100_000, f"{label} pozitif tam sayı olmalı.")
    return value


def normalize_perspective(entries, media):
    entries = items(entries, "Elle seçilen sayfa", ocr.MAX_SCAN_PAGES)
    require(not entries or media != "text/plain", "TXT dosyasına perspektif düzeltmesi uygulanamaz.")
    pages = {}
    for entry in entries:
        entry = fields(entry, ("page", "corners"), ("page", "corners"))
        page = integer(entry["page"], "Sayfa")
        require(page <= (100 if media == "application/pdf" else 1), "Köşe seçimi için sayfa sınırı aşıldı.")
        require(page not in pages, "Bir sayfa için tek köşe seçimi gerekir.")
        points = entry["corners"]
        require(isinstance(points, list) and len(points) == 4 and all(
            isinstance(point, list) and len(point) == 2
            and all(type(value) in (float, int) and 0 <= value <= 1 for value in point)
            for point in points), "Dört köşenin koordinatları 0–1 aralığında olmalı.")
        require(ordered_quad(points) and area(points) >= .008,
                "Köşeleri sol üst, sağ üst, sağ alt, sol alt sırasıyla geçerli bir alan oluşturacak biçimde seçin.")
        pages[page] = {"page": page, "corners": points}
    return [pages[page] for page in sorted(pages)]


def normalize_dewarp(entries, media):
    entries = items(entries, "Elle düzleştirilen sayfa", ocr.MAX_SCAN_PAGES)
    require(not entries or media != "text/plain", "TXT dosyasına satır düzleştirmesi uygulanamaz.")
    pages = {}
    for entry in entries:
        entry = fields(entry, ("page", "lines"), ("page", "lines"))
        page = integer(entry["page"], "Sayfa")
        require(page <= (100 if media == "application/pdf" else 1), "Satır düzleştirmesi için sayfa sınırı aşıldı.")
        require(page not in pages, "Bir sayfa için tek satır seçimi gerekir.")
        lines = items(entry["lines"], "Kontrol satırı", 6)
        require(len(lines) >= 2, "En az iki kontrol satırı seçin.")
        for line in lines:
            require(isinstance(line, list) and 3 <= len(line) <= 10 and all(
                isinstance(point, list) and len(point) == 2
                and all(type(value) in (float, int) and 0 <= value <= 1 for value in point)
                for point in line), "Her satır için 0–1 aralığında 3–10 [x, y] noktası girin.")
        pages[page] = {"page": page, "lines": lines}
    return [pages[page] for page in sorted(pages)]


def configured_pages(perspective, dewarp):
    pages = {entry["page"] for entry in perspective + dewarp}
    require(len(pages) <= ocr.MAX_SCAN_PAGES, f"Elle düzeltme en fazla {ocr.MAX_SCAN_PAGES} farklı sayfaya uygulanabilir.")
    corners_by_page = {entry["page"]: entry["corners"] for entry in perspective}
    for entry in dewarp:
        corners = corners_by_page.get(entry["page"])
        if not corners:
            continue
        lines = rectified_traces(corners, entry["lines"])
        require(lines is not None, "Satır noktalarının tümü seçilen dört köşenin içinde olmalı.")
        error = trace_error(lines)
        require(error is None, error)
    return pages


def unique(records, record):
    require(record["id"] not in records, f"Yinelenen kayıt kimliği {record['id']}.")
    records[record["id"]] = record


def normalize_ocr(reading):
    keys = ("field", "value", "quote", "confidence")
    reading = fields(reading, keys, keys)
    field = reading["field"]
    confidence = reading["confidence"]
    require(field in ("date", "amount"), "OCR alanı tarih veya tutar olmalı.")
    require(type(confidence) in (int, float) and 0 <= confidence <= 100, "OCR puanı 0–100 aralığında olmalı.")
    value = (document_date(string(reading["value"], "OCR tarihi", 10))
             if field == "date" else money(reading["value"]))
    return {"field": field, "value": value, "quote": string(reading["quote"], "OCR metni"),
            "confidence": confidence}


def normalize(raw):
    raw = fields(raw, ("version", "title", "documents", "findings", "differences", "missing"),
                 ("version", "title"))
    version = raw["version"]
    require(type(version) is int and version in (1, 2, 3, 4, 5), "Desteklenen JSON sürümleri 1–5.")
    title = string(raw["title"], "Dosya adı", 150)
    documents = {}
    for row in items(raw.get("documents", []), "Belge", MAX_DOCUMENTS):
        row = fields(row, ("id", "name", "type", "sha256", "origin", "manual_perspective", "manual_dewarp"),
                     ("id", "name", "type"))
        record = {"id": key(row["id"]), "name": filename(row["name"]), "type": row["type"]}
        require(record["type"] in TYPES, "Belge türü geçersiz.")
        if row.get("sha256") is not None:
            digest = string(row["sha256"], "SHA-256", 64)
            require(SHA.fullmatch(digest), "SHA-256 küçük harfli onaltılık olmalı.")
            record["sha256"] = digest
        if row.get("origin"):
            record["origin"] = string(row["origin"], "Belgenin kökeni")
        media = MEDIA[PureWindowsPath(record["name"]).suffix.lower()]
        if "manual_perspective" in row:
            require(version >= 4, "Elle köşe seçimi JSON sürümü 4 gerektirir.")
            settings = normalize_perspective(row["manual_perspective"], media)
            if settings:
                record["manual_perspective"] = settings
        if "manual_dewarp" in row:
            require(version >= 5, "Elle satır düzleştirmesi JSON sürümü 5 gerektirir.")
            settings = normalize_dewarp(row["manual_dewarp"], media)
            if settings:
                record["manual_dewarp"] = settings
        configured_pages(record.get("manual_perspective", []), record.get("manual_dewarp", []))
        unique(documents, record)
    findings = {}
    for row in items(raw.get("findings", []), "Olay ve tutar", 400):
        row = fields(row, ("id", "event", "date", "amount", "note", "source"),
                     ("id", "event", "source"))
        record = {"id": key(row["id"]), "event": string(row["event"], "Olay", 150)}
        if row.get("date"):
            record["date"] = document_date(string(row["date"], "Tarih", 10))
        if row.get("amount") is not None:
            record["amount"] = money(row["amount"])
        if row.get("note"):
            record["note"] = string(row["note"], "Not")
        require(any(k in record for k in ("date", "amount", "note")),
                "Olay için tarih, tutar veya not girin.")
        source = row["source"]
        require(isinstance(source, dict), "Dayanak belirtilmeli.")
        if source.get("kind") == "statement":
            fields(source, ("kind",), ("kind",))
            record["source"] = {"kind": "statement"}
        else:
            fields(source, ("kind", "document", "page", "line", "quote", "region", "method", "ocr"),
                   ("kind", "document"))
            doc_id = key(source["document"])
            require(source["kind"] == "document" and doc_id in documents, "Dayanak belgesi bulunamadı.")
            src = {"kind": "document", "document": doc_id}
            name = documents[doc_id]["name"]
            media = MEDIA[PureWindowsPath(name).suffix.lower()]
            image = media.startswith("image/")
            require(version >= 2 or ("method" not in source and (image or "region" not in source)),
                    "OCR ve işaretli PDF dayanakları için en az JSON sürümü 2 gerekir.")
            if image or "region" in source:
                require(media != "text/plain", "TXT dayanağı sayfa ve satırla belirtilir.")
                region = source.get("region")
                require(isinstance(region, list) and len(region) == 4 and
                        all(type(n) in (float, int) and 0 <= n <= 1 for n in region) and
                        region[2] > 0 and region[3] > 0 and
                        region[0] + region[2] <= 1.0000001 and region[1] + region[3] <= 1.0000001,
                        "Görselde geçerli bir kaynak bölgesi seçin.")
                src["region"] = region
            if "method" in source:
                require(source["method"] == "ocr" and "region" in src, "OCR dayanağı işaretli bölge içermeli.")
                src["method"] = "ocr"
            if "ocr" in source:
                require(version >= 3 and src.get("method") == "ocr",
                        "İlk OCR okuması için JSON sürümü 3 ve işaretli OCR dayanağı gerekir.")
                src["ocr"] = normalize_ocr(source["ocr"])
            if image:
                require("page" not in source and "line" not in source, "Görsel dayanağı bölgeyle belirtilir.")
            else:
                src["page"] = integer(source.get("page", 1 if name.lower().endswith(".txt") else None), "Sayfa")
                require(not name.lower().endswith(".txt") or src["page"] == 1,
                        "TXT için sayfa numarası 1 olmalı.")
                if source.get("line") is not None:
                    src["line"] = integer(source["line"], "Satır")
            if source.get("quote"):
                src["quote"] = string(source["quote"], "Kaynak metni")
            require("line" in src or "quote" in src or "region" in src,
                    "Sayfa numarasına ek olarak satır veya özgün belgede aranacak ibare girin.")
            record["source"] = src
        unique(findings, record)
    differences = []
    for row in items(raw.get("differences", []), "Fark", 100):
        row = fields(row, ("label", "left", "right"), ("label", "left", "right"))
        left, right = key(row["left"]), key(row["right"])
        require(left in findings and right in findings, "Fark hesabındaki kayıt bulunamadı.")
        differences.append({"label": string(row["label"], "Fark adı", 150), "left": left, "right": right})
    missing = [string(item, "Eksik girdi") for item in items(raw.get("missing", []), "Eksik girdi", 100)]
    return {"version": version, "title": title, "documents": list(documents.values()),
            "findings": list(findings.values()), "differences": differences, "missing": missing}


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2).encode("utf-8")


def event_key(value):
    value = unicodedata.normalize("NFC", value).translate(str.maketrans({"I": "ı", "İ": "i"}))
    return " ".join(value.split()).casefold()


def review(raw, originals):
    case = normalize(raw)
    annexes = {}
    warnings = list(case["missing"])
    for number, document in enumerate(case["documents"], 1):
        original = originals.get(document["id"])
        available = original is not None and original["info"]["name"] == document["name"]
        if available and document.get("sha256"):
            available = original["info"]["sha256"] == document["sha256"]
        status = "Özgün dosya eklenmedi veya dosya özeti eşleşmedi."
        if available:
            info = original["info"]
            document["sha256"] = info["sha256"]
            if any(document.get(setting, []) != info.get(setting, [])
                   for setting in ("manual_perspective", "manual_dewarp")):
                warnings.append(f"Ek {number} · {document['name']} — Elle seçilen ayarlarla yeniden tarama gerekiyor.")
            for warning in info["warnings"]:
                warnings.append(f"Ek {number} · {document['name']} — {warning}")
            status = "Özgün dosya eklendi."
        else:
            warnings.append(f"Ek {number} · {document['name']} — {status}")
        annexes[document["id"]] = dict(document, number=number, available=available, status=status)
    groups = {}
    findings = {}
    for row in case["findings"]:
        source = row["source"]
        if source["kind"] == "statement":
            located = dict(source, label="Kullanıcı beyanı")
        else:
            annex = annexes[source["document"]]
            label = f"Ek {annex['number']} · {annex['type']} · {annex['name']}"
            status = annex["status"] if not annex["available"] else ""
            excerpt = source.get("quote")
            reading = source.get("ocr")
            comparison = reading["quote"] if reading else excerpt
            if "page" in source:
                label += f" · sayfa {source['page']}"
            if "line" in source:
                line_kind = "OCR satırı" if source.get("method") == "ocr" else "metin satırı"
                label += f" · {line_kind} {source['line']}"
            if source.get("method") == "ocr":
                label += " · OCR adayı"
            if "region" in source:
                label += " · işaretli bölge (" + ", ".join(f"{n:.1%}" for n in source["region"]) + ")"
            if annex["available"] and "page" in source:
                info = originals[source["document"]]["info"]
                page = source["page"]
                line = source.get("line")
                pages = info["pages"]
                alternatives = (pages[page - 1] if page <= len(pages) else [],
                                info.get("alternate_ocr_lines", {}).get(page, []))
                lines = [entry[line - 1] if line else " ".join(entry)
                         for entry in alternatives if not line or line <= len(entry)]
                if page > info.get("page_count", 100_000):
                    status = "Belirtilen sayfa belgede yok."
                elif not any(text.strip() for entry in alternatives for text in entry):
                    status = "Kaynak metni otomatik doğrulanamadı. Özgün sayfayı kontrol edin."
                elif not lines:
                    status = "Belirtilen metin satırı bulunamadı."
                elif comparison:
                    needle = " ".join(comparison.split())
                    if not any(needle in " ".join(text.split()) for text in lines):
                        status = "Girilen ibare çıkarılan kaynak metninde bulunamadı."
                elif line:
                    excerpt = next((text.strip()[:500] for text in lines if text.strip()), "")
                    if not excerpt:
                        status = "Belirtilen metin satırı boş."
            located = dict(source, label=label, status=status)
            if reading:
                low = reading["confidence"] < ocr.LOW_CONFIDENCE
                located["ocr"] = dict(reading, low_confidence=low,
                                      corrected=reading["value"] != row.get(reading["field"]))
                if low:
                    warnings.append(f"{row['event']} · {label} — İlk OCR okuması düşük güvenli.")
            if excerpt:
                located["quote"] = excerpt
            if status:
                warnings.append(f"{row['event']} · {label} — {status}")
        finding = dict(row, source=located)
        findings[row["id"]] = finding
        groups.setdefault(event_key(row["event"]), []).append(finding)
    chronology = []
    for rows in groups.values():
        rows.sort(key=lambda row: row.get("date", "9999-99-99"))
        dates = {row["date"] for row in rows if "date" in row}
        chronology.append({"event": rows[0]["event"], "sort": min(dates, default="9999-99-99"),
                           "conflict": len(dates) > 1, "findings": rows})
    chronology.sort(key=lambda group: (group["sort"], event_key(group["event"])))
    differences = []
    for row in case["differences"]:
        left, right = findings[row["left"]], findings[row["right"]]
        value = None
        if "amount" in left and "amount" in right:
            value = format(Decimal(left["amount"]) - Decimal(right["amount"]), ".2f")
        else:
            warnings.append(f"{row['label']} — En az bir tutar eksik.")
        differences.append({"label": row["label"], "left": left, "right": right, "value": value})
    report = {"case": case, "annexes": list(annexes.values()), "chronology": chronology,
              "differences": differences, "warnings": list(dict.fromkeys(warnings))}
    report["review_id"] = hashlib.sha256(json_bytes(report)).hexdigest()
    return report


def annex_path(annex):
    return f"ekler/Ek-{annex['number']:02d}-{annex['name']}"


def preview_path(annex, page):
    return f"gorunumler/Ek-{annex['number']:02d}-sayfa-{page}.png"


def report_html(report, previews=()):
    esc = html.escape
    annexes = {row["id"]: row for row in report["annexes"]}

    def source_markup(row):
        src = row["source"]
        label = esc(src["label"])
        image = ""
        if src["kind"] == "document" and annexes[src["document"]]["available"]:
            annex = annexes[src["document"]]
            href = quote(annex_path(annex))
            pdf = annex["name"].lower().endswith(".pdf")
            if pdf:
                href += f"#page={src['page']}"
            label = f'<a href="{href}">{label}</a>'
            if "region" in src:
                asset = href
                if pdf:
                    asset = (preview_path(annex, src["page"])
                             if (annex["id"], src["page"]) in previews else None)
                if asset:
                    x, y, w, h = (n * 100 for n in src["region"])
                    style = f"left:{x:.4f}%;top:{y:.4f}%;width:{w:.4f}%;height:{h:.4f}%"
                    image = (f'<div class="image"><img src="{asset}" alt="{esc(src["label"])}">'
                             f'<span style="{style}" aria-hidden="true"></span></div>')
                else:
                    image = '<p class="warn">İşaretli sayfa görünümü oluşturulamadı.</p>'
        excerpt = f'<blockquote>{esc(src["quote"])}</blockquote>' if src.get("quote") else ""
        status = f'<p class="warn">{esc(src["status"])}</p>' if src.get("status") else ""
        audit = ""
        reading = src.get("ocr")
        if reading:
            value = reading["value"] + (" TL" if reading["field"] == "amount" else "")
            flags = (" · Düşük güven" if reading["low_confidence"] else "")
            if reading["corrected"]:
                flags += " · Elle düzeltildi"
            css = ' class="warn"' if reading["low_confidence"] else ""
            audit = f'<p{css}>İlk OCR okuması · {esc(value)} · {reading["confidence"]:g}/100{flags}</p>'
            if reading["quote"] != src.get("quote"):
                audit += f'<blockquote>{esc(reading["quote"])}</blockquote>'
        return label + excerpt + audit + status + image

    events = []
    for group in report["chronology"]:
        heading = esc(group["event"])
        flag = '<p class="warn">Tarih çelişkisi</p>' if group["conflict"] else ""
        lines = []
        for row in group["findings"]:
            amount = f' · {esc(row["amount"])} TL' if "amount" in row else ""
            note = f'<p>{esc(row["note"])}</p>' if row.get("note") else ""
            lines.append(f'<li><strong>{esc(row.get("date", "Tarih belirtilmedi"))}{amount}</strong>'
                         f'{note}<div>{source_markup(row)}</div></li>')
        events.append(f'<article><h3>{heading}</h3>{flag}<ul>{"".join(lines)}</ul></article>')
    differences = []
    for row in report["differences"]:
        left, right = row["left"], row["right"]
        formula = ("Girdi eksik" if row["value"] is None else
                   f'{left["amount"]} TL − ({right["amount"]} TL) = {row["value"]} TL')
        differences.append(f'<article><h3>{esc(row["label"])}</h3><p>{esc(formula)}</p>'
                           f'<p>Eksilen · {esc(left["event"])}</p>{source_markup(left)}'
                           f'<p>Çıkarılan · {esc(right["event"])}</p>{source_markup(right)}</article>')
    annex_list = []
    for annex in report["annexes"]:
        label = f'Ek {annex["number"]} · {annex["type"]} · {annex["name"]}'
        if annex["available"]:
            label = f'<a href="{quote(annex_path(annex))}">{esc(label)}</a>'
        else:
            label = esc(label)
        origin = f'<br>{esc(annex["origin"])}' if "origin" in annex else ""
        digest = f'<br><small>SHA-256 {esc(annex["sha256"])}</small>' if annex.get("sha256") else ""
        annex_list.append(f'<li>{label}<br>{esc(annex["status"])}{origin}{digest}</li>')
    warnings = "".join(f'<li>{esc(warning)}</li>' for warning in report["warnings"])
    empty = "<p>Kayıt yok.</p>"
    return f"""<!doctype html>
<html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{esc(report["case"]["title"])}</title>
<style>
body{{font:16px/1.55 system-ui,sans-serif;color:#182837;margin:2rem auto;padding:0 1rem;max-width:62rem;overflow-wrap:anywhere}}
article{{border-top:1px solid #abb9c2;padding:.5rem 0}} a{{color:#005772}} li{{margin:.6rem 0}}
h1,h2,h3{{line-height:1.2}} blockquote{{margin:.4rem 0;padding-left:.7rem;border-left:3px solid #899fac}}
.warn{{color:#8a4008;font-weight:650}} .image{{position:relative;width:min(100%,32rem);margin:.7rem 0}}
.image img{{width:100%;display:block}} .image span{{position:absolute;background:#ffcb4426;outline:2px solid #934205}}
@media print{{a{{color:inherit}} article,h2{{break-after:avoid}} .image{{break-inside:avoid}}}}
</style>
<header><p>Tüketici belge dosyası</p><h1>{esc(report["case"]["title"])}</h1></header>
<main><h2>Kronoloji</h2>{''.join(events) or empty}
<h2>Tutar farkları</h2>{''.join(differences) or empty}
<h2>Eksik veya kontrol edilecek girdiler</h2><ul>{warnings or '<li>Kayıt yok.</li>'}</ul>
<h2>Numaralı ekler</h2><ol>{''.join(annex_list) or '<li>Kayıt yok.</li>'}</ol></main>
</html>"""


def package(raw, originals, approval):
    report = review(raw, originals)
    require(approval == report["review_id"], "Paket için güncel önizlemeyi inceleyip onaylayın.")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        annexes = {row["id"]: row for row in report["annexes"]}
        previews = set()
        failed_previews = set()
        for row in report["case"]["findings"]:
            source = row["source"]
            if "region" not in source or "page" not in source:
                continue
            annex = annexes[source["document"]]
            location = (annex["id"], source["page"])
            if not annex["available"] or location in previews or location in failed_previews:
                continue
            try:
                png, _ = ocr.pdf_page(originals[annex["id"]]["data"], source["page"])
            except ocr.RasterError:
                failed_previews.add(location)
            else:
                archive.writestr(preview_path(annex, source["page"]), png)
                previews.add(location)
        archive.writestr("kronoloji.html", report_html(report, previews).encode("utf-8"))
        archive.writestr(f"dosya-v{report['case']['version']}.json", json_bytes(report["case"]))
        for annex in report["annexes"]:
            if annex["available"]:
                archive.writestr(annex_path(annex), originals[annex["id"]]["data"])
    return output.getvalue()
