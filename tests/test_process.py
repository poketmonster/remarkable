import io
import os
import stat
import zipfile

import pytest

import app as process_app
import rmapi
from epubgen import build_epub, safe_filename
from extract import FetchError, Fetched, _best_from_srcset, _strip_site_name, extract, fetch


def test_extract_article(site):
    art = extract(fetch(f"{site}/articulo.html"))
    assert art.title == "Las tabletas de tinta electrónica ganan terreno"
    assert art.author == "Lucía Pérez, Jorge Ruiz"
    assert art.site_name == "El Diario Ficticio"
    assert art.language == "es"
    assert art.published.startswith("2026-11-28")
    # Menús, barra lateral, pie, scripts e iframes fuera
    for junk in ("Lo más leído", "Aviso legal", "tracking", "<iframe", "<script"):
        assert junk not in art.content_html
    # El <h2> con enlace ancla se conserva como título
    assert "<h2>El mercado crece</h2>" in art.content_html
    # Imagen lazy (data-src) y <picture> recuperadas con URL absoluta
    assert f"{site}/img/foto.webp" in art.images
    assert f"{site}/img/grafico.png" in art.images


def test_build_epub(site):
    art = extract(fetch(f"{site}/articulo.html"))
    data = build_epub(art)
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    assert names[0] == "mimetype" and z.read("mimetype") == b"application/epub+zip"
    xhtml = z.read("EPUB/article.xhtml").decode()
    assert "<h1>Las tabletas de tinta electrónica ganan terreno</h1>" in xhtml
    assert xhtml.count("<h1>") == 1  # el título duplicado del artículo se quita
    assert "Lucía Pérez, Jorge Ruiz · El Diario Ficticio · 28/11/2026" in xhtml
    imgs = [n for n in names if n.startswith("EPUB/images/")]
    assert sorted(imgs) == ["EPUB/images/img001.jpg", "EPUB/images/img002.png"]  # el píxel no
    assert 'src="images/img001.jpg"' in xhtml and 'src="images/img002.png"' in xhtml


def test_extract_rejects_empty_and_challenge_pages():
    with pytest.raises(FetchError):
        extract(Fetched(url="https://x.test/a", content_type="text/html",
                        body=b"", text="<html><body><p>Hola</p></body></html>"))
    page = "<html><head><title>Just a moment...</title></head><body>" + "<p>espera</p>" * 200 + "</body></html>"
    with pytest.raises(FetchError, match="anti-bots"):
        extract(Fetched(url="https://x.test/a", content_type="text/html", body=b"", text=page))


def test_helpers():
    assert _strip_site_name("El Diario | Titular de la noticia", "El Diario") == "Titular de la noticia"
    assert _strip_site_name("Titular de la noticia - El Diario", "El Diario") == "Titular de la noticia"
    assert _best_from_srcset("a.jpg 320w, b.jpg 1024w, c.jpg 3000w") == "b.jpg"
    assert safe_filename('¿Qué es "esto"? a/b: c') == "¿Qué es esto a b c"
    assert safe_filename("") == "Artículo"
    assert len(safe_filename("palabra " * 50)) <= 90


@pytest.fixture
def fake_rmapi(tmp_path, monkeypatch):
    """Sustituye rmapi por un script que registra las llamadas."""
    log = tmp_path / "calls.log"
    exists_flag = tmp_path / "exists_once"
    script = tmp_path / "rmapi"
    script.write_text(f"""#!/bin/sh
echo "$@" >> "{log}"
test -n "$RMAPI_CONFIG" && grep -q devicetoken "$RMAPI_CONFIG" || {{ echo "no config" >&2; exit 1; }}
case "$2" in
  mkdir) echo "entry already exists"; exit 0;;
  put)
    if [ -f "{exists_flag}" ]; then rm "{exists_flag}"; echo "Error: entry already exists (use --force to recreate)" >&2; exit 1; fi
    echo "uploading: [$3]...OK"; exit 0;;
esac
""")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(rmapi, "RMAPI_BIN", str(script))
    monkeypatch.setattr(rmapi, "WORKDIR", tmp_path / "work")
    monkeypatch.setattr(rmapi, "CONFIG", tmp_path / "work" / "rmapi.conf")

    def fake_config(param):
        rmapi.WORKDIR.mkdir(parents=True, exist_ok=True)
        rmapi.CONFIG.write_text("devicetoken: abc\n")

    monkeypatch.setattr(rmapi, "ensure_config", fake_config)
    return log, exists_flag


def test_handler_uploads_epub(site, fake_rmapi):
    log, _ = fake_rmapi
    res = process_app.handler({"url": f"{site}/articulo.html", "folder": "/Lectura/Web"}, None)
    assert res["file"] == "Las tabletas de tinta electrónica ganan terreno.epub"
    calls = log.read_text().splitlines()
    assert calls[0] == "-ni mkdir /Lectura"
    assert calls[1] == "-ni mkdir /Lectura/Web"
    assert calls[2].startswith("-ni put ") and calls[2].endswith(".epub /Lectura/Web")


def test_handler_default_folder_and_duplicate_name(site, fake_rmapi):
    log, exists_flag = fake_rmapi
    exists_flag.write_text("1")
    res = process_app.handler({"url": f"{site}/articulo.html"}, None)
    assert res["folder"] == "/Artículos"
    assert res["file"].startswith("Las tabletas de tinta electrónica ganan terreno (")
    puts = [c for c in log.read_text().splitlines() if " put " in c]
    assert len(puts) == 2


def test_handler_pdf_passthrough(site, fake_rmapi):
    log, _ = fake_rmapi
    res = process_app.handler({"url": f"{site}/doc.pdf"}, None)
    assert res["file"] == "doc.pdf"


def test_handler_rmapi_failure_raises(site, fake_rmapi, monkeypatch):
    monkeypatch.setattr(rmapi, "ensure_config", lambda p: None)  # sin config → el script falla
    with pytest.raises(rmapi.RmapiError):
        process_app.handler({"url": f"{site}/articulo.html"}, None)
    assert not os.path.exists(rmapi.CONFIG)


def test_fetch_retries_with_honest_user_agent(monkeypatch):
    import extract

    seen = []

    class Resp:
        def __init__(self, status):
            self.status_code, self.url = status, "https://x.test/a"
            self.headers = {"Content-Type": "text/html; charset=utf-8"}
            self.encoding = "utf-8"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise extract.requests.HTTPError(str(self.status_code))

        def iter_content(self, n):
            yield b"<html><body>ok</body></html>"

        def close(self):
            pass

    def fake_get(url, headers, **kw):
        seen.append(headers["User-Agent"])
        return Resp(429 if len(seen) == 1 else 200)

    monkeypatch.setattr(extract.requests, "get", fake_get)
    assert "ok" in extract.fetch("https://x.test/a").text
    assert seen == [extract.USER_AGENT, extract.HONEST_USER_AGENT]
