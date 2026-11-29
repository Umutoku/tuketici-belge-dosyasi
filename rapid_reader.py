"""Optional offline RapidOCR page reader."""

from functools import lru_cache
import os
from pathlib import Path

from ocr import OcrError


@lru_cache(maxsize=1)
def reader():
    configured = os.environ.get("TUKETICI_RAPIDOCR_MODEL")
    latin = (Path(configured).resolve() if configured
             else Path(__file__).with_name("latin_PP-OCRv5_rec_mobile.onnx"))
    if not latin.is_file():
        raise OcrError("Hibrit OCR için yerel RapidOCR modeli gerekli.")

    from onnxruntime import disable_telemetry_events
    import rapidocr
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    disable_telemetry_events()
    bundled = Path(rapidocr.__file__).parent / "models"
    models = {
        "Det.model_path": bundled / "PP-OCRv6_det_small.onnx",
        "Cls.model_path": bundled / "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "Rec.model_path": latin,
    }
    if any(not path.is_file() for path in models.values()):
        raise OcrError("Hibrit OCR için yerel RapidOCR model dosyaları gerekli.")
    return RapidOCR(params={
        **{key: str(path) for key, path in models.items()},
        "Rec.lang_type": LangRec.LATIN,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Rec.model_type": ModelType.MOBILE,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Global.log_level": "error",
    })


def bounds(points):
    xs, ys = zip(*points)
    return [float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))]


def words_from_line(text, confidence, box, characters):
    tokens = text.split()
    characters = [(char, score, polygon) for char, score, polygon in characters if not char.isspace()]
    if "".join(tokens) != "".join(char for char, _, _ in characters):
        return [{"text": text, "confidence": float(confidence) * 100, "box": bounds(box)}]
    words = []
    offset = 0
    for token in tokens:
        span = characters[offset:offset + len(token)]
        offset += len(token)
        words.append({"text": token, "confidence": min(float(score) for _, score, _ in span) * 100,
                      "box": bounds(point for _, _, polygon in span for point in polygon)})
    return words


def read_words(png, *, segmentation=None):
    try:
        result = reader()(png, use_cls=False, return_word_box=True, return_single_char_box=True)
    except OcrError:
        raise
    except ImportError as error:
        raise OcrError("Hibrit OCR için RapidOCR ve ONNX Runtime kurulumu gerekli.") from error
    except Exception as error:
        raise OcrError("Yerel RapidOCR okuması tamamlanamadı.") from error
    texts = result.txts or ()
    characters = result.word_results or ()
    if len(characters) != len(texts):
        characters = [()] * len(texts)
    boxes = result.boxes if result.boxes is not None else ()
    return [words_from_line(text.strip(), score, box, chars)
            for text, score, box, chars in zip(texts, result.scores or (), boxes, characters)
            if text.strip()]
