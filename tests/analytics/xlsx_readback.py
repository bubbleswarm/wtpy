"""Minimal, dependency-free reader for the .xlsx files written by xlsxwriter.

openpyxl is not installed in the project's test environment and tests must not
install packages, so the exported workbook is read straight from its OOXML zip
container instead: xl/workbook.xml + rels give the sheet names and part paths,
xl/sharedStrings.xml gives the string table and the sheet parts give the cells.

Only what the analytics regression tests need is implemented: cell references
map to either the resolved string or the numeric value.
"""

import posixpath
import xml.etree.ElementTree as ET
import zipfile

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

NS = {"m": MAIN_NS, "r": REL_NS, "p": PKG_REL_NS}


def _rich_text(node):
    return "".join(part.text or "" for part in node.iter("{%s}t" % MAIN_NS))


def _shared_strings(archive):
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return [_rich_text(item) for item in root.findall("m:si", NS)]


def _sheet_parts(archive):
    relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {}
    for relationship in relationships.findall("p:Relationship", NS):
        target = relationship.get("Target")
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = posixpath.normpath(posixpath.join("xl", target))
        targets[relationship.get("Id")] = path

    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    parts = {}
    for sheet in workbook.find("m:sheets", NS).findall("m:sheet", NS):
        parts[sheet.get("name")] = targets[sheet.get("{%s}id" % REL_NS)]
    return parts


def _cells(archive, part, shared):
    root = ET.fromstring(archive.read(part))
    cells = {}
    for cell in root.iter("{%s}c" % MAIN_NS):
        value = cell.find("m:v", NS)
        if value is None or value.text is None:
            continue
        kind = cell.get("t")
        if kind == "s":
            cells[cell.get("r")] = shared[int(value.text)]
        elif kind == "str":
            cells[cell.get("r")] = value.text
        else:
            try:
                cells[cell.get("r")] = float(value.text)
            except ValueError:
                cells[cell.get("r")] = value.text
    return cells


def read_workbook(path):
    """Return {sheet name: {cell reference: value}} for a written workbook."""
    with zipfile.ZipFile(str(path)) as archive:
        shared = _shared_strings(archive)
        parts = _sheet_parts(archive)
        return {name: _cells(archive, part, shared) for name, part in parts.items()}
