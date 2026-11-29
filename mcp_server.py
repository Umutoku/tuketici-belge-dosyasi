"""Tüketici belge dosyası için model gerektirmeyen stdio MCP sunucusu."""

import argparse
import json
import sys
from pathlib import Path

import engine

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
IDENTITY = {"name": "tuketici-belge-dosyasi", "version": "0.14.1"}
CASE = {"type": "object", "description": "Sürüm 1–5 dosya JSON nesnesi. Satır kontrol noktaları sürüm 5 kullanır."}
STRING = {"type": "string"}
POINT = {"type": "array", "minItems": 2, "maxItems": 2,
         "items": {"type": "number", "minimum": 0, "maximum": 1}}
MANUAL_PERSPECTIVE = {"type": "array", "maxItems": 12, "items": {
    "type": "object", "required": ["page", "corners"], "additionalProperties": False,
    "properties": {"page": {"type": "integer", "minimum": 1, "maximum": 100},
                   "corners": {"type": "array", "minItems": 4, "maxItems": 4, "items": POINT,
                               "description": "Sol üst, sağ üst, sağ alt, sol alt sırasıyla x/y."}}}}
MANUAL_DEWARP = {"type": "array", "maxItems": 12, "items": {
    "type": "object", "required": ["page", "lines"], "additionalProperties": False,
    "properties": {"page": {"type": "integer", "minimum": 1, "maximum": 100},
                   "lines": {"type": "array", "minItems": 2, "maxItems": 6,
                             "items": {"type": "array", "minItems": 3, "maxItems": 10, "items": POINT},
                             "description": "Üstten alta sıralı satırlar. Her satırda soldan sağa özgün x/y."}}}}


def tool(name, description, properties, required, read_only=True):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False,
                            "openWorldHint": False}}


TOOLS = [
    tool("belge_tara", "Tarih ve tutar adaylarını özgün belge konumlarıyla verir. Köşe ve satır noktaları verilmezse otomatik perspektif ve satır düzleştirmesini aynı sayfada birlikte dener.",
         {"filename": STRING, "manual_perspective": MANUAL_PERSPECTIVE, "manual_dewarp": MANUAL_DEWARP}, ["filename"]),
    tool("dosya_incele", "Olayları, dayanakları, tarih çelişkilerini ve numaralı ekleri göster.",
         {"case": CASE}, ["case"]),
    tool("paket_yaz", "Kullanıcı ZIP'i açıkça onayladığında çalıştır. Güncel inceleme kimliği gerekir.",
         {"case": CASE, "review_id": STRING, "confirmed": {"type": "boolean", "const": True},
          "filename": STRING}, ["case", "review_id", "confirmed", "filename"], False),
]


def read_document(root, name, perspective=None, dewarp=None):
    path = (root / engine.filename(name)).resolve()
    engine.require(path.parent == root, "Dosya belirtilen yerel dizinde olmalı.")
    try:
        with path.open("rb") as stream:
            data = stream.read(engine.LIMIT + 1)
    except OSError:
        raise engine.InputError("Özgün dosya açılamadı.") from None
    return {"info": engine.scan(name, data, perspective, dewarp), "data": data}


def call(root, params):
    params = engine.fields(params, ("name", "arguments", "_meta"), ("name",))
    definition = next((item for item in TOOLS if item["name"] == params["name"]), None)
    engine.require(definition is not None, "Bilinmeyen araç.")
    schema = definition["inputSchema"]
    args = engine.fields(params.get("arguments", {}), schema["properties"], schema["required"])
    if params["name"] == "belge_tara":
        original = read_document(root, args["filename"], args.get("manual_perspective"), args.get("manual_dewarp"))
        return engine.scan_result(original["info"])
    case = engine.normalize(args["case"])
    originals = {}
    for doc in case["documents"]:
        if (root / doc["name"]).is_file():
            originals[doc["id"]] = read_document(root, doc["name"], doc.get("manual_perspective"),
                                                 doc.get("manual_dewarp"))
    if params["name"] == "dosya_incele":
        return engine.review(case, originals)
    engine.require(args["confirmed"] is True, "Kullanıcının açık onayı gerekiyor.")
    name = engine.string(args["filename"], "ZIP adı", 100)
    target = root / name
    engine.require(engine.KEY.fullmatch(name[:-4]) and name.endswith(".zip") and
                   not engine.windows_reserved(name), "ZIP adı harf, rakam, alt çizgi ve tire içerebilir.")
    result = engine.package(case, originals, args["review_id"])
    try:
        with target.open("xb") as stream:
            try:
                stream.write(result)
            except OSError:
                stream.close()
                target.unlink(missing_ok=True)
                raise
    except FileExistsError:
        raise engine.InputError("Bu ZIP adı kullanılıyor.") from None
    except OSError:
        raise engine.InputError("ZIP yazılamadı.") from None
    return {"filename": name, "bytes": len(result)}


def run(root):
    ready = False
    initialized = False
    for line in sys.stdin.buffer:
        response = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError):
            response["error"] = {"code": -32700, "message": "Parse error"}
        else:
            if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)):
                response["error"] = {"code": -32600, "message": "Invalid Request"}
            else:
                method, params = request["method"], request.get("params", {})
                if "id" not in request:
                    if method == "notifications/initialized" and initialized:
                        ready = True
                    continue
                response["id"] = request["id"]
                if not isinstance(params, dict):
                    response["error"] = {"code": -32602, "message": "Invalid params"}
                elif method == "initialize" and not initialized:
                    requested = params.get("protocolVersion")
                    initialized = True
                    response["result"] = {"protocolVersion": requested if requested in VERSIONS else VERSIONS[0],
                                          "capabilities": {"tools": {}}, "serverInfo": IDENTITY}
                elif method == "ping":
                    response["result"] = {}
                elif method == "tools/list" and ready:
                    response["result"] = {"tools": TOOLS}
                elif method == "tools/call" and ready:
                    try:
                        result = call(root, params)
                        response["result"] = {"content": [{"type": "text",
                                                           "text": engine.json_bytes(result).decode("utf-8")}]}
                    except engine.InputError as error:
                        response["result"] = {"isError": True,
                                              "content": [{"type": "text", "text": str(error)}]}
                else:
                    response["error"] = {"code": -32601, "message": "Method not found"}
        sys.stdout.buffer.write(engine.json_bytes(response).replace(b"\n", b"") + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Yalnızca bu dosyaya ait yerel dizin.")
    root = parser.parse_args().root.resolve()
    if not root.is_dir():
        parser.error("Yerel dizin bulunamadı.")
    run(root)
