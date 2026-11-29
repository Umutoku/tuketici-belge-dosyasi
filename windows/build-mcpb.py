"""Wrap a verified offline Windows release with an MCPB manifest."""

from hashlib import sha256, file_digest
from pathlib import Path
from shutil import copyfileobj
import sys
from zipfile import ZIP_DEFLATED, ZipFile


original, manifest, output = map(Path, sys.argv[1:])
manifest_bytes = manifest.read_bytes()
manifest_name = "manifest.json"
checksums_name = "DOSYA-SHA256.txt"
with ZipFile(original) as source, ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=6) as bundle:
    for item in source.infolist():
        if item.filename != checksums_name:
            with source.open(item) as reader, bundle.open(item.filename, "w") as writer:
                copyfileobj(reader, writer)
    bundle.writestr(manifest_name, manifest_bytes)
    checksums = source.read(checksums_name) + f"{sha256(manifest_bytes).hexdigest()}  {manifest_name}\n".encode()
    bundle.writestr(checksums_name, checksums)
with ZipFile(output) as bundle:
    if bad_entry := bundle.testzip():
        raise ValueError(f"ZIP CRC failure: {bad_entry}")
with output.open("rb") as stream:
    print(file_digest(stream, "sha256").hexdigest())
