"""Turn a Zendesk article body (HTML) into clean, self-contained Markdown.

The bodies are mostly well formed, but many were pasted from other tools
(Wix, Google, ChatGPT, the Zendesk editor itself), so they carry wrapper
divs, editor widgets and layout tables. The pipeline is:

1. clean_html     - drop scripts, widgets and empty wrappers; fix links/images;
                    turn embedded videos into links; flatten layout tables.
2. markdownify    - HTML -> Markdown (ATX headings, fenced code blocks).
3. tidy_markdown  - normalise whitespace and blank lines.
4. a small header - title, "Article URL:" and last-updated date, so every
                    file (and its first chunk) carries its own citation.
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import MarkdownConverter

# Tags whose content is never useful as documentation text.
DROP_TAGS = ["script", "style", "noscript", "svg", "button", "input", "select", "textarea", "form", "link", "meta"]
# Elements with these attributes are UI widgets copied in by accident.
DROP_SELECTORS = ['[role="button"]', '[aria-hidden="true"]', '[data-test-id="metadata"]', ".article__attachments"]
BLOCK_TAGS = {"p", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table", "img", "figure", "div"}
VIDEO_HOSTS = {
    "youtube.com": "YouTube video",
    "youtube-nocookie.com": "YouTube video",
    "youtu.be": "YouTube video",
    "vimeo.com": "Vimeo video",
    "wistia.com": "Wistia video",
    "canva.com": "Canva design",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def slugify(text: str, max_len: int = 80) -> str:
    """ASCII, lowercase, dash-separated slug ("Wi-Fi: Set up!" -> "wi-fi-set-up")."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].rstrip("-") or "article"


def article_filename(article_id: int, title: str) -> str:
    return f"{article_id}-{slugify(title)}.md"


def _absolute_url(href: str, page_url: str) -> str:
    """Resolve a link found in an article so it works outside the Help Center."""
    href = _html.unescape(href.strip())
    if not href:
        return href
    if href.startswith("#"):
        # In-page anchor: keep it pointing at the right section of the live article.
        return page_url.split("#")[0] + href
    if href.startswith(("mailto:", "tel:")):
        return href
    if re.fullmatch(r"[\w.+-]+@[\w-]+\.[\w.-]+", href):  # bare e-mail address
        return f"mailto:{href}"
    if href.startswith("//"):
        return "https:" + href
    if re.match(r"^[a-z][a-z0-9+.-]*:", href, re.I):  # already absolute (http:, https:, ...)
        return href
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/.*)?", href):  # bare domain like "bonus.ly"
        return "https://" + href
    return urljoin(page_url, href)  # relative path ("/hc/en-us/articles/123", "foo")


def _video_label(src: str) -> str:
    host = urlparse(src).netloc.lower().removeprefix("www.").removeprefix("fast.")
    for domain, label in VIDEO_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return label
    return "Embedded content"


def _is_layout_table(table: Tag) -> bool:
    """Tables that hold blocks (lists, images, headings...) are used for layout, not data."""
    for cell in table.find_all(["td", "th"]):
        if cell.find(["ul", "ol", "img", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "table"]):
            return True
        if len(cell.find_all("p")) > 1:
            return True
    return False


def _is_callout_table(table: Tag) -> bool:
    """Single-column tables are how this Help Center draws NOTE / TIP boxes."""
    rows = table.find_all("tr")
    return bool(rows) and all(len(r.find_all(["td", "th"], recursive=False)) <= 1 for r in rows)


def _flatten_table(soup: BeautifulSoup, table: Tag, as_quote: bool) -> None:
    wrapper = soup.new_tag("blockquote" if as_quote else "div")
    for cell in table.find_all(["td", "th"]):
        if not cell.get_text(strip=True) and not cell.find("img"):
            continue
        block = soup.new_tag("div")
        for child in list(cell.contents):
            block.append(child.extract())
        wrapper.append(block)
    (table.parent if table.parent and table.parent.name == "figure" else table).replace_with(wrapper)


# ---------------------------------------------------------------------------
# stage 1: HTML clean-up
# ---------------------------------------------------------------------------

def clean_html(html: str, page_url: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(DROP_TAGS):
        tag.decompose()
    for selector in DROP_SELECTORS:
        for tag in soup.select(selector):
            tag.decompose()

    # Embedded players cannot be represented in Markdown: keep them as links.
    for tag in soup.find_all(["iframe", "video", "embed"]):
        src = tag.get("src") or (tag.find("source") or {}).get("src", "")  # type: ignore[union-attr]
        if not src:
            tag.decompose()
            continue
        src = _absolute_url(src, page_url)
        p = soup.new_tag("p")
        a = soup.new_tag("a", href=src)
        a.string = _video_label(src)
        p.append(a)
        tag.replace_with(p)

    for a in soup.find_all("a"):
        href = a.get("href")
        if href:
            a["href"] = _absolute_url(href, page_url)
        elif not a.get_text(strip=True):
            a.decompose()  # empty <a name="..."> anchor targets
        else:
            a.unwrap()

    for img in soup.find_all("img"):
        src = img.get("src")
        if not src:
            img.decompose()
            continue
        img["src"] = _absolute_url(src, page_url)
        img["alt"] = " ".join((img.get("alt") or "").split())
        for attr in list(img.attrs):
            if attr not in ("src", "alt"):
                del img[attr]

    # Bold/italic inside headings only adds noise ("## **Title**").
    for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        for tag in heading.find_all(["strong", "b", "em", "i", "span", "u"]):
            tag.unwrap()

    for table in soup.find_all("table"):
        if table.parent is None:  # already removed with an outer table
            continue
        if _is_callout_table(table):
            _flatten_table(soup, table, as_quote=True)
        elif _is_layout_table(table):
            _flatten_table(soup, table, as_quote=False)

    # Unknown tags created by pasted text such as "<your name>" carry no content.
    for tag in soup.find_all(True):
        if tag.name not in _KNOWN_TAGS and not tag.get_text(strip=True):
            tag.decompose()

    return soup


_KNOWN_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "code", "col", "colgroup", "dd", "del", "div", "dl", "dt",
    "em", "figcaption", "figure", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "kbd", "li",
    "mark", "ol", "p", "pre", "s", "section", "article", "small", "span", "strike", "strong", "sub", "sup",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}


# ---------------------------------------------------------------------------
# stage 2: Markdown conversion
# ---------------------------------------------------------------------------

class _Converter(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        # Keep code verbatim, without the syntax-highlighting spans.
        code = el.get_text()
        lang = ""
        code_tag = el.find("code")
        for cls in (code_tag.get("class", []) if code_tag else []) + el.get("class", []):
            if cls.startswith("language-") and cls != "language-auto":
                lang = cls.removeprefix("language-")
        return f"\n\n```{lang}\n{code.strip(chr(10))}\n```\n\n"


def _to_markdown(soup: BeautifulSoup) -> str:
    return _Converter(
        heading_style="ATX",
        bullets="-",
        escape_underscores=False,
        escape_asterisks=False,
        table_infer_header=True,
        strip=["span", "font", "u"],
    ).convert_soup(soup)


# ---------------------------------------------------------------------------
# stage 3: tidy
# ---------------------------------------------------------------------------

def tidy_markdown(md: str) -> str:
    md = md.replace("\u00a0", " ").replace("\u200b", "").replace("\u2009", " ")
    out: list[str] = []
    in_code = False
    for line in md.split("\n"):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            out.append(line.rstrip())
            continue
        if in_code:
            out.append(line)
            continue
        line = line.rstrip()
        if re.fullmatch(r"\s*(\*\*|__)?\s*(\*\*|__)?\s*", line):  # leftover empty bold markers
            line = ""
        if re.fullmatch(r">\s*", line):  # empty quote line
            line = ">"
        out.append(line)
    md = "\n".join(out)
    md = re.sub(r"\n{3,}", "\n\n", md)  # at most one blank line
    md = re.sub(r"(\n>\n)+(?=>)", "\n>\n", md)  # collapse blank lines inside quotes
    md = re.sub(r"(?:\n\s*---\s*){2,}\n", "\n\n---\n\n", md)  # repeated rulers
    md = re.sub(r"^(?:\s*---\s*\n)+", "", md)  # ruler at the very top
    return md.strip() + "\n"


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def article_to_markdown(title: str, html: str, url: str, updated_at: str = "") -> str:
    body = tidy_markdown(_to_markdown(clean_html(html, url)))
    header = [f"# {title}", "", f"Article URL: {url}"]
    if updated_at:
        header.append(f"Last updated: {updated_at[:10]}")
    return "\n".join(header) + "\n\n" + body
