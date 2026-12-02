"""Tools for the regulation discovery agent: browse a state agency's site and inspect documents.

The agent never fetches arbitrary URLs. Every URL is checked against the state's
allowed_domains in state_agencies.csv, before the request and again after redirects,
so the agent can only see (and later submit) pages on official agency sites.
Fetched pages are untrusted data; the tools return them as plain values for the model to read.

tools_for(state) returns the tool functions bound to one state, ready for google-genai
function calling. Can also be run on its own to try the tools by hand:
`python discover_tools.py links Georgia [url]` or `python discover_tools.py inspect Georgia <url>`.
"""

import re
import sys
import time
from pathlib import Path
from urllib.parse import urldefrag, urlparse

import lxml.html
import pandas as pd
import pymupdf  # PyMuPDF
import pymupdf4llm

# Imported as regs_data_input.discover_tools from cli.py, or run directly from this folder
try:
    from regs_data_input.regional_regs_download import clean_pdf_text, clean_text, extract_html, session
except ImportError:
    from regional_regs_download import clean_pdf_text, clean_text, extract_html, session

AGENCIES = Path(__file__).parent / "state_agencies.csv"

MAX_LINKS = 150
PREVIEW_CHARS = 3000
PREVIEW_PAGES = 3  # PDF pages converted for the preview; full booklets run to hundreds
REQUEST_DELAY = 0.5  # seconds between requests, as in regional_regs_download.py
YEAR_RE = re.compile(r"\b(20[0-9]{2})\b")
NON_PAGE_SCHEMES = ("mailto:", "tel:", "javascript:", "data:")
# Links inside these are site-wide menus; on agency sites they can be hundreds of links per page
MENU_TAGS = {"nav", "header", "footer"}
MENU_ROLES = {"navigation", "banner", "contentinfo"}
# Bot-protection services answer some sites with a small challenge page (often with status 200)
# instead of the real one; report those as blocked rather than as a page with no links
BOT_CHALLENGE_MARKERS = (
    b"_Incapsula_Resource",
    b"cf-chl-",
    b"<title>Just a moment...</title>",
    b"Attention Required! | Cloudflare",
)
BOT_CHALLENGE_MAX_BYTES = 20_000

# Responses are kept for the run, so inspecting a page found with list_links doesn't download it twice
_cache = {}
_last_request = 0.0


class DisallowedURL(ValueError):
    pass


class BlockedByBotProtection(RuntimeError):
    pass


def split_domains(value):
    return [d.strip().lower() for d in value.split(";") if d.strip()]


def load_agencies():
    """Map each state label to its agency, allowed domains and entry URL.

    review_domains (the optional review_only_domains column) are sources the agent may also use
    when nothing official can be read, but whose documents a person must approve: they're included
    in allowed_domains, and discover_review never pre-approves a document on them."""
    agencies = pd.read_csv(AGENCIES, keep_default_na=False, encoding="utf-8-sig")
    result = {}
    for _, row in agencies.iterrows():
        review = split_domains(row.get("review_only_domains", ""))
        result[row["state"]] = {
            "agency": row["agency"],
            "allowed_domains": list(dict.fromkeys(split_domains(row["allowed_domains"]) + review)),
            "review_domains": review,
            "entry_url": row["entry_url"],
        }
    return result


def is_allowed(url, allowed_domains):
    """True for http(s) URLs on an allowed domain or one of its subdomains.

    An entry with a path, like "eregulations.com/georgia", allows only that part of the site, so a
    publisher that hosts every state's guide is limited to the state being searched."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host, path = (parsed.hostname or "").lower(), parsed.path.lower()
    for entry in allowed_domains:
        domain, _, prefix = entry.lower().partition("/")
        if not (host == domain or host.endswith("." + domain)):
            continue
        prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
        if not prefix or path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def fetch(url, allowed_domains):
    """GET an allowed URL; the final URL after redirects must be allowed too."""
    global _last_request
    url = urldefrag(url).url
    if not is_allowed(url, allowed_domains):
        raise DisallowedURL(f"{url} is not on an allowed domain ({', '.join(allowed_domains)})")
    if url in _cache:
        return _cache[url]

    wait = REQUEST_DELAY - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()

    response = session.get(url, timeout=60)
    if response.status_code == 403:
        raise BlockedByBotProtection(f"{url} refused the request (403); the site may block automated clients")
    response.raise_for_status()
    if len(response.content) < BOT_CHALLENGE_MAX_BYTES and any(
        marker in response.content for marker in BOT_CHALLENGE_MARKERS
    ):
        raise BlockedByBotProtection(f"{url} returned a bot-protection challenge instead of the page")
    if not is_allowed(response.url, allowed_domains):
        raise DisallowedURL(f"{url} redirected to {response.url}, which is not on an allowed domain")

    _cache[url] = response
    return response


def is_pdf_response(response):
    # Same checks as process_url() in regional_regs_download.py
    content_type = response.headers.get("Content-Type", "").lower()
    return (
        "application/pdf" in content_type
        or urlparse(response.url).path.lower().endswith(".pdf")
        or response.content.startswith(b"%PDF-")
    )


def in_menu(element):
    return any(ancestor.tag in MENU_TAGS or ancestor.get("role") in MENU_ROLES for ancestor in element.iterancestors())


def list_links(url, allowed_domains, contains="", max_links=MAX_LINKS):
    """Links on an HTML page that stay on allowed domains, with their link text.

    Links in the page body come first and site-wide menu links last, so max_links cuts
    the menus. contains keeps only links whose text or URL includes it (case-insensitive),
    which keeps long navigation pages short.
    """
    response = fetch(url, allowed_domains)
    if is_pdf_response(response):
        raise ValueError(f"{url} is a PDF, not a web page; use inspect to read it")

    page = lxml.html.fromstring(response.content, base_url=response.url)
    page.make_links_absolute(response.url, resolve_base_href=True)

    links, seen, skipped = [], set(), 0
    for element in page.iter("a"):
        href = (element.get("href") or "").strip()
        if not href or href.lower().startswith(NON_PAGE_SCHEMES):
            continue
        href = urldefrag(href).url
        if href in seen or href == urldefrag(response.url).url:
            continue
        seen.add(href)

        if not is_allowed(href, allowed_domains):
            skipped += 1
            continue
        text = " ".join(element.text_content().split()) or element.get("title", "")
        if contains and contains.lower() not in f"{text} {href}".lower():
            continue
        links.append(
            {
                "text": text[:200],
                "url": href,
                "looks_like_pdf": urlparse(href).path.lower().endswith(".pdf"),
                "in_menu": in_menu(element),
            }
        )

    links.sort(key=lambda link: link["in_menu"])  # stable: page order within body and menus
    return {
        "page": response.url,
        "links": links[:max_links],
        "truncated": len(links) > max_links,
        "off_domain_links_skipped": skipped,
    }


def inspect_pdf(content):
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        pages = list(range(min(PREVIEW_PAGES, pdf.page_count)))
        # Markdown keeps headings and tables; header/footer=False drops running headers and page numbers
        preview = pymupdf4llm.to_markdown(pdf, pages=pages, header=False, footer=False)
        return {
            "page_count": pdf.page_count,
            "pdf_title": (pdf.metadata or {}).get("title", ""),
            "pdf_modified": (pdf.metadata or {}).get("modDate", ""),
            "preview": clean_pdf_text(preview),
        }


def inspect(url, allowed_domains, preview_chars=PREVIEW_CHARS):
    """What a document is: PDF or web page, its size, the years it mentions and its opening text."""
    response = fetch(url, allowed_domains)

    if is_pdf_response(response):
        info = {"source_type": "PDF", **inspect_pdf(response.content)}
        years_text = info["preview"]
    else:
        text = clean_text(extract_html(response.content, response.url))
        info = {"source_type": "HTML", "characters": len(text), "preview": text}
        years_text = text

    # Most mentioned years first; a current booklet names its season year over and over
    years = pd.Series(YEAR_RE.findall(years_text), dtype=str).value_counts()
    info["preview"] = info["preview"][:preview_chars]
    return {
        "url": url,
        "final_url": response.url,
        **info,
        "years_mentioned": years.head(5).to_dict(),
        "last_modified": response.headers.get("Last-Modified", ""),
        "bytes": len(response.content),
    }


def tools_for(state, agencies=None):
    """The agent's tools bound to one state's allowed domains.

    Errors come back as {"error": ...} so the model can read them and try something else.
    """
    agencies = agencies or load_agencies()
    allowed = agencies[state]["allowed_domains"]

    def list_page_links(url: str, contains: str = "") -> dict:
        """List the links on an official agency web page, with each link's text.

        Use this to browse from the agency's fishing page down to regulation documents.
        Only links on the agency's own domains are returned. Links in the page body come
        first; site-wide menu links come last and are marked in_menu.

        Args:
            url: The web page to read.
            contains: Optional word to filter links by (matched against link text and URL),
                e.g. "regulation" or "pdf". Leave empty to list all links.
        """
        try:
            return list_links(url, allowed, contains)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def inspect_document(url: str) -> dict:
        """Look at a PDF or web page to decide whether it is a current fishing regulation document.

        Returns whether it is a PDF or HTML page, its page count or length, the years it
        mentions most, its last-modified date and the first few thousand characters.

        Args:
            url: The PDF or web page to inspect.
        """
        try:
            return inspect(url, allowed)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    return [list_page_links, inspect_document]


if __name__ == "__main__":
    import json

    if len(sys.argv) < 3 or sys.argv[1] not in ("links", "inspect"):
        sys.exit(
            "usage: python discover_tools.py links <state> [url] [contains]\n"
            "       python discover_tools.py inspect <state> <url>"
        )
    command, state = sys.argv[1], sys.argv[2]
    agency = load_agencies()[state]
    url = sys.argv[3] if len(sys.argv) > 3 else agency["entry_url"]

    if command == "links":
        result = list_links(url, agency["allowed_domains"], sys.argv[4] if len(sys.argv) > 4 else "")
    else:
        result = inspect(url, agency["allowed_domains"])
    print(json.dumps(result, indent=2, ensure_ascii=False))
