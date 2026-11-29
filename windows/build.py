"""Build an offline Windows x64 ZIP using local, verified release inputs."""

import argparse
from email import message_from_bytes
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


APP = Path(__file__).resolve().parents[1]
PYTHON_SHA256 = "0ba1ee4bfcbdc3a559d27e2e9ce76d04a7839947a23f46375872c755c0d463b8"
NODE_SHA256 = "4a191082e9706866830379d577d2cc8a50c776fcd9436a8d061b063ed0d9a0e3"
LATIN_SHA256 = "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def verified(path, expected):
    if digest(path) != expected.lower():
        raise ValueError(f"SHA-256 eşleşmedi: {path.name}")


def install_dependencies(args, application, python):
    target = python / "packages"
    wheel_args = [part for folder in args.wheels for part in ("--find-links", str(folder))]
    subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
                    "--no-index", "--no-cache-dir", "--only-binary=:all:", "--no-compile",
                    "--target", str(target), *wheel_args, "-r", str(APP / "requirements.txt"),
                    "-r", str(APP / "requirements-hybrid.txt")], check=True)
    npm = shutil.which("npm.cmd")
    if npm is None:
        raise FileNotFoundError("Paket hazırlamak için npm.cmd gerekli.")
    subprocess.run([npm, "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                    "--cache", str(args.npm_cache)], cwd=application, check=True)


def write_inventory(stage, target, application):
    entries = []
    for metadata in sorted(target.glob("*.dist-info/METADATA")):
        data = message_from_bytes(metadata.read_bytes())
        entries.append({"name": data["Name"], "version": data["Version"], "ecosystem": "Python",
                        "license": data["License-Expression"] or next(
                            (item for item in data.get_all("Classifier", []) if item.startswith("License ::")),
                            data["License"]),
                        "metadata": metadata.relative_to(stage).as_posix()})
    packages = json.loads((application / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for location, package in sorted(packages.items()):
        if location:
            metadata = application / location / "package.json"
            installed = json.loads(metadata.read_text(encoding="utf-8"))
            if installed["version"] != package["version"]:
                raise ValueError(f"npm sürümü eşleşmedi: {location}")
            entries.append({"name": installed["name"], "version": installed["version"], "ecosystem": "npm",
                            "license": installed.get("license"), "metadata": metadata.relative_to(stage).as_posix()})
    (stage / "BAGIMLILIKLAR.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(args):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8:
        raise RuntimeError("Paket Windows x64 ve 64 bit Python 3.13 ile hazırlanmalı.")
    verified(args.python_zip, PYTHON_SHA256)
    verified(args.node_zip, NODE_SHA256)
    verified(args.model, LATIN_SHA256)
    if args.output.exists():
        raise FileExistsError(args.output)
    stage = args.stage
    stage.mkdir(parents=True)
    application = stage / "app"
    application.mkdir()
    for name in ("app.py", "dewarp.py", "engine.py", "mcp_server.py", "ocr.py", "ocr_worker.cjs",
                 "rapid_reader.py", "scan_geometry.py", "LICENSE", "README.md", "package.json",
                 "package-lock.json", "requirements.txt", "requirements-hybrid.txt"):
        shutil.copy2(APP / name, application / name)
    for name in ("web", "examples"):
        shutil.copytree(APP / name, application / name)
    shutil.copy2(args.model, application / "latin_PP-OCRv5_rec_mobile.onnx")
    for name in ("Baslat.cmd", "MCP.cmd", "BASLANGIC.md"):
        shutil.copy2(APP / "windows" / name, stage / name)

    python, node = stage / "runtime/python", stage / "runtime/node"
    python.mkdir(parents=True)
    node.mkdir()
    with ZipFile(args.python_zip) as source:
        source.extractall(python)
    (python / "python313._pth").write_text("python313.zip\n.\npackages\n../../app\nimport site\n", encoding="ascii")
    with ZipFile(args.node_zip) as source:
        for name in ("node.exe", "LICENSE", "README.md"):
            (node / name).write_bytes(source.read("node-v22.23.5-win-x64/" + name))

    install_dependencies(args, application, python)
    write_inventory(stage, python / "packages", application)
    write_archive(stage, args.output)


def write_archive(stage, output):
    manifest = stage / "DOSYA-SHA256.txt"
    checksums = [f"{digest(path)}  {path.relative_to(stage).as_posix()}"
                 for path in sorted(stage.rglob("*")) if path.is_file() and path != manifest]
    manifest.write_text("\n".join(checksums) + "\n", encoding="utf-8")

    with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(stage))
    with ZipFile(output) as archive:
        corrupt = archive.testzip()
        if corrupt:
            raise ValueError(f"Arşiv doğrulanamadı: {corrupt}")
    print(f"{digest(output)}  {output.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("python-zip", "node-zip", "model", "npm-cache", "stage", "output"):
        parser.add_argument("--" + option, required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--wheels", nargs="+", required=True, type=lambda value: Path(value).resolve())
    build(parser.parse_args())
