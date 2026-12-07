#!/usr/bin/env python3
"""Build the Skill Receipts release zip, byte-for-byte reproducible.

    python3 tools/build_release.py [--out DIR]

Writes skill-receipts-v<version>.zip and a matching .sha256 (shasum -a 256
format) to DIR (default: dist/ next to this tool's parent). Same input files
give the same zip on any OS and Python 3.9+: entries are sorted, stored
uncompressed (no zlib differences), stamped 1980-01-01, and get fixed Unix
permissions.
"""
import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import hashlib  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import zipfile  # noqa: E402

ITEM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(ITEM))
TOP = "skill-receipts/"
FILES = {  # name in zip -> (source path, mode)
    "LICENSE": (os.path.join(REPO, "LICENSE"), 0o644),
    "README.md": (os.path.join(ITEM, "README.md"), 0o644),
    "SKILL.md": (os.path.join(ITEM, "SKILL.md"), 0o644),
    "TEST-LOG.md": (os.path.join(ITEM, "TEST-LOG.md"), 0o644),
    "skill_receipts.py": (os.path.join(ITEM, "skill_receipts.py"), 0o755),
}
STAMP = (1980, 1, 1, 0, 0, 0)


def version():
    with open(os.path.join(ITEM, "skill_receipts.py"), "r", encoding="utf-8") as handle:
        return re.search(r'^VERSION = "([^"]+)"', handle.read(), re.M).group(1)


def entry(name, mode, is_dir=False):
    info = zipfile.ZipInfo(name, date_time=STAMP)
    info.create_system = 3  # Unix, so permissions are kept on unzip
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = ((0o040000 if is_dir else 0o100000) | mode) << 16 | (0x10 if is_dir else 0)
    return info


def build(out_dir):
    name = "skill-receipts-v%s.zip" % version()
    os.makedirs(out_dir, exist_ok=True)
    zip_path = os.path.join(out_dir, name)
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(entry(TOP, 0o755, is_dir=True), b"")
        for arcname in sorted(FILES):
            source, mode = FILES[arcname]
            with open(source, "rb") as handle:
                data = handle.read()
            if b"\r\n" in data:
                sys.exit("refusing to package %s: it has CRLF line endings" % source)
            archive.writestr(entry(TOP + arcname, mode), data)
    with open(zip_path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    with open(zip_path + ".sha256", "w", encoding="ascii", newline="\n") as handle:
        handle.write("%s  %s\n" % (digest, name))
    return zip_path, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=os.path.join(ITEM, "dist"), help="output folder (default: dist/)")
    args = parser.parse_args()
    zip_path, digest = build(os.path.abspath(args.out))
    print("%s  %s" % (digest, zip_path))


if __name__ == "__main__":
    main()
