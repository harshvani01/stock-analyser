"""Minimal .xlsx reader using only the standard library."""
import re
import zipfile
import xml.etree.ElementTree as ET

_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _text(element):
    return "".join(t.text or "" for t in element.iter(f"{_MAIN}t"))


def _position(ref):
    letters, digits = re.fullmatch(r"([A-Z]+)(\d+)", ref).groups()
    col = 0
    for letter in letters:
        col = col * 26 + ord(letter) - ord("A") + 1
    return int(digits), col


def sheet_names(path):
    with zipfile.ZipFile(path) as z:
        return [sheet.get("name") for sheet in ET.fromstring(z.read("xl/workbook.xml")).iter(f"{_MAIN}sheet")]


def read_sheet(path, sheet_name):
    """Return {(row, col): value} for one sheet. Numbers are floats, including dates."""
    with zipfile.ZipFile(path) as z:
        workbook = ET.fromstring(z.read("xl/workbook.xml"))
        rel_id = next((s.get(_REL_ID) for s in workbook.iter(f"{_MAIN}sheet") if s.get("name") == sheet_name), None)
        if rel_id is None:
            raise ValueError(f"no '{sheet_name}' sheet")
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in rels if r.get("Id") == rel_id)
        sheet = ET.fromstring(z.read(target.lstrip("/") if target.startswith("/") else f"xl/{target}"))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = [_text(si) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{_MAIN}si")]

    cells = {}
    for cell in sheet.iter(f"{_MAIN}c"):
        kind = cell.get("t")
        if kind == "inlineStr":
            cells[_position(cell.get("r"))] = _text(cell)
            continue
        raw = cell.findtext(f"{_MAIN}v")
        if raw is None or kind == "e":
            continue
        if kind == "s":
            value = shared[int(raw)]
        elif kind == "str":
            value = raw
        else:
            value = float(raw)
        cells[_position(cell.get("r"))] = value
    return cells
