"""Genera un EPUB a partir de un Article, con las imágenes incrustadas."""

from __future__ import annotations

import html
import io
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from ebooklib import epub
from lxml import html as lhtml
from PIL import Image

from extract import HEADERS, Article

MAX_IMAGES = 40
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_SIDE = 1400  # la pantalla del reMarkable 2 mide 1404x1872
MIN_IMAGE_SIDE = 40

CSS = """
body { font-family: serif; line-height: 1.45; margin: 0 3%; }
h1 { font-size: 1.6em; line-height: 1.2; margin: 0.4em 0; }
h2 { font-size: 1.3em; } h3 { font-size: 1.15em; }
.byline { font-size: 0.85em; color: #444; margin-bottom: 1.2em; }
.byline a { color: #444; }
img { max-width: 100%; height: auto; display: block; margin: 0.8em auto; }
figure { margin: 1em 0; } figcaption { font-size: 0.8em; color: #555; text-align: center; }
blockquote { margin: 1em 1.5em; font-style: italic; }
pre, code { font-family: monospace; font-size: 0.85em; white-space: pre-wrap; }
table { border-collapse: collapse; } td, th { border: 1px solid #999; padding: 0.2em 0.4em; }
"""


def _download_image(url: str) -> tuple[bytes, str] | None:
    """Descarga y normaliza una imagen a JPEG/PNG. Devuelve (datos, extensión) o None."""
    try:
        resp = requests.get(url, headers={**HEADERS, "Accept": "image/*"}, timeout=12, stream=True)
        resp.raise_for_status()
        data = resp.raw.read(MAX_IMAGE_BYTES + 1, decode_content=True)
        if len(data) > MAX_IMAGE_BYTES:
            return None
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:  # noqa: BLE001 - una imagen rota no debe tumbar el artículo
        return None

    if min(img.size) < MIN_IMAGE_SIDE:
        return None
    if getattr(img, "is_animated", False):
        img.seek(0)
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE * 3))

    out = io.BytesIO()
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        img.convert("RGBA").save(out, "PNG", optimize=True)
        return out.getvalue(), "png"
    img.convert("RGB").save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue(), "jpg"


def _format_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%d/%m/%Y")
    except ValueError:
        return value[:10]


def build_epub(article: Article) -> bytes:
    book = epub.EpubBook()
    book.set_identifier(f"urn:uuid:{uuid.uuid4()}")
    book.set_title(article.title)
    book.set_language(article.language)
    if article.author:
        book.add_author(article.author)
    if article.site_name:
        book.add_metadata("DC", "publisher", article.site_name)
    book.add_metadata("DC", "source", article.url)
    if article.published:
        book.add_metadata("DC", "date", article.published)

    # Imágenes: descarga en paralelo y reescribe los src
    content = lhtml.fragment_fromstring(article.content_html or "<p></p>", create_parent="div")
    imgs = list(content.iter("img"))
    urls = list(dict.fromkeys(i.get("src") for i in imgs))[:MAX_IMAGES]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(urls, pool.map(_download_image, urls)))

    local_names: dict[str, str] = {}
    for n, url in enumerate(urls, 1):
        res = results.get(url)
        if not res:
            continue
        data, ext = res
        name = f"images/img{n:03d}.{ext}"
        book.add_item(epub.EpubImage(
            uid=f"img{n}", file_name=name,
            media_type="image/png" if ext == "png" else "image/jpeg", content=data,
        ))
        local_names[url] = name

    for img in imgs:
        name = local_names.get(img.get("src"))
        if name:
            img.set("src", name)
            img.set("alt", img.get("alt", ""))
        else:
            img.drop_tree()

    body = "".join(lhtml.tostring(c, encoding="unicode") for c in content)
    if content.text and content.text.strip():
        body = f"<p>{html.escape(content.text.strip())}</p>" + body

    byline_parts = [p for p in (article.author, article.site_name, _format_date(article.published)) if p]
    byline = " · ".join(html.escape(p) for p in byline_parts)
    header = (
        f"<h1>{html.escape(article.title)}</h1>"
        f'<p class="byline">{byline}{"<br/>" if byline else ""}'
        f'<a href="{html.escape(article.url, quote=True)}">{html.escape(_short_url(article.url))}</a></p>'
    )

    css = epub.EpubItem(uid="style", file_name="style.css", media_type="text/css", content=CSS)
    book.add_item(css)
    chapter = epub.EpubHtml(title=article.title, file_name="article.xhtml", lang=article.language)
    chapter.content = f"<html><body>{header}{body}</body></html>"
    chapter.add_item(css)
    book.add_item(chapter)

    book.toc = [epub.Link("article.xhtml", article.title, "article")]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [chapter]

    out = io.BytesIO()
    epub.write_epub(out, book)
    return out.getvalue()


def _short_url(url: str) -> str:
    short = re.sub(r"^https?://(www\.)?", "", url)
    return short if len(short) <= 70 else short[:67] + "…"


def safe_filename(title: str, max_len: int = 90) -> str:
    """Nombre de documento seguro para rmapi (sin / ni caracteres raros)."""
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > max_len:
        name = name[:max_len].rsplit(" ", 1)[0].rstrip(" .,;:-")
    return name or "Artículo"
