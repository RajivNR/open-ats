"""Validate supported document bytes before handing them to a parser."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PyPdfError

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def validate_document(data: bytes, filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf" and data.startswith(b"%PDF-"):
        try:
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise ValueError("Upload a PDF without password protection.")
            if not 0 < len(reader.pages) <= 200:
                raise ValueError("Upload a PDF with between 1 and 200 pages.")
        except (PyPdfError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError("This PDF file is damaged or is not a PDF document.") from exc
        return "application/pdf"
    if suffix == ".docx" and data.startswith(b"PK"):
        docx_text(data)
        return DOCX
    if suffix == ".txt":
        content = data.decode("utf-8-sig")
        if content.strip() and all(ord(c) >= 32 or c in "\n\r\t\f" for c in content):
            return "text/plain"
    raise ValueError(
        "Upload a valid PDF, DOCX or UTF-8 text file. Convert older DOC files to DOCX."
    )


def docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > 1000 or sum(item.file_size for item in members) > 30 * 1024 * 1024:
                raise ValueError("The expanded document is too large.")
            xml = archive.read("word/document.xml")
            # XML declarations may use UTF-16; removing NULs catches its markup too.
            markup = xml.replace(b"\x00", b"").upper()
            if b"<!DOCTYPE" in markup or b"<!ENTITY" in markup:
                raise ValueError("Document entities are not supported.")
            root = ElementTree.fromstring(xml)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            if root.tag != "{" + ns["w"] + "}document":
                raise ValueError("This DOCX file has no Word document body.")
            return "\n".join("".join(node.itertext()) for node in root.findall(".//w:p", ns))
    except (
        zipfile.BadZipFile,
        KeyError,
        ElementTree.ParseError,
        RuntimeError,
        NotImplementedError,
        EOFError,
    ) as exc:
        raise ValueError("This DOCX file is damaged or is not a Word document.") from exc
