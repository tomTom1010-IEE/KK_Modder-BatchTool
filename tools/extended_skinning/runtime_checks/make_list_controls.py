"""Build local list-only test cases from the existing SX compatibility zipmod (no Unity asset edits)."""
import csv
import io
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

src, out = map(Path, sys.argv[1:])
with ZipFile(src) as z:
    listing = next(f for f in z.namelist() if f.endswith(".csv"))
    rows = list(csv.reader(io.StringIO(z.read(listing).decode("utf-8-sig"))))
    def gloves(number, name):
        extra = [row[:] for row in rows]
        extra[0] = ["109"]
        extra[4][extra[3].index("ID")] = str(number)
        extra[4][extra[3].index("Name")] = name
        sink = io.StringIO(newline="")
        csv.writer(sink).writerows(extra)
        return sink.getvalue()
    with ZipFile(out/"SBCST-Compat-WithGlove.zipmod","x",ZIP_DEFLATED) as dest:
        for f in z.namelist():
            dest.writestr(f,z.read(f))
        dest.writestr("abdata/list/characustom/sbcst/sx_glove.csv",gloves(775207,"SX declared glove control"))
    manifest=ET.fromstring(z.read("manifest.xml"))
    manifest.find("guid").text="SBCST.Tests.NonOwner"
    with ZipFile(out/"SBCST-NonOwner.zipmod","x",ZIP_DEFLATED) as dest:
        dest.writestr("manifest.xml",ET.tostring(manifest,encoding="utf-8"))
        dest.writestr("abdata/list/characustom/sbcst/nonowner_glove.csv",gloves(775208,"SX wrong owner control"))
