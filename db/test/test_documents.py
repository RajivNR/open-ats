"""Validate actual document containers, not just client-supplied MIME types."""

import io
import zipfile

import pytest
from pypdf import PdfWriter

from ats.core.parsing.documents import DOCX, docx_text, validate_document


def pdf(encrypted=False):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    if encrypted:
        writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def docx(xml=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "word/document.xml",
            xml
            or (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Ada Lovelace</w:t>'
                "</w:r></w:p></w:body></w:document>"
            ),
        )
    return buffer.getvalue()


def test_valid_documents():
    assert validate_document(pdf(), "CV.PDF") == "application/pdf"
    assert validate_document(docx(), "cv.docx") == DOCX
    assert docx_text(docx()) == "Ada Lovelace"
    assert validate_document(b"Ada Lovelace\nPython", "cv.txt") == "text/plain"


@pytest.mark.parametrize(
    "data,name",
    [
        (b"%PDF-1.7\nnot really a PDF", "cv.pdf"),
        (b"PKbroken", "cv.docx"),
        (b"binary\x00text", "cv.txt"),
        (b"binary\x01text", "cv.txt"),
        (b"\xff\xfe", "cv.txt"),
        (b"  \n", "cv.txt"),
        (b"Ada", "cv.doc"),
    ],
)
def test_invalid_documents(data, name):
    with pytest.raises(ValueError):
        validate_document(data, name)


def test_password_protected_pdf():
    with pytest.raises(ValueError, match="password"):
        validate_document(pdf(encrypted=True), "cv.pdf")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_docx_rejects_entities(encoding):
    xml = '<!DOCTYPE document [<!ENTITY a "expansion">]><document>&a;</document>'
    with pytest.raises(ValueError, match="entities"):
        validate_document(docx(xml.encode(encoding)), "cv.docx")


def test_docx_rejects_non_word_xml():
    with pytest.raises(ValueError):
        validate_document(docx("<unrelated/>"), "cv.docx")


def test_docx_rejects_expansion_bomb():
    with pytest.raises(ValueError, match="too large"):
        validate_document(docx("x" * (31 * 1024 * 1024)), "cv.docx")
