from dataclasses import dataclass

from qt_compat import QImage


@dataclass
class RenderedPdfPage:
    pdf_width: float
    pdf_height: float
    image: QImage


def _status_ok(status) -> bool:
    """QtPdf status check compatible with enum wrappers across bindings."""
    return str(status).endswith("None_")


def _render_first_page_qtpdf(path: str, scale: float) -> RenderedPdfPage:
    from PySide6.QtCore import QSize
    from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

    document = QPdfDocument()
    status = document.load(path)
    if not _status_ok(status):
        raise RuntimeError(f"QtPdf failed to load document: {status}")

    if document.pageCount() < 1:
        raise RuntimeError("QtPdf document has no pages")

    page_size = document.pagePointSize(0)
    target_size = QSize(
        max(1, int(page_size.width() * scale)),
        max(1, int(page_size.height() * scale)),
    )

    image = document.render(0, target_size, QPdfDocumentRenderOptions())
    document.close()

    if image.isNull():
        raise RuntimeError("QtPdf returned a null image")

    return RenderedPdfPage(
        pdf_width=float(page_size.width()),
        pdf_height=float(page_size.height()),
        image=image.copy(),
    )


def render_first_page(path: str, scale: float = 2.0) -> RenderedPdfPage:
    """Render the first page of a PDF into a Qt image for the layout view."""
    try:
        return _render_first_page_qtpdf(path, scale)
    except ImportError as error:
        raise RuntimeError(
            "QtPdf backend is required. Install PySide6 with QtPdf support to render PDFs."
        ) from error