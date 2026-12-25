"""The cells of one sheet of an Excel file, read with the standard library. An .xlsx file is a
zip of XML files."""

import io
import re
import xml.etree.ElementTree as ET  # nosec B405  # only the type; parsing is collect.xml_root
import zipfile
from collections.abc import Callable

MAX_UNPACKED = 50 * 1024 * 1024  # a small zip can unpack to any size
LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
Parse = Callable[[bytes], ET.Element]


def _strings(book: zipfile.ZipFile, parse: Parse) -> list[str]:
    """The texts that cells refer to by number."""
    if "xl/sharedStrings.xml" not in book.namelist():
        return []
    items = parse(book.read("xl/sharedStrings.xml")).iterfind("{*}si")
    return ["".join(t.text or "" for t in item.iter() if t.tag.endswith("}t")) for item in items]


def _path(book: zipfile.ZipFile, parse: Parse, name: str) -> str:
    sheets = parse(book.read("xl/workbook.xml")).iterfind("{*}sheets/{*}sheet")
    link = next((s.get(LINK) for s in sheets if s.get("name") == name), None)
    links = parse(book.read("xl/_rels/workbook.xml.rels"))
    target = next((r.get("Target") for r in links if r.get("Id") == link), None)
    if not link or not target:
        raise ValueError(f"no sheet named {name}")
    return "xl/" + target.lstrip("/").removeprefix("xl/")


def _value(cell: ET.Element, strings: list[str]) -> str | None:
    if cell.get("t") == "inlineStr":
        return "".join(t.text or "" for t in cell.iter() if t.tag.endswith("}t"))
    value = cell.findtext("{*}v")
    if value is None:
        return None
    return strings[int(value)] if cell.get("t") == "s" else value


def sheet(body: bytes, name: str, parse: Parse) -> list[dict[str, str]]:
    """The rows of the sheet, each as column letters and their texts."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as book:
            if sum(f.file_size for f in book.infolist()) > MAX_UNPACKED:
                raise ValueError("the file unpacks to more than allowed")
            strings = _strings(book, parse)
            root = parse(book.read(_path(book, parse, name)))
        return [
            {
                re.sub(r"\d", "", cell.get("r", "")): found
                for cell in row.iterfind("{*}c")
                if (found := _value(cell, strings)) is not None
            }
            for row in root.iterfind("{*}sheetData/{*}row")
        ]
    except (zipfile.BadZipFile, KeyError, IndexError) as exc:
        raise ValueError("not a readable Excel file") from exc
