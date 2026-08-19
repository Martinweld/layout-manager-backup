import os
import tempfile

from PySide6.QtCore import QSize
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions


def main() -> None:
    tmp_pdf = os.path.join(tempfile.gettempdir(), "lm_qtpdf_probe.pdf")

    # Create a simple one-page probe PDF without external PDF libraries.
    raw_pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 400] /Contents 4 0 R /Resources << >> >>endobj\n"
        b"4 0 obj<< /Length 39 >>stream\n"
        b"BT /F1 12 Tf 72 72 Td (QtPdf probe) Tj ET\n"
        b"endstream endobj\n"
        b"xref\n0 5\n"
        b"0000000000 65535 f \n"
        b"0000000010 00000 n \n"
        b"0000000063 00000 n \n"
        b"0000000122 00000 n \n"
        b"0000000236 00000 n \n"
        b"trailer<< /Size 5 /Root 1 0 R >>\n"
        b"startxref\n322\n%%EOF"
    )
    with open(tmp_pdf, "wb") as handle:
        handle.write(raw_pdf)

    qdoc = QPdfDocument()
    load_status = qdoc.load(tmp_pdf)
    print("load status:", load_status)
    print("page count:", qdoc.pageCount())

    page_size = qdoc.pagePointSize(0)
    print("page size:", page_size)

    tests = []

    try:
        image = qdoc.render(0, QSize(600, 800))
        tests.append(("render(page, QSize)", True, image.size()))
    except Exception as exc:
        tests.append(("render(page, QSize)", False, repr(exc)))

    try:
        image = qdoc.render(0, QSize(600, 800), QPdfDocumentRenderOptions())
        tests.append(("render(page, QSize, options)", True, image.size()))
    except Exception as exc:
        tests.append(("render(page, QSize, options)", False, repr(exc)))

    print("tests:")
    for item in tests:
        print(item)

    qdoc.close()
    try:
        os.remove(tmp_pdf)
    except OSError:
        # Windows can keep QtPdf files locked briefly after close.
        pass


if __name__ == "__main__":
    main()
