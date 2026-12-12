"""Use PyMuPDF's current name without polluting command-line JSON on stdout."""
try:
    import pymupdf as fitz
except ModuleNotFoundError as exc:
    if exc.name != "pymupdf":
        raise
    # PyMuPDF 1.24.0 only shipped the legacy module.
    import fitz

__all__ = ["fitz"]
