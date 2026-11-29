import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image, ImageDraw
from pypdf import PdfReader

import engine
import ocr
from dewarp import manual_flatten
from scan_geometry import chain_inverse, map_box, paper_corners, perspective_coefficients, projective_map, rectified_traces, rotation_map

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.case = json.loads((EXAMPLES / "ornek-dosya-v1.json").read_bytes())
        self.originals = {}
        for doc in self.case["documents"]:
            data = (EXAMPLES / doc["name"]).read_bytes()
            self.originals[doc["id"]] = {"data": data, "info": engine.scan(doc["name"], data)}

    def test_review_and_originals(self):
        report = engine.review(self.case, self.originals)
        sales = next(row for row in report["chronology"] if row["event"] == "Satış")
        self.assertTrue(sales["conflict"])
        pdf, image = sales["findings"]
        self.assertEqual((pdf["date"], pdf["source"]["page"], pdf["source"]["line"]), ("2026-11-12", 2, 2))
        self.assertFalse(pdf["source"]["status"])
        self.assertEqual(image["date"], "2026-11-13")
        self.assertEqual(image["source"]["region"], [0.072, 0.44, 0.55, 0.2])
        self.assertIn("Kullanıcı beyanı", str(report["chronology"]))
        self.assertEqual(report["differences"][0]["value"], "300.00")
        self.assertTrue(any("Ödeme dekontu" in item for item in report["warnings"]))
        self.assertFalse(any("okunamadı" in item for item in report["warnings"]))
        with zipfile.ZipFile(io.BytesIO(engine.package(self.case, self.originals, report["review_id"]))) as archive:
            rendered = archive.read("kronoloji.html").decode()
            self.assertIn("ekler/Ek-01-ornek-fatura.pdf#page=2", rendered)
            self.assertIn("left:7.2000%;top:44.0000%;width:55.0000%;height:20.0000%", rendered)
            self.assertIn("1250.00 TL − (950.00 TL) = 300.00 TL", rendered)
            for annex in report["annexes"]:
                original = self.originals[annex["id"]]["data"]
                self.assertEqual(archive.read(engine.annex_path(annex)), original)

    def test_starred_total_requires_a_total_label_in_the_same_ocr_row(self):
        lines = ["*123,00", "TOPLAM", "*37,00", "*51,00", "GENEL TOPLAM: *2.357,00",
                 "TOPLAM KDV *15,00", "TOPLAM *85,00 TL"]
        boxes = [(85, 15, 120, 30), (5, 55, 43, 74), (85, 68, 120, 85), (85, 91, 120, 110),
                 (5, 130, 120, 146), (5, 150, 120, 168), (5, 170, 120, 187)]
        words = [[{"box": box}] for box in boxes]
        totals = engine.thermal_total_matches(lines, words)
        self.assertEqual(set(totals), {2, 4})
        candidates = engine.extract_candidates(lines, 1, thermal_totals=totals)
        self.assertEqual([(row["line"], row["amount"]) for row in candidates],
                         [(3, "37.00"), (5, "2357.00"), (7, "85.00")])
        self.assertEqual(list(engine.line_candidates("TOPLAM *37,00")), [])

    def test_starred_total_reread_only_promotes_an_agreeing_value(self):
        original = {"amount": "37.00", "confidence": 69, "low_confidence": True,
                    "quote": "TOPLAM *37,00", "region": [.68, .75, .21, .04]}
        for text, confidence, expected in (("*37,00", 91, 91), ("*87,00", 99, 69), ("*37,00", 50, 69)):
            with self.subTest(text=text, confidence=confidence):
                with patch.object(ocr, "read_region", return_value={"text": text, "confidence": confidence}) as read:
                    candidate, = engine.refine_totals(b"original", [dict(original)])
                read.assert_called_once_with(b"original", original["region"], margin=2, scale=2, segmentation="word")
                self.assertEqual(candidate, dict(original, confidence=expected, low_confidence=expected < ocr.LOW_CONFIDENCE))

    def test_currency_total_reread_preserves_page_line_and_region(self):
        original = {"amount": "8400.00", "confidence": 79, "low_confidence": True,
                    "quote": "Toplam 8.400,00TL", "page": 1, "line": 6, "region": [.77, .466, .059, .008]}
        unrelated = dict(original, quote="Toplam KDV 8.400,00TL", line=5)
        for text, expected in (("8.400,00 TL", 86), ("8.400,00", 79), ("8.100,00 TL", 79)):
            with self.subTest(text=text):
                reading = {"text": text, "confidence": 86}
                with patch.object(ocr, "read_region", return_value=reading) as read:
                    candidate, other = engine.refine_totals(b"original", [dict(original), dict(unrelated)])
                read.assert_called_once_with(b"original", original["region"], margin=1, scale=3, segmentation="line")
                self.assertEqual(candidate, dict(original, confidence=expected,
                                                 low_confidence=expected < ocr.LOW_CONFIDENCE))
                self.assertEqual(other, unrelated)

    def test_borderline_date_reread_uses_only_the_selected_occurrence(self):
        original = {"date": "2024-05-04", "confidence": ocr.LOW_CONFIDENCE, "low_confidence": False,
                    "quote": "Tarihi 04/05/2024", "region": [.218, .183, .08, .02]}
        duplicate = dict(original, confidence=96, quote="04/05/2024", region=[.699, .494, .079, .022])
        for confidence, text, expected in (
            (ocr.LOW_CONFIDENCE, "04/05/2024", 96), (89, "04/05/2024", 96), (89, "02/05/2024", 89),
        ):
            with self.subTest(confidence=confidence, text=text):
                rows = [dict(original, confidence=confidence), dict(duplicate)]
                with patch.object(ocr, "read_region", return_value={"text": text, "confidence": 96}) as read:
                    engine.refine_dates(b"original", rows)
                read.assert_called_once_with(b"original", original["region"], margin=3, scale=2, segmentation="line")
                self.assertEqual(rows, [dict(original, confidence=expected), duplicate])

    def test_hybrid_boxes_require_a_unique_matching_value_and_position(self):
        date = {"date": "2024-10-22", "quote": "Tarihi 22/10/2024", "confidence": 99.0, "page": 1}
        left = dict(date, region=[.10, .20, .20, .10])
        right = dict(date, region=[.60, .20, .20, .10])
        overlapping = dict(date, region=[.62, .21, .20, .10])
        locations = [dict(date, region=[.12, .22, .10, .05]),
                     dict(date, region=[.65, .23, .10, .05]),
                     dict(date, date="2024-10-18", region=[.13, .22, .10, .05])]
        info = {"warnings": []}
        rows = [dict(left), dict(right), dict(overlapping)]
        with patch.object(engine, "read_raster", return_value=([], locations, 90)):
            engine.refine_hybrid_regions(info, b"png", (100, 100), 1, rows)
        self.assertEqual(rows[0]["region_engine"], "tesseract")
        self.assertAlmostEqual(rows[0]["region"][2], .10)
        self.assertEqual({key: rows[0][key] for key in date}, date)
        self.assertEqual(rows[1:], [dict(row, region_engine="rapidocr") for row in (right, overlapping)])
        self.assertEqual(info["warnings"], [])

    def test_missing_rapidocr_falls_back_for_the_document(self):
        info = {"warnings": [], "candidates": []}
        candidate = {"date": "2024-10-22", "quote": "22/10/2024", "confidence": 96,
                     "low_confidence": False, "region": [.2, .2, .1, .02], "method": "ocr"}

        def read(png, size, page, *, reader=None):
            if reader is not None:
                raise ocr.OcrError("Model eksik.")
            return ["22/10/2024"], [dict(candidate, page=page)], 96

        with (
            patch.object(ocr, "hybrid_enabled", return_value=True),
            patch.object(ocr, "preprocess", return_value=[]),
            patch.object(ocr, "pale_text", return_value=False),
            patch.object(engine, "read_raster", side_effect=read) as page_reader,
        ):
            for page in (1, 2):
                self.assertEqual(engine.scan_raster(info, (b"png", (100, 100)), page), ["22/10/2024"])
        self.assertEqual([call.kwargs.get("reader") is not None for call in page_reader.call_args_list],
                         [True, False, False])
        self.assertEqual((info["ocr_engine"], info["ocr_fallback"]), ("tesseract", "rapidocr_unavailable"))
        self.assertEqual(info["candidates"], [dict(candidate, page=1), dict(candidate, page=2)])

    def test_service_price_crop_correction_requires_agreement_and_preserves_pdf_source(self):
        original = {"amount": "1205.56", "quote": "Servis bedeli: 1.205,56 TL", "confidence": 81,
                    "low_confidence": True, "region": [.2, .3, .1, .02], "page": 2, "line": 3}
        expected_quote = "Servis bedeli: 1.205,50 TL"
        for second, expected in (("1.205,56 TL", original),
                                 ("1.205,50 TL", dict(original, amount="1205.50", quote=expected_quote,
                                                       confidence=86, low_confidence=False))):
            with self.subTest(second=second):
                lines = ["Başlık", "Bilgi", original["quote"]]
                row = dict(original)
                with patch.object(ocr, "read_region", side_effect=[{"text": "1.205,50 TL", "confidence": 86},
                                                                 {"text": second, "confidence": 92}]):
                    engine.refine_service_prices(b"png", lines, [row])
                self.assertEqual(row, expected)
                self.assertEqual(lines[2], expected["quote"])

    def test_missing_mismatch_and_stale_approval(self):
        wrong = copy.deepcopy(self.case)
        wrong["documents"][0]["sha256"] = "0" * 64
        wrong["differences"][0]["left"] = "statement"
        initial = engine.review(self.case, self.originals)
        report = engine.review(wrong, self.originals)
        self.assertFalse(report["annexes"][0]["available"])
        self.assertIsNone(report["differences"][0]["value"])
        with self.assertRaisesRegex(engine.InputError, "önizlemeyi"):
            engine.package(wrong, self.originals, initial["review_id"])
        report = engine.review(self.case, {})
        self.assertTrue(all(not row["available"] for row in report["annexes"]))
        self.assertTrue(report["chronology"])

    def test_invalid_input_and_unreadable_docs(self):
        bad = copy.deepcopy(self.case)
        bad["version"] = 6
        with self.assertRaisesRegex(engine.InputError, "sürümleri"):
            engine.normalize(bad)
        bad = copy.deepcopy(self.case)
        bad["findings"][1]["source"]["region"] = [0.9, 0.7, 0.4, 0.2]
        with self.assertRaisesRegex(engine.InputError, "bölgesi"):
            engine.normalize(bad)
        with self.assertRaises(engine.InputError):
            engine.scan("../ornek-fatura.pdf", b"%PDF-")
        self.assertIn("okunamadı", engine.scan("eski.txt", b"\xff")["warnings"][0])
        self.assertIn("okunamadı", engine.scan("bozuk.pdf", b"%PDF-1.4\n")["warnings"][0])
        bad = copy.deepcopy(self.case)
        bad["findings"][0]["source"]["page"] = 3
        report = engine.review(bad, self.originals)
        self.assertTrue(any("sayfa belgede yok" in item for item in report["warnings"]))
        alternate = copy.deepcopy(self.case)
        del alternate["findings"][0]["source"]["quote"]
        alternate["findings"][1]["event"] = "SATIŞ"
        sales = engine.review(alternate, self.originals)["chronology"][0]
        self.assertTrue(sales["conflict"])
        self.assertEqual(sales["findings"][0]["source"]["quote"], "Satis tarihi: 12.11.2026")

    def test_mcp_real_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for doc in self.case["documents"]:
                shutil.copyfile(EXAMPLES / doc["name"], root / doc["name"])
            scan_name = "ornek-taranmis.pdf"
            skewed_name, faint_name = "ornek-egik-tarama.png", "ornek-soluk-tarama.pdf"
            sideways_name, camera_name = "ornek-yan-tarama.png", "ornek-perspektif-tarama.pdf"
            manual_name = "ornek-elle-kose.pdf"
            curved_png, curved_pdf = "ornek-kivrimli-tarama.png", "ornek-kivrimli-tarama.pdf"
            traced_png, traced_pdf = "ornek-elle-satir.png", "ornek-elle-satir.pdf"
            combined = json.loads((EXAMPLES / "ornek-birlesik-v5.json").read_bytes())
            automatic = json.loads((EXAMPLES / "ornek-oto-kose-satir-v5.json").read_bytes())
            automatic_lines = json.loads((EXAMPLES / "ornek-elle-kose-oto-satir-v4.json").read_bytes())
            fully_automatic = {"version": 2, "title": "Otomatik köşe ve satır düzleştirmesi",
                               "documents": [{"id": suffix, "name": f"ornek-oto-kose-oto-satir.{suffix}",
                                              "type": "Servis fişi"} for suffix in ("png", "pdf")],
                               "findings": []}
            for name in (scan_name, skewed_name, faint_name, sideways_name, camera_name,
                         manual_name, curved_png, curved_pdf, traced_png, traced_pdf,
                         *(doc["name"] for doc in (combined["documents"] + automatic["documents"]
                                                    + automatic_lines["documents"] + fully_automatic["documents"]))):
                shutil.copyfile(EXAMPLES / name, root / name)
            with subprocess.Popen([sys.executable, "-B", str(ROOT / "mcp_server.py"), "--root", str(root)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                def request(method, params=None, number=None):
                    item = {"jsonrpc": "2.0", "method": method}
                    if params is not None:
                        item["params"] = params
                    if number is not None:
                        item["id"] = number
                    proc.stdin.write(json.dumps(item, ensure_ascii=False).encode() + b"\n")
                    proc.stdin.flush()
                    if number is not None:
                        reply = json.loads(proc.stdout.readline())
                        self.assertEqual(reply["id"], number)
                        return reply["result"]

                def call(name, args, number):
                    return request("tools/call", {"name": name, "arguments": args}, number)

                def content(result):
                    self.assertFalse(result.get("isError"), result)
                    return json.loads(result["content"][0]["text"])

                client = {"protocolVersion": "2025-11-25", "capabilities": {},
                          "clientInfo": {"name": "stdio-test", "version": "1"}}
                self.assertEqual(request("initialize", client, 1)["protocolVersion"], "2025-11-25")
                request("notifications/initialized")
                self.assertEqual(len(request("tools/list", {}, 2)["tools"]), 3)
                self.assertEqual(content(call("belge_tara", {"filename": "ornek-fatura.pdf"}, 3))["candidates"][0]["page"], 2)
                report = content(call("dosya_incele", {"case": self.case}, 4))
                self.assertEqual(report["review_id"], engine.review(self.case, self.originals)["review_id"])
                args = {"case": self.case, "review_id": report["review_id"], "filename": "out.zip"}
                self.assertTrue(call("paket_yaz", dict(args, confirmed=False), 5)["isError"])
                self.assertFalse((root / "out.zip").exists())
                self.assertEqual(content(call("paket_yaz", dict(args, confirmed=True), 6))["filename"], "out.zip")
                self.assertTrue(call("paket_yaz", dict(args, confirmed=True), 7)["isError"])
                image = content(call("belge_tara", {"filename": "ornek-siparis.png"}, 8))
                date = next(row for row in image["candidates"] if row.get("date") == "2026-11-13")
                self.assertEqual(date["method"], "ocr")
                self.assertFalse(date["low_confidence"])
                self.assertTrue(date["region"][2] > 0)
                scan = content(call("belge_tara", {"filename": scan_name}, 9))
                self.assertEqual(scan["ocr_pages"], [2])
                price = next(row for row in scan["candidates"] if row.get("amount") == "875.00")
                self.assertEqual((price["page"], price["method"]), (2, "ocr"))
                case = {"version": 2, "title": "OCR stdio", "documents": [
                    {"id": "scan", "type": "Servis fişi", "name": scan_name}],
                    "findings": [{"id": "price", "event": "Servis tutarı", "amount": price["amount"],
                                  "source": dict(kind="document", document="scan", **{
                                      k: price[k] for k in ("page", "line", "quote", "method", "region")})}]}
                marked = content(call("dosya_incele", {"case": case}, 10))
                source = marked["chronology"][0]["findings"][0]["source"]
                self.assertEqual(source["region"], price["region"])
                self.assertEqual(source["status"], "")
                args = {"case": case, "review_id": marked["review_id"], "confirmed": True, "filename": "ocr.zip"}
                self.assertEqual(content(call("paket_yaz", args, 11))["filename"], "ocr.zip")
                difficult = {"version": 3, "title": "Eğik ve soluk taramalar", "documents": [], "findings": []}
                for request_id, doc_id, name, initial in (
                    (12, "skewed", skewed_name, "2026-11-20"),
                    (13, "faint", faint_name, "2028-11-20"),
                ):
                    result = content(call("belge_tara", {"filename": name}, request_id))
                    comparison = result["ocr_comparisons"][0]
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertEqual(comparison["contrast"], doc_id == "faint")
                    self.assertEqual(comparison["deskew_degrees"], -5 if doc_id == "skewed" else 0)
                    raw = next(row for row in comparison["alternate_candidates"] if row.get("date") == initial)
                    improved = next(row for row in result["candidates"] if row.get("date") == "2026-11-20")
                    self.assertTrue(raw["low_confidence"])
                    self.assertGreater(improved["confidence"], raw["confidence"])
                    self.assertEqual(improved["low_confidence"], doc_id == "faint")
                    for before, after in zip(raw["region"], improved["region"]):
                        self.assertAlmostEqual(before, after, delta=.012)
                    candidate = raw if doc_id == "faint" else improved
                    difficult["documents"].append({"id": doc_id, "type": "Servis fişi", "name": name})
                    origin = {k: candidate[k] for k in ("page", "line", "quote", "method", "region") if k in candidate}
                    reading = {"field": "date", "value": initial, "quote": candidate["quote"],
                               "confidence": candidate["confidence"]}
                    finding = {"id": doc_id, "event": name, "date": initial,
                               "source": dict(origin, kind="document", document=doc_id, ocr=reading)}
                    difficult["findings"].append(finding)
                    if doc_id == "faint":
                        improved_source = {k: improved[k] for k in ("page", "line", "quote", "method", "region")}
                        improved_reading = dict(reading, value=improved["date"], quote=improved["quote"],
                                                confidence=improved["confidence"])
                        difficult["findings"].append({
                            "id": "improved", "event": "Kontrast ile okunan tarih", "date": improved["date"],
                            "source": dict(improved_source, kind="document", document=doc_id, ocr=improved_reading)})
                faint = difficult["findings"][1]
                self.assertEqual(faint["source"]["page"], 2)
                reviewed = content(call("dosya_incele", {"case": difficult}, 14))
                self.assertFalse(next(g["findings"][0]["source"]["ocr"]["corrected"]
                                      for g in reviewed["chronology"] if g["event"] == faint_name))
                faint["date"] = "2026-11-20"
                faint["source"]["quote"] = "Teslim tarihi: 20.11.2026"
                updated = content(call("dosya_incele", {"case": difficult}, 15))
                by_id = {r["id"]: r for group in updated["chronology"] for r in group["findings"]}
                corrected = by_id["faint"]
                self.assertEqual(corrected["date"], "2026-11-20")
                self.assertTrue(corrected["source"]["ocr"]["corrected"])
                self.assertFalse(by_id["skewed"]["source"]["ocr"]["corrected"])
                self.assertEqual(corrected["source"]["ocr"]["value"], "2028-11-20")
                self.assertEqual(corrected["source"]["region"], faint["source"]["region"])
                self.assertEqual(corrected["source"]["page"], 2)
                self.assertEqual(corrected["source"]["status"], "")
                self.assertEqual(by_id["improved"]["source"]["status"], "")
                self.assertEqual(by_id["improved"]["source"]["region"], improved["region"])
                self.assertEqual(by_id["improved"]["source"]["page"], 2)
                args = {"case": difficult, "review_id": reviewed["review_id"],
                        "confirmed": True, "filename": "correction.zip"}
                self.assertTrue(call("paket_yaz", args, 16)["isError"])
                args["review_id"] = updated["review_id"]
                self.assertEqual(content(call("paket_yaz", args, 17))["filename"], "correction.zip")
                geometry = {"version": 2, "title": "Yön ve perspektif", "documents": [], "findings": []}
                for number, key, name, expected_turn, expected_perspective in (
                    (18, "sideways", sideways_name, -90, False), (19, "camera", camera_name, 0, True),
                ):
                    scanned = content(call("belge_tara", {"filename": name}, number))
                    comparison = scanned["ocr_comparisons"][0]
                    self.assertEqual((comparison["rotation_degrees"], comparison["perspective"]),
                                     (expected_turn, expected_perspective))
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertFalse(any("date" in row for row in comparison["alternate_candidates"]))
                    self.assertEqual([r["amount"] for r in comparison["alternate_candidates"]],
                                     ["1275.00"] if expected_perspective else [])
                    chosen = next(row for row in scanned["candidates"] if row.get("date") == "2026-11-24")
                    self.assertGreaterEqual(chosen["confidence"], 85)
                    x, y, width, height = chosen["region"]
                    if expected_perspective:
                        self.assertEqual(comparison["page"], 2)
                        self.assertEqual(chosen["page"], 2)
                        self.assertTrue(.39 < x < .43 and .24 < y < .28 and .10 < width)
                    else:
                        self.assertTrue(.29 < x < .34 and .40 < y < .46 and width < .05 and height > .18)
                    geometry["documents"].append({"id": key, "type": "Servis fişi", "name": name})
                    locator = {field: chosen[field] for field in ("page", "line", "quote", "method", "region")
                               if field in chosen}
                    geometry["findings"].append({"id": key, "event": name, "date": chosen["date"],
                                                 "source": dict(locator, kind="document", document=key)})
                rendered = content(call("dosya_incele", {"case": geometry}, 20))
                checked = {row["id"]: row["source"] for group in rendered["chronology"] for row in group["findings"]}
                self.assertEqual(checked["camera"]["status"], "")
                for row in geometry["findings"]:
                    self.assertEqual(checked[row["id"]]["region"], row["source"]["region"])
                args = {"case": geometry, "review_id": rendered["review_id"], "confirmed": True,
                        "filename": "geometry.zip"}
                self.assertEqual(content(call("paket_yaz", args, 21))["filename"], "geometry.zip")
                corners = [[x / 900, y / 865] for x, y in ((255, 64), (614, 155), (845, 814), (54, 717))]
                manual = [{"page": 2, "corners": corners}]
                auto = content(call("belge_tara", {"filename": manual_name}, 22))
                self.assertFalse(any(row["perspective"] for row in auto["ocr_comparisons"]))
                self.assertFalse(any("date" in row for row in auto["candidates"]))
                swapped = [{"page": 2, "corners": [corners[i] for i in (0, 2, 1, 3)]}]
                self.assertTrue(call("belge_tara", {"filename": manual_name, "manual_perspective": swapped},
                                     23)["isError"])
                missing = [{"page": 3, "corners": corners}]
                self.assertTrue(call("belge_tara", {"filename": manual_name, "manual_perspective": missing},
                                     24)["isError"])
                scanned = content(call("belge_tara", {"filename": manual_name, "manual_perspective": manual}, 25))
                comparison = scanned["ocr_comparisons"][0]
                self.assertEqual((comparison["perspective_source"], comparison["page"]), ("manual", 2))
                self.assertEqual(scanned["manual_perspective"], manual)
                candidate = next(row for row in scanned["candidates"] if row.get("date") == "2026-11-25")
                x, y, w, h = candidate["region"]
                self.assertTrue(.41 < x < .44 and .22 < y < .26 and .09 < w < .13 and .03 < h < .06)
                locator = {field: candidate[field] for field in ("page", "line", "quote", "method", "region")}
                dossier = {"version": 4, "title": "Elle köşe seçimi", "documents": [
                    {"id": "manual", "name": manual_name, "type": "Servis fişi", "manual_perspective": manual}],
                    "findings": [{"id": "date", "event": "Teslim", "date": candidate["date"],
                                  "source": dict(locator, document="manual", kind="document")}]}
                reviewed = content(call("dosya_incele", {"case": dossier}, 26))
                source = reviewed["chronology"][0]["findings"][0]["source"]
                self.assertEqual(source["status"], "")
                self.assertEqual(source["region"], candidate["region"])
                args = {"case": dossier, "review_id": reviewed["review_id"], "confirmed": True,
                        "filename": "manual.zip"}
                self.assertEqual(content(call("paket_yaz", args, 27))["filename"], "manual.zip")
                curved = {"version": 2, "title": "Kıvrım düzleştirmesi", "documents": [], "findings": []}
                for number, key, name, raw_score in (
                    (28, "curved-png", curved_png, 32), (29, "curved-pdf", curved_pdf, 79),
                ):
                    result = content(call("belge_tara", {"filename": name}, number))
                    comparison = result["ocr_comparisons"][0]
                    self.assertTrue(comparison["dewarp"])
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertEqual(comparison["dewarp_fraction"] > 0, key == "curved-png")
                    self.assertEqual(comparison["page"], 2 if key == "curved-pdf" else None)
                    self.assertFalse(any("date" in row for row in comparison["alternate_candidates"]))
                    raw_amount = next(row for row in comparison["alternate_candidates"] if "amount" in row)
                    improved = next(row for row in result["candidates"] if row.get("amount") == "1450.00")
                    self.assertEqual((raw_amount["amount"], raw_amount["confidence"]), ("1450.00", raw_score))
                    self.assertGreater(improved["confidence"], raw_score)
                    chosen = next(row for row in result["candidates"] if row.get("date") == "2026-11-27")
                    x, y, width, height = chosen["region"]
                    self.assertTrue(.71 < x < .74 and .33 < y < .38 and .12 < width < .15 and height > .04)
                    curved["documents"].append({"id": key, "type": "Servis fişi", "name": name})
                    locator = {field: chosen[field] for field in ("page", "line", "quote", "method", "region")
                               if field in chosen}
                    curved["findings"].append({"id": key, "event": name, "date": chosen["date"],
                                               "source": dict(locator, kind="document", document=key)})
                rendered = content(call("dosya_incele", {"case": curved}, 30))
                sources = {row["id"]: row["source"] for group in rendered["chronology"] for row in group["findings"]}
                for row in curved["findings"]:
                    self.assertEqual(sources[row["id"]]["status"], "")
                    self.assertEqual(sources[row["id"]]["region"], row["source"]["region"])
                args = {"case": curved, "review_id": rendered["review_id"], "confirmed": True, "filename": "curved.zip"}
                self.assertEqual(content(call("paket_yaz", args, 31))["filename"], "curved.zip")
                xs = (.06, .20, .35, .50, .65, .80, .94)
                offsets = ((.027, -.047, .040, 0, .045, -.054, .025),
                           (-.046, .045, -.046, 0, -.04, .053, -.043),
                           (.034, -.050, .045, 0, .050, -.047, .031))
                traced = {"version": 5, "title": "Elle düzleştirilen satırlar", "documents": [], "findings": []}
                for number, key, name, sign in ((32, "trace-png", traced_png, 1), (34, "trace-pdf", traced_pdf, -1)):
                    baseline = content(call("belge_tara", {"filename": name}, number))
                    self.assertFalse(baseline["candidates"])
                    lines = [[[x, round(row + sign * offset, 4)] for x, offset in zip(xs, shifts)]
                             for row, shifts in zip((.26, .51, .77), offsets)]
                    page = 1 if sign == 1 else 2
                    trace_profile = [{"page": page, "lines": lines}]
                    result = content(call("belge_tara", {"filename": name, "manual_dewarp": trace_profile}, number + 1))
                    self.assertEqual(result["manual_dewarp"], trace_profile)
                    comparison = result["ocr_comparisons"][0]
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertEqual(comparison["dewarp_source"], "manual")
                    self.assertEqual(comparison["page"], None if sign == 1 else 2)
                    self.assertTrue(any(row.get("amount") == "1825.00" for row in result["candidates"]))
                    chosen = next(row for row in result["candidates"] if row.get("date") == "2026-11-28")
                    x, y, width, height = chosen["region"]
                    self.assertTrue(.66 < x < .70 and .16 < y < .23 and .12 < width < .17 and height > .08)
                    traced["documents"].append({"id": key, "type": "Servis fişi", "name": name,
                                                "manual_dewarp": trace_profile})
                    locator = {field: chosen[field] for field in ("page", "line", "quote", "method", "region")
                               if field in chosen}
                    traced["findings"].append({"id": key, "event": name, "date": chosen["date"],
                                               "source": dict(locator, kind="document", document=key)})
                crossed = [{"page": 2, "lines": [lines[1], lines[0]]}]
                self.assertTrue(call("belge_tara", {"filename": traced_pdf, "manual_dewarp": crossed}, 36)["isError"])
                rendered = content(call("dosya_incele", {"case": traced}, 37))
                sources = {row["id"]: row["source"] for group in rendered["chronology"] for row in group["findings"]}
                for row in traced["findings"]:
                    self.assertEqual(sources[row["id"]]["status"], "")
                    self.assertEqual(sources[row["id"]]["region"], row["source"]["region"])
                args = {"case": traced, "review_id": rendered["review_id"], "confirmed": True, "filename": "traces.zip"}
                self.assertEqual(content(call("paket_yaz", args, 38))["filename"], "traces.zip")
                combined["findings"] = []
                for number, doc in enumerate(combined["documents"], 39):
                    settings = {key: doc[key] for key in ("manual_perspective", "manual_dewarp")}
                    input_args = dict(settings, filename=doc["name"])
                    result = content(call("belge_tara", input_args, number))
                    comparison = result["ocr_comparisons"][0]
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertTrue(comparison["perspective"] and comparison["dewarp"])
                    self.assertEqual((comparison["perspective_source"], comparison["dewarp_source"]),
                                     ("manual", "manual"))
                    self.assertTrue(any(row.get("amount") == "1825.00" for row in result["candidates"]))
                    chosen = next(row for row in result["candidates"] if row.get("date") == "2026-11-28")
                    x, y, width, height = chosen["region"]
                    self.assertTrue(.55 < x < .62 and .22 < y < .28 and .06 < width < .10 and height > .03)
                    locator = {key: chosen[key] for key in ("page", "line", "quote", "method", "region")
                               if key in chosen}
                    combined["findings"].append({"id": doc["id"], "event": doc["name"], "date": chosen["date"],
                                                 "source": dict(locator, kind="document", document=doc["id"])})
                rejected = copy.deepcopy(input_args)
                rejected["manual_dewarp"][0]["lines"][0][0] = [0, 0]
                error = call("belge_tara", rejected, 41)
                self.assertTrue(error["isError"])
                self.assertIn("dört köşenin içinde", error["content"][0]["text"])
                rendered = content(call("dosya_incele", {"case": combined}, 42))
                located = {row["id"]: row["source"] for group in rendered["chronology"] for row in group["findings"]}
                self.assertEqual(located["sample-pdf"]["page"], 2)
                for row in combined["findings"]:
                    self.assertEqual(located[row["id"]]["status"], "")
                    self.assertEqual(located[row["id"]]["region"], row["source"]["region"])
                args = {"case": combined, "review_id": rendered["review_id"], "confirmed": True,
                        "filename": "combined.zip"}
                self.assertEqual(content(call("paket_yaz", args, 43))["filename"], "combined.zip")
                automatic["findings"] = []
                for number, doc in enumerate(automatic["documents"], 44):
                    request_args = {"filename": doc["name"], "manual_dewarp": doc["manual_dewarp"]}
                    result = content(call("belge_tara", request_args, number))
                    self.assertEqual(result["manual_perspective"], [])
                    comparison = result["ocr_comparisons"][0]
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertTrue(comparison["perspective"] and comparison["dewarp"])
                    self.assertEqual((comparison["perspective_source"], comparison["dewarp_source"]),
                                     ("automatic", "manual"))
                    self.assertTrue(any(row.get("amount") == "1825.00" for row in result["candidates"]))
                    chosen = next(row for row in result["candidates"] if row.get("date") == "2026-11-28")
                    x, y, width, height = chosen["region"]
                    self.assertTrue(.55 < x < .63 and .22 < y < .28 and .06 < width < .10 and height > .03)
                    locator = {key: chosen[key] for key in ("page", "line", "quote", "method", "region")
                               if key in chosen}
                    automatic["findings"].append({"id": doc["id"], "event": doc["name"], "date": chosen["date"],
                                                  "source": dict(locator, kind="document", document=doc["id"])})
                reviewed = content(call("dosya_incele", {"case": automatic}, 46))
                located = {row["id"]: row["source"] for group in reviewed["chronology"] for row in group["findings"]}
                self.assertEqual(located["sample-pdf"]["page"], 2)
                for row in automatic["findings"]:
                    self.assertEqual(located[row["id"]]["status"], "")
                    self.assertEqual(located[row["id"]]["region"], row["source"]["region"])
                args = {"case": automatic, "review_id": reviewed["review_id"], "confirmed": True,
                        "filename": "automatic.zip"}
                self.assertEqual(content(call("paket_yaz", args, 47))["filename"], "automatic.zip")
                automatic_lines["findings"] = []
                for number, doc in enumerate(automatic_lines["documents"], 48):
                    request_args = {"filename": doc["name"], "manual_perspective": doc["manual_perspective"]}
                    result = content(call("belge_tara", request_args, number))
                    self.assertEqual(result["manual_dewarp"], [])
                    comparison = result["ocr_comparisons"][0]
                    self.assertEqual(comparison["preferred"], "processed")
                    self.assertTrue(comparison["perspective"] and comparison["dewarp"])
                    self.assertEqual((comparison["perspective_source"], comparison["dewarp_source"]),
                                     ("manual", "automatic"))
                    self.assertFalse(any("date" in item for item in comparison["alternate_candidates"]))
                    self.assertTrue(any(item.get("amount") == "1450.00" for item in result["candidates"]))
                    chosen = next(item for item in result["candidates"] if item.get("date") == "2026-11-27")
                    x, y, width, height = chosen["region"]
                    self.assertTrue(.59 < x < .66 and .29 < y < .39 and .06 < width < .11 and height > .015)
                    locator = {key: chosen[key] for key in ("page", "line", "quote", "method", "region")
                               if key in chosen}
                    automatic_lines["findings"].append(
                        {"id": doc["id"], "event": doc["name"], "date": chosen["date"],
                         "source": dict(locator, kind="document", document=doc["id"])})
                reviewed = content(call("dosya_incele", {"case": automatic_lines}, 50))
                located = {row["id"]: row["source"] for group in reviewed["chronology"] for row in group["findings"]}
                self.assertEqual(located["sample-pdf"]["page"], 2)
                for row in automatic_lines["findings"]:
                    self.assertEqual(located[row["id"]]["status"], "")
                    self.assertEqual(located[row["id"]]["region"], row["source"]["region"])
                args = {"case": automatic_lines, "review_id": reviewed["review_id"], "confirmed": True,
                        "filename": "automatic-lines.zip"}
                self.assertEqual(content(call("paket_yaz", args, 51))["filename"], "automatic-lines.zip")
                for number, (doc, page, date_center, amount_center) in enumerate(zip(
                        fully_automatic["documents"], (None, 2), ((.655, .346), (.674, .375)),
                        ((.675, .402), (.692, .432))), 52):
                    result = content(call("belge_tara", {"filename": doc["name"]}, number))
                    self.assertEqual((result["manual_perspective"], result["manual_dewarp"]), ([], []))
                    comparison, = result["ocr_comparisons"]
                    self.assertEqual((comparison["page"], comparison["preferred"]), (page, "processed"))
                    self.assertEqual((comparison["perspective_source"], comparison["dewarp_source"]),
                                     ("automatic", "automatic"))
                    self.assertTrue(comparison["perspective"] and comparison["dewarp"])
                    self.assertEqual(comparison["alternate_candidates"], [])
                    for field, value, center in (("date", "2026-11-27", date_center),
                                                 ("amount", "1450.00", amount_center)):
                        automatic_candidate = next(item for item in result["candidates"] if item.get(field) == value)
                        self.assertEqual(automatic_candidate.get("page"), page)
                        self.assertEqual(automatic_candidate["low_confidence"], field == "amount")
                        left, top, width, height = automatic_candidate["region"]
                        self.assertTrue(left < center[0] < left + width < .75)
                        self.assertTrue(top < center[1] < top + height and width < .11 and height < .065)
                        locator = {key: automatic_candidate[key]
                                   for key in ("page", "line", "quote", "method", "region")
                                   if key in automatic_candidate}
                        fully_automatic["findings"].append(
                            {"id": doc["id"] + "-" + field, "event": doc["name"] + " " + field, field: value,
                             "source": dict(locator, kind="document", document=doc["id"])})
                reviewed = content(call("dosya_incele", {"case": fully_automatic}, 54))
                located = {row["id"]: row["source"] for group in reviewed["chronology"] for row in group["findings"]}
                self.assertEqual(located["pdf-date"]["page"], 2)
                for row in fully_automatic["findings"]:
                    self.assertEqual(located[row["id"]]["status"], "")
                    self.assertEqual(located[row["id"]]["region"], row["source"]["region"])
                args = {"case": fully_automatic, "review_id": reviewed["review_id"], "confirmed": True,
                        "filename": "fully-automatic.zip"}
                self.assertEqual(content(call("paket_yaz", args, 55))["filename"], "fully-automatic.zip")
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=5), 0)
                self.assertEqual(proc.stderr.read(), b"")
            with zipfile.ZipFile(root / "out.zip") as archive:
                pdf = archive.read("ekler/Ek-01-ornek-fatura.pdf")
                self.assertEqual(hashlib.sha256(pdf).hexdigest(), self.case["documents"][0]["sha256"])
            with zipfile.ZipFile(root / "fully-automatic.zip") as archive:
                for index, doc in enumerate(fully_automatic["documents"], 1):
                    self.assertEqual(archive.read(f"ekler/Ek-{index:02}-{doc['name']}"),
                                     (EXAMPLES / doc["name"]).read_bytes())
                self.assertIn("ekler/Ek-02-ornek-oto-kose-oto-satir.pdf#page=2", archive.read("kronoloji.html").decode())
            with zipfile.ZipFile(root / "ocr.zip") as archive:
                self.assertIn("dosya-v2.json", archive.namelist())
                self.assertEqual(archive.read(f"ekler/Ek-01-{scan_name}"), (EXAMPLES / scan_name).read_bytes())
                self.assertIn("gorunumler/Ek-01-sayfa-2.png", archive.namelist())
                self.assertIn(f"ekler/Ek-01-{scan_name}#page=2", archive.read("kronoloji.html").decode())
            with zipfile.ZipFile(root / "correction.zip") as archive:
                self.assertIn("dosya-v3.json", archive.namelist())
                self.assertEqual(archive.read(f"ekler/Ek-02-{faint_name}"), (EXAMPLES / faint_name).read_bytes())
                self.assertIn("gorunumler/Ek-02-sayfa-2.png", archive.namelist())
                self.assertIn("Düşük güven · Elle düzeltildi", archive.read("kronoloji.html").decode())
            with zipfile.ZipFile(root / "geometry.zip") as archive:
                self.assertEqual(archive.read(f"ekler/Ek-01-{sideways_name}"), (EXAMPLES / sideways_name).read_bytes())
                self.assertEqual(archive.read(f"ekler/Ek-02-{camera_name}"), (EXAMPLES / camera_name).read_bytes())
                self.assertIn(f"ekler/Ek-02-{camera_name}#page=2", archive.read("kronoloji.html").decode())
                self.assertIn("gorunumler/Ek-02-sayfa-2.png", archive.namelist())
            with zipfile.ZipFile(root / "manual.zip") as archive:
                self.assertEqual(archive.read(f"ekler/Ek-01-{manual_name}"), (EXAMPLES / manual_name).read_bytes())
                self.assertIn("gorunumler/Ek-01-sayfa-2.png", archive.namelist())
                stored = json.loads(archive.read("dosya-v4.json"))
                self.assertEqual(stored["documents"][0]["manual_perspective"], manual)
                self.assertEqual(stored["findings"][0]["source"]["region"], candidate["region"])
            with zipfile.ZipFile(root / "curved.zip") as archive:
                self.assertEqual(archive.read(f"ekler/Ek-01-{curved_png}"), (EXAMPLES / curved_png).read_bytes())
                self.assertEqual(archive.read(f"ekler/Ek-02-{curved_pdf}"), (EXAMPLES / curved_pdf).read_bytes())
                self.assertIn(f"ekler/Ek-02-{curved_pdf}#page=2", archive.read("kronoloji.html").decode())
            with zipfile.ZipFile(root / "traces.zip") as archive:
                self.assertEqual(archive.read(f"ekler/Ek-01-{traced_png}"), (EXAMPLES / traced_png).read_bytes())
                self.assertEqual(archive.read(f"ekler/Ek-02-{traced_pdf}"), (EXAMPLES / traced_pdf).read_bytes())
                self.assertIn(f"ekler/Ek-02-{traced_pdf}#page=2", archive.read("kronoloji.html").decode())
                self.assertEqual(json.loads(archive.read("dosya-v5.json"))["documents"][1]["manual_dewarp"], trace_profile)
            with zipfile.ZipFile(root / "combined.zip") as archive:
                for index, doc in enumerate(combined["documents"], 1):
                    name = doc["name"]
                    self.assertEqual(archive.read(f"ekler/Ek-{index:02d}-{name}"), (EXAMPLES / name).read_bytes())
                self.assertIn("ekler/Ek-02-ornek-birlesik-tarama.pdf#page=2", archive.read("kronoloji.html").decode())
                stored = json.loads(archive.read("dosya-v5.json"))
                for doc, expected in zip(stored["documents"], combined["documents"]):
                    for field in ("manual_perspective", "manual_dewarp"):
                        self.assertEqual(doc[field], expected[field])
            with zipfile.ZipFile(root / "automatic.zip") as archive:
                for index, doc in enumerate(automatic["documents"], 1):
                    name = doc["name"]
                    self.assertEqual(archive.read(f"ekler/Ek-{index:02d}-{name}"), (EXAMPLES / name).read_bytes())
                self.assertIn("ekler/Ek-02-ornek-oto-kose-satir.pdf#page=2", archive.read("kronoloji.html").decode())
                stored = json.loads(archive.read("dosya-v5.json"))
                for doc, expected in zip(stored["documents"], automatic["documents"]):
                    self.assertNotIn("manual_perspective", doc)
                    self.assertEqual(doc["manual_dewarp"], expected["manual_dewarp"])
            with zipfile.ZipFile(root / "automatic-lines.zip") as archive:
                for index, doc in enumerate(automatic_lines["documents"], 1):
                    name = doc["name"]
                    self.assertEqual(archive.read(f"ekler/Ek-{index:02d}-{name}"), (EXAMPLES / name).read_bytes())
                self.assertIn("ekler/Ek-02-ornek-elle-kose-oto-satir.pdf#page=2", archive.read("kronoloji.html").decode())
                stored = json.loads(archive.read("dosya-v4.json"))
                for doc, expected in zip(stored["documents"], automatic_lines["documents"]):
                    self.assertNotIn("manual_dewarp", doc)
                    self.assertEqual(doc["manual_perspective"], expected["manual_perspective"])

    def test_ocr_image_coordinates_and_mixed_pdf(self):
        image_date = next(row for row in self.originals["order"]["info"]["candidates"]
                          if row.get("date") == "2026-11-13")
        self.assertEqual(image_date["method"], "ocr")
        self.assertTrue(0.27 < image_date["region"][0] < 0.30)
        self.assertTrue(0.49 < image_date["region"][1] < 0.59)
        with Image.open(EXAMPLES / "ornek-siparis.png") as image:
            exif = image.getexif()
            exif[274] = 6
            encoded = io.BytesIO()
            image.transpose(Image.Transpose.ROTATE_90).save(encoded, format="JPEG", exif=exif)
        jpeg = engine.scan("sentetik.jpg", encoded.getvalue())
        jpeg_date = next(row for row in jpeg["candidates"] if row.get("date") == "2026-11-13")
        for png_coordinate, jpeg_coordinate in zip(image_date["region"], jpeg_date["region"]):
            self.assertAlmostEqual(png_coordinate, jpeg_coordinate, delta=0.02)
        pdf = EXAMPLES / "ornek-taranmis.pdf"
        self.assertFalse(PdfReader(pdf).pages[1].extract_text().strip())
        observations = engine.scan(pdf.name, pdf.read_bytes())
        self.assertEqual(observations["ocr_pages"], [2])
        dates = {row["date"]: row for row in observations["candidates"] if "date" in row}
        self.assertNotIn("method", dates["2026-11-21"])
        scanned = dates["2026-11-20"]
        self.assertEqual(scanned["method"], "ocr")
        self.assertTrue(0.32 < scanned["region"][0] < 0.34)
        self.assertTrue(0.28 < scanned["region"][1] < 0.30)

    def test_deskew_inverse_maps_off_center_marks(self):
        source = Image.new("L", (113, 71))
        ImageDraw.Draw(source).rectangle((13, 46, 28, 57), fill=255)
        for angle in (-7, 5):
            with self.subTest(angle=angle):
                rotated = source.rotate(angle, Image.Resampling.BICUBIC, expand=True)
                bounds = rotated.point(lambda value: 255 if value > 127 else 0).getbbox()
                left, top, right, bottom = map_box(bounds, rotation_map(rotated.size, source.size, angle))
                self.assertAlmostEqual((left + right) / 2, 21, delta=.6)
                self.assertAlmostEqual((top + bottom) / 2, 52, delta=.6)
                self.assertTrue(left <= 13 and top <= 46 and right >= 29 and bottom >= 58)

    def test_projective_map_preserves_ordered_corners_after_turn(self):
        corners = [(120, 40), (460, 88), (525, 618), (50, 560)]
        size = (410, 520)
        perspective = projective_map(perspective_coefficients(corners, size))
        for mapped, expected in zip([(0, 0), (410, 0), (410, 520), (0, 520)], corners):
            for actual, original in zip(perspective(*mapped), expected):
                self.assertAlmostEqual(actual, original)
        point_map = chain_inverse((perspective, rotation_map((520, 410), size, 90)))
        for actual, expected in zip(point_map(0, 410), corners[0]):
            self.assertAlmostEqual(actual, expected)

    def test_curved_source_box_includes_the_middle_of_an_edge(self):
        def restore(x, y):
            return x, y + (x - 50) ** 2 / 50

        self.assertEqual(map_box((10, 20, 90, 38), restore), (10, 20, 90, 70))

    def test_manual_dewarp_aligns_distinct_rows_without_losing_source_extrema(self):
        image = Image.new("L", (100, 100), 255)
        traces = [[[.1, .14], [.33, .36], [.5, .24], [.9, .23]],
                  [[.1, .64], [.33, .56], [.5, .61], [.9, .69]]]
        _, restore = manual_flatten(image, traces, 255)
        self.assertEqual(restore(33, 24), (33, 36))
        self.assertAlmostEqual(restore(33, 61)[1], 56)
        self.assertAlmostEqual(map_box((10, 23, 90, 24), restore)[3], 36)

    def test_rectified_traces_round_trip_to_the_original_camera_coordinates(self):
        corners = [[.22, .06], [.76, .12], [.94, .92], [.08, .85]]
        camera = projective_map(perspective_coefficients(corners, (1, 1)))
        expected = [[(.1, .2), (.48, .31), (.9, .26)], [(.12, .61), (.49, .52), (.92, .66)]]
        original = [[camera(x, y) for x, y in line] for line in expected]
        for actual, line in zip(rectified_traces(corners, original), expected):
            for point, (x, y) in zip(actual, line):
                self.assertAlmostEqual(point[0], x)
                self.assertAlmostEqual(point[1], y)
        self.assertIsNone(rectified_traces(corners, [[(0, 0)]]))

    def test_automatic_perspective_falls_back_when_control_points_are_outside(self):
        path = EXAMPLES / "ornek-oto-kose-satir.png"
        with Image.open(path) as source:
            image = source.convert("L")
        self.assertIsNotNone(paper_corners(image))
        lines = [[[.02, .25], [.5, .27], [.92, .31]], [[.02, .61], [.5, .63], [.92, .64]]]
        _, point_map, perspective_source = ocr.traced_raster(image, None, lines)
        self.assertIsNone(perspective_source)
        self.assertAlmostEqual(point_map(0, round(image.height * .27))[1], image.height * .25)

    def test_opposite_and_upside_down_turns(self):
        with Image.open(EXAMPLES / "ornek-yan-tarama.png") as original:
            for rotation, expected in ((180, 90), (90, 180)):
                with self.subTest(rotation=rotation):
                    rotated = original.rotate(rotation, expand=True)
                    info = engine.scan("yon.png", ocr.png_bytes(rotated))
                    self.assertEqual(info["ocr_comparisons"][0]["rotation_degrees"], expected)
                    self.assertTrue(any(row.get("date") == "2026-11-24" for row in info["candidates"]))


if __name__ == "__main__":
    unittest.main()

