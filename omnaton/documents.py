"""Get the text out of files: PDFs (incl. scanned ones), Office documents, web pages, plain text and code."""
from pathlib import Path
from typing import Callable

from . import config
from .frames import read_image

TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".log", ".json", ".yaml", ".yml", ".toml", ".ini", ".csv", ".tsv",
            ".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".scss", ".html", ".htm", ".xml", ".sql", ".sh", ".ps1",
            ".java", ".kt", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".dart", ".srt", ".vtt"}


def read_document(path: Path, workdir: Path, progress: Callable[[str], None]) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_EXT and ext not in {".html", ".htm"}:
        return path.read_text("utf-8", errors="replace")
    from markitdown import MarkItDown

    text = MarkItDown().convert(str(path)).text_content or ""
    if ext == ".pdf":
        text = _maybe_ocr_pdf(path, text, workdir, progress)
    return text


def _maybe_ocr_pdf(path: Path, text: str, workdir: Path, progress: Callable[[str], None]) -> str:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:  # must be closed afterwards, or Windows refuses to move the file into the vault
        pages = len(pdf)
        if len(text.strip()) >= 80 * pages:  # has a real text layer
            return text
        n = min(pages, config.PDF_OCR_MAX_PAGES)
        workdir.mkdir(parents=True, exist_ok=True)
        images = []
        for i in range(n):
            img = workdir / f"page{i + 1}.jpg"
            pdf[i].render(scale=2).to_pil().convert("RGB").save(img, quality=90)
            images.append(img)
    finally:
        pdf.close()
    out = []
    for i, img in enumerate(images, 1):
        progress(f"👀 Reading scanned page {i}/{n}…")
        page_text, _ = read_image(img)
        out.append(f"## Page {i}\n\n{page_text}")
    if pages > n:
        out.append(f"_(only the first {n} of {pages} pages were read; raise PDF_OCR_MAX_PAGES for more)_")
    return "\n\n".join(out)


def read_webpage(url: str) -> tuple[str, str, str]:
    """-> (title, author, main text as markdown) of an article / web page."""
    import trafilatura

    html = trafilatura.fetch_url(url)
    if not html:
        raise RuntimeError("Couldn't fetch that page (blocked, offline or needs a login).")
    text = trafilatura.extract(html, output_format="markdown", include_links=True, include_tables=True, favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html)
    title = (meta.title if meta else "") or ""
    author = (meta.author if meta else "") or (meta.sitename if meta else "") or ""
    if not text.strip():
        raise RuntimeError("That page has no readable article text.")
    return title, author, text
