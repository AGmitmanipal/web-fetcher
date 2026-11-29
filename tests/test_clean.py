"""Tests for HTML parsing and readable text extraction."""

from web_fetcher.clean import html_to_text


def test_clean_standard_html() -> None:
    html = """
    <!DOCTYPE html>
    <html>
    <head><title>Test Article</title></head>
    <body>
        <header><nav><a href="/">Home</a></nav></header>
        <main>
            <h1>Information Theory</h1>
            <p>Entropy is a measure of uncertainty.</p>
        </main>
        <footer><p>Copyright 2026</p></footer>
    </body>
    </html>
    """
    title, text = html_to_text(html)
    assert title == "Test Article"
    assert "Information Theory" in text
    assert "Entropy is a measure of uncertainty." in text
    assert "Home" not in text
    assert "Copyright" not in text


def test_clean_noise_tags_and_classes() -> None:
    html = """
    <html>
    <head><title>Noise Test</title></head>
    <body>
        <script>console.log("secret");</script>
        <style>body { color: red; }</style>
        <div class="sidebar">Navigation sidebar</div>
        <div class="cookie-banner">Accept cookies</div>
        <article>
            <p>Real content here.</p>
        </article>
        <svg><text>Icon</text></svg>
    </body>
    </html>
    """
    title, text = html_to_text(html)
    assert title == "Noise Test"
    assert "Real content here." in text
    assert "secret" not in text
    assert "color: red" not in text
    assert "Navigation sidebar" not in text
    assert "Accept cookies" not in text
    assert "Icon" not in text


def test_clean_empty_and_missing_title() -> None:
    assert html_to_text("") == (None, "")
    assert html_to_text("   ") == (None, "")

    html_no_title = "<html><body><p>Hello world</p></body></html>"
    title, text = html_to_text(html_no_title)
    assert title is None
    assert text == "Hello world"

    html_empty_title = "<html><head><title>  </title></head><body><p>Hello</p></body></html>"
    title, text = html_to_text(html_empty_title)
    assert title is None
    assert text == "Hello"
