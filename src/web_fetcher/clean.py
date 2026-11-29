"""HTML cleaning and readable text extraction for downstream analysis and RAG pipelines.

Design Decisions and Extraction Strategy:
------------------------------------------
1. DOM Cleaning:
   Removes non-content elements (scripts, styles, navigation, headers, footers, forms,
   asides, svgs, and buttons) and common documentation navigation classes (e.g. Sphinx
   sidebars and permanent header links).
2. Content Root Selection:
   Prioritizes semantic content containers (`<main>`, `role="main"`, `<article>`,
   `#content`, `.content`), falling back to `<body>` and finally the full document.
3. Text Normalization:
   Collapses repetitive inline whitespace while preserving line structure between
   paragraphs and blocks.

Known Limitations:
------------------
- Client-Side JavaScript: The extractor runs against static HTML. Single-page applications
  (SPAs built with React, Vue, Angular) that render content dynamically via client-side
  JavaScript will only expose initial placeholder markup or noscript fallbacks.
- Non-HTML Documents: PDFs, Word documents, and images are not extracted and must be
  filtered by Content-Type.
- Mathematical Formulas: LaTeX / MathJax markup embedded in `<script type="math/tex">`
  or MathML elements may be stripped or rendered as raw symbols. KaTeX SVG representations
  are removed by SVG noise filtering.
- Heuristics: Text extraction relies on structural heuristics and does not guarantee
  100% clean, noise-free, or complete text on arbitrary, non-standard web page structures.
"""

from bs4 import BeautifulSoup

NOISE_TAGS = [
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "svg",
    "button",
    "iframe",
    "canvas",
]

NOISE_CLASSES = [
    "headerlink",
    "sphinxsidebar",
    "related",
    "sidebar",
    "menu",
    "nav",
    "footer",
    "cookie-banner",
    "ad-container",
]


def html_to_text(html: str) -> tuple[str | None, str]:
    """Extract page title and readable body text from an HTML document.

    Args:
        html: Raw HTML string.

    Returns:
        A tuple of (title, text). If title is absent or blank, None is returned.
        If HTML contains no readable text, an empty string is returned.
    """
    if not html or not html.strip():
        return None, ""

    soup = BeautifulSoup(html, "html.parser")

    # Extract title
    title: str | None = None
    if soup.title:
        extracted_title = soup.title.get_text(strip=True)
        if extracted_title:
            title = extracted_title

    # Remove noise elements
    for tag in soup(NOISE_TAGS):
        tag.decompose()

    for cls in NOISE_CLASSES:
        for tag in soup.select(f".{cls}"):
            tag.decompose()

    # Locate main semantic content container
    root = soup.select_one("main, [role=main], article, #content, .content") or soup.body or soup

    lines = (" ".join(line.split()) for line in root.get_text().splitlines())
    text = "\n".join(line for line in lines if line)
    return title, text
