"""Descarga una página web y extrae el artículo limpio con Readability."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from lxml import html as lhtml
from readability import Document

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}
# Algunas webs (p. ej. Wikipedia) bloquean desde IPs de AWS a quien se hace pasar
# por navegador y piden un User-Agent que identifique la herramienta.
HONEST_USER_AGENT = "remarkable-articulos/1.0 (herramienta personal para leer artículos en un e-reader)"
MAX_PAGE_BYTES = 15 * 1024 * 1024

# Atributos donde las webs esconden la URL real de imágenes con lazy-loading.
LAZY_ATTRS = ("data-src", "data-lazy-src", "data-original", "data-url", "data-lazy")
LAZY_SRCSET_ATTRS = ("data-srcset", "data-lazy-srcset")

# Etiquetas que no queremos en el EPUB.
DROP_TAGS = (
    "script", "style", "noscript", "iframe", "form", "input", "button", "select",
    "textarea", "svg", "canvas", "video", "audio", "object", "embed", "link", "meta",
)
ALLOWED_ATTRS = {"href", "src", "alt", "title", "colspan", "rowspan", "lang", "dir"}


BLOCKED_TITLES = re.compile(
    r"^(just a moment|client challenge|attention required|access denied|"
    r"are you a robot|security check|captcha|403 forbidden|robot or human)",
    re.I,
)


class FetchError(Exception):
    pass


@dataclass
class Article:
    url: str
    title: str
    content_html: str  # fragmento HTML limpio (sin <html>/<body>)
    author: str | None = None
    site_name: str | None = None
    published: str | None = None
    language: str = "es"
    images: list[str] = field(default_factory=list)  # URLs absolutas en orden


@dataclass
class Fetched:
    url: str  # URL final tras redirecciones
    content_type: str
    body: bytes
    text: str | None = None


def fetch(url: str, timeout: int = 25) -> Fetched:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout, stream=True)
        if resp.status_code in (403, 429):
            resp.close()
            resp = requests.get(url, headers={**HEADERS, "User-Agent": HONEST_USER_AGENT},
                                timeout=timeout, stream=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise FetchError(f"No se pudo descargar {url}: {exc}") from exc

    chunks, total = [], 0
    for chunk in resp.iter_content(64 * 1024):
        total += len(chunk)
        if total > MAX_PAGE_BYTES:
            raise FetchError(f"La página supera {MAX_PAGE_BYTES // 1024 // 1024} MB")
        chunks.append(chunk)
    body = b"".join(chunks)

    ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
    fetched = Fetched(url=resp.url, content_type=ctype, body=body)
    if ctype != "application/pdf" and not body.startswith(b"%PDF"):
        # requests usa ISO-8859-1 por defecto si no hay charset; mejor detectarlo.
        if "charset" not in resp.headers.get("Content-Type", "").lower():
            resp.encoding = _sniff_charset(body) or resp.apparent_encoding
        fetched.text = body.decode(resp.encoding or "utf-8", errors="replace")
    return fetched


def _sniff_charset(body: bytes) -> str | None:
    m = re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', body[:4096], re.I)
    return m.group(1).decode("ascii") if m else None


def _best_from_srcset(srcset: str) -> str | None:
    """Elige la candidata más grande de un srcset (sin pasarse de ~1600px)."""
    best, best_w = None, -1
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        cand, w = bits[0], 0
        if len(bits) > 1:
            d = re.match(r"(\d+(?:\.\d+)?)([wx])", bits[1])
            if d:
                w = float(d.group(1)) * (1000 if d.group(2) == "x" else 1)
        if w > 1600 and best is not None:
            continue
        if w > best_w:
            best, best_w = cand, w
    return best


def _fix_lazy_images(doc: lhtml.HtmlElement) -> None:
    for img in doc.iter("img"):
        src = img.get("src", "")
        real = next((img.get(a) for a in LAZY_ATTRS if img.get(a)), None)
        if real and (not src or src.startswith("data:") or "placeholder" in src or "blank" in src):
            img.set("src", real)
        srcset = img.get("srcset") or next((img.get(a) for a in LAZY_SRCSET_ATTRS if img.get(a)), None)
        if srcset and (not img.get("src") or img.get("src", "").startswith("data:")):
            best = _best_from_srcset(srcset)
            if best:
                img.set("src", best)

    # <picture><source srcset=...><img></picture>: si la <img> no tiene src útil
    for pic in doc.iter("picture"):
        img = next(pic.iter("img"), None)
        if img is None or (img.get("src") and not img.get("src", "").startswith("data:")):
            continue
        for source in pic.iter("source"):
            best = _best_from_srcset(source.get("srcset", "") or source.get("data-srcset", ""))
            if best:
                img.set("src", best)
                break


def _unlink_headings(doc: lhtml.HtmlElement) -> None:
    """Readability descarta títulos con mucha densidad de enlaces, y muchos blogs
    envuelven cada <h2> en un enlace ancla (#seccion). Quitamos esos enlaces."""
    for a in doc.xpath("//h1//a|//h2//a|//h3//a|//h4//a|//h5//a|//h6//a"):
        a.drop_tag()


def _meta(doc: lhtml.HtmlElement, *names: str) -> str | None:
    for name in names:
        for attr in ("property", "name", "itemprop"):
            for el in doc.xpath(f'//meta[@{attr}="{name}"]'):
                val = (el.get("content") or "").strip()
                if val:
                    return val
    return None


def _jsonld(doc: lhtml.HtmlElement) -> list[dict]:
    out: list[dict] = []
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text_content())
        except (ValueError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop(0)
            if isinstance(item, dict):
                out.append(item)
                if isinstance(item.get("@graph"), list):
                    stack.extend(item["@graph"])
            elif isinstance(item, list):
                stack.extend(item)
    return out


def _names(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return _names(value.get("name"))
    if isinstance(value, list):
        return [n for v in value for n in _names(v)]
    return []


def _metadata(doc: lhtml.HtmlElement) -> dict:
    meta: dict = {}
    for item in _jsonld(doc):
        types = item.get("@type")
        types = types if isinstance(types, list) else [types]
        if not any(t and "Article" in str(t) or t in ("BlogPosting", "Report") for t in types):
            continue
        names = [n.strip() for n in _names(item.get("author")) if n and n.strip()]
        if names and "author" not in meta:
            meta["author"] = ", ".join(dict.fromkeys(names))
        if item.get("datePublished") and "published" not in meta:
            meta["published"] = str(item["datePublished"])
        if item.get("headline") and "title" not in meta:
            meta["title"] = str(item["headline"]).strip()
        pub = _names(item.get("publisher"))
        if pub and "site_name" not in meta:
            meta["site_name"] = pub[0]

    meta.setdefault("author", _meta(doc, "author", "article:author", "dc.creator", "parsely-author", "sailthru.author"))
    if meta.get("author", "") and meta["author"].startswith("http"):
        meta["author"] = None  # article:author a veces es una URL de perfil
    meta.setdefault("published", _meta(doc, "article:published_time", "datePublished", "date", "dc.date"))
    meta.setdefault("site_name", _meta(doc, "og:site_name", "application-name"))
    meta.setdefault("title", _meta(doc, "og:title", "twitter:title"))
    lang = doc.get("lang") or _meta(doc, "og:locale", "language") or "es"
    meta["language"] = re.split(r"[-_]", lang.strip())[0].lower() or "es"
    return meta


def _clean_fragment(fragment: str, base_url: str) -> tuple[str, list[str]]:
    root = lhtml.fragment_fromstring(fragment, create_parent="div")
    root.make_links_absolute(base_url, resolve_base_href=False, handle_failures="discard")

    for tag in DROP_TAGS:
        for el in root.xpath(f".//{tag}"):
            el.drop_tree()
    # Comentarios fuera
    for c in root.xpath(".//comment()"):
        c.getparent().remove(c)

    images: list[str] = []
    for img in list(root.iter("img")):
        src = img.get("src", "")
        w, h = img.get("width", ""), img.get("height", "")
        # width/height="0" es habitual en imágenes lazy de Next.js: no es tamaño real
        tiny = any(v.isdigit() and 0 < int(v) < 40 for v in (w, h))
        if not src.startswith(("http://", "https://")) or tiny:
            img.drop_tree()
            continue
        images.append(src)

    # <picture>/<source> ya resueltos: dejamos solo la <img>. drop_tag y no drop_tree
    # porque el parser HTML de libxml2 a veces anida la <img> dentro de <source>.
    for el in root.xpath(".//source|.//picture"):
        el.drop_tag()

    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for attr in list(el.attrib):
            if attr not in ALLOWED_ATTRS:
                del el.attrib[attr]
        if el.tag == "a" and not el.get("href", "").startswith(("http://", "https://", "mailto:")):
            el.attrib.pop("href", None)

    html_out = "".join(
        lhtml.tostring(child, encoding="unicode") if isinstance(child.tag, str) else ""
        for child in root
    )
    if root.text and root.text.strip():
        html_out = f"<p>{html.escape(root.text.strip())}</p>" + html_out
    return html_out, images


def extract(fetched: Fetched) -> Article:
    if not fetched.text:
        raise FetchError("La página no contiene HTML")
    page = lhtml.document_fromstring(fetched.text)
    _fix_lazy_images(page)
    _unlink_headings(page)
    meta = _metadata(page)

    prepared = lhtml.tostring(page, encoding="unicode")
    doc = Document(prepared, url=fetched.url)
    summary = doc.summary(html_partial=True)
    site_name = meta.get("site_name") or urlparse(fetched.url).netloc.removeprefix("www.")
    title = _strip_site_name((meta.get("title") or doc.short_title() or doc.title() or "").strip(), site_name)
    h1s = [re.sub(r"\s+", " ", h.text_content()).strip() for h in page.xpath("//h1")]
    if len(h1s) == 1 and len(h1s[0]) > 10 and h1s[0].lower() in title.lower():
        title = h1s[0]  # el <h1> suele ser el titular sin el nombre del medio
    if not title:
        title = urlparse(fetched.url).netloc
    if BLOCKED_TITLES.search(title):
        raise FetchError(f"La web devolvió una página anti-bots ({title!r}) en vez del artículo")

    content_html, images = _clean_fragment(summary, fetched.url)
    content_html = _drop_duplicate_title(content_html, title)
    text_len = len(lhtml.fragment_fromstring(content_html or "<p></p>", create_parent="div").text_content().strip())
    if text_len < 200:
        raise FetchError(
            "No se pudo extraer texto del artículo (¿requiere JavaScript, login o muro de pago?)"
        )

    return Article(
        url=fetched.url,
        title=title,
        content_html=content_html,
        author=meta.get("author"),
        site_name=site_name,
        published=meta.get("published"),
        language=meta.get("language") or "es",
        images=images,
    )


def _drop_duplicate_title(content_html: str, title: str) -> str:
    root = lhtml.fragment_fromstring(content_html or "<p></p>", create_parent="div")
    norm = lambda s: re.sub(r"\W+", " ", s).strip().lower()  # noqa: E731
    for h in root.xpath(".//h1|.//h2")[:1]:
        if norm(h.text_content()) == norm(title):
            h.drop_tree()
            return "".join(lhtml.tostring(c, encoding="unicode") for c in root)
    return content_html


def _strip_site_name(title: str, site_name: str | None) -> str:
    """'Medio — Titular' o 'Titular | Medio' → 'Titular'."""
    if not site_name or not title:
        return title
    site = re.escape(site_name.strip())
    for pat in (rf"^\s*{site}\s*[-—–|:·»]\s*(.+)$", rf"^(.+?)\s*[-—–|:·«]\s*{site}\s*$"):
        m = re.match(pat, title, re.I)
        if m and len(m.group(1)) > 10:
            return m.group(1).strip()
    return title
