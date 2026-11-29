"""Tarayıcı arayüzünü yalnızca bu bilgisayarda sunar."""

import argparse
import json
import secrets
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import engine
import ocr

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
MANUAL_ROUTES = {"/perspective": "manual_perspective", "/dewarp": "manual_dewarp"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, data, media, status=200, attachment=None, sandbox=False):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        policy = ("default-src 'none'; sandbox" if sandbox else
                  "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self'; frame-src 'self'; connect-src 'self'; "
                  "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Security-Policy", policy)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, status=200):
        self.send(engine.json_bytes(obj), "application/json; charset=utf-8", status)

    def local(self):
        return self.headers.get("Host") == self.server.authority

    def do_GET(self):
        if not self.local():
            self.send_json({"error": "Yerel adresi kullanın."}, 403)
            return
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, media = ASSETS[path]
            data = (ROOT / "web" / name).read_bytes()
            if path == "/":
                data = data.replace(b"__LOCAL_TOKEN__", self.server.token.encode("ascii"))
                data = data.replace(b"__OCR_THRESHOLD__", str(ocr.LOW_CONFIDENCE).encode("ascii"))
            self.send(data, media)
            return
        prefix = f"/source/{self.server.token}/"
        if path.startswith(prefix):
            item = self.server.originals.get(path[len(prefix):])
            if item:
                media = item["info"]["media"]
                self.send(item["data"], media + ("; charset=utf-8" if media == "text/plain" else ""),
                          sandbox=True)
                return
        prefix = f"/preview/{self.server.token}/"
        if path.startswith(prefix):
            doc_id, _, page = path[len(prefix):].partition("/")
            item = self.server.originals.get(doc_id)
            if item and item["info"]["media"] == "application/pdf" and page.isascii() and page.isdecimal() and len(page) <= 6:
                try:
                    png, _ = ocr.pdf_page(item["data"], int(page))
                except ocr.RasterError as error:
                    self.send_json({"error": str(error)}, 422)
                else:
                    self.send(png, "image/png", sandbox=True)
                return
        self.send_json({"error": "Bulunamadı."}, 404)

    def do_POST(self):
        if (not self.local() or self.headers.get("Origin") != "http://" + self.server.authority
                or not secrets.compare_digest(self.headers.get("X-Local-Token", ""), self.server.token)):
            self.send_json({"error": "İstek yerel uygulamadan gelmedi."}, 403)
            return
        try:
            self.handle_action()
        except (engine.InputError, ValueError, UnicodeError) as error:
            message = str(error) if isinstance(error, engine.InputError) else "İstek biçimi geçersiz."
            self.send_json({"error": message}, 400)

    def handle_action(self):
        url = urlsplit(self.path)
        size = int(self.headers.get("Content-Length", "0"))
        limit = engine.LIMIT if url.path == "/upload" else 2 * 1024 * 1024
        engine.require(0 <= size <= limit, "Dosya veya JSON boyutu sınırı aşıyor.")
        self.connection.settimeout(30)
        data = self.rfile.read(size)
        if url.path == "/upload":
            params = parse_qs(url.query)
            doc_id = engine.key(params.get("id", [""])[0])
            name = params.get("name", [""])[0]
            engine.require(doc_id in self.server.originals or len(self.server.originals) < engine.MAX_DOCUMENTS,
                           "En fazla 20 özgün dosya eklenebilir.")
            expected = params.get("sha256", [""])[0]
            engine.require(not expected or expected == sha256(data).hexdigest(), "Özgün dosyanın SHA-256 özeti eşleşmedi.")
            perspective = json.loads(self.headers.get("X-Manual-Perspective", "[]"))
            dewarp = json.loads(self.headers.get("X-Manual-Dewarp", "[]"))
            info = engine.scan(name, data, perspective, dewarp)
            self.server.originals[doc_id] = {"info": info, "data": data}
            self.send_json(engine.scan_result(info))
            return
        body = json.loads(data)
        if url.path in MANUAL_ROUTES:
            setting = MANUAL_ROUTES[url.path]
            body = engine.fields(body, ("id", setting), ("id", setting))
            doc_id = engine.key(body["id"])
            original = self.server.originals.get(doc_id)
            engine.require(original is not None, "Özgün dosya eklenmeli.")
            options = {key: original["info"].get(key, []) for key in MANUAL_ROUTES.values()}
            options[setting] = body[setting]
            info = engine.scan(original["info"]["name"], original["data"], **options)
            self.server.originals[doc_id] = {"info": info, "data": original["data"]}
            self.send_json(engine.scan_result(info))
        elif url.path == "/remove":
            self.server.originals.pop(engine.key(body), None)
            self.send_json({})
        elif url.path == "/reset":
            self.server.originals.clear()
            self.send_json({})
        elif url.path == "/review":
            self.send_json(engine.review(body, self.server.originals))
        elif url.path == "/validate":
            self.send_json(engine.normalize(body))
        elif url.path == "/package":
            body = engine.fields(body, ("case", "approval"), ("case", "approval"))
            result = engine.package(body["case"], self.server.originals, body["approval"])
            self.send(result, "application/zip", attachment="tuketici-belge-dosyasi.zip")
        else:
            self.send_json({"error": "Bulunamadı."}, 404)


def serve(port):
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.authority = f"127.0.0.1:{server.server_port}"
        server.token = secrets.token_hex(24)
        server.originals = {}
        print(f"Tarayıcıda açın  http://{server.authority}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="Yerel port. Varsayılan olarak otomatik seçilir.")
    serve(parser.parse_args().port)
