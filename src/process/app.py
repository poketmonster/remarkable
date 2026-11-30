"""Lambda 'process': URL → artículo limpio → EPUB → reMarkable (rmapi).

Se invoca de forma asíncrona desde 'ingest'. Si lanza una excepción, Lambda
reintenta (MaximumRetryAttempts) y al final manda el evento a la DLQ.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

import rmapi
from epubgen import build_epub, safe_filename
from extract import FetchError, extract, fetch

DEFAULT_FOLDER = os.environ.get("DEFAULT_FOLDER", "/Artículos")
TOKEN_PARAM = os.environ.get("DEVICE_TOKEN_PARAM", "/remarkable/device-token")


def handler(event, context):
    url = event["url"]
    folder = event.get("folder") or DEFAULT_FOLDER
    print(f"Procesando {url} → {folder}")

    fetched = fetch(url)
    if fetched.text is None:  # PDF: se sube tal cual
        name = safe_filename(Path(fetched.url.split("?")[0]).stem or "Documento")
        data, ext, title = fetched.body, "pdf", name
    else:
        try:
            article = extract(fetched)
        except FetchError as exc:
            # Contenido no extraíble: reintentar no ayuda. Lo registramos y
            # relanzamos para que acabe en la DLQ y lo veas.
            print(f"Extracción fallida: {exc}")
            raise
        data, ext, title = build_epub(article), "epub", article.title

    rmapi.ensure_config(TOKEN_PARAM)
    with tempfile.TemporaryDirectory() as tmp:
        name = safe_filename(title)
        path = Path(tmp) / f"{name}.{ext}"
        path.write_bytes(data)
        try:
            rmapi.upload(path, folder)
        except rmapi.RmapiError as exc:
            msg = str(exc)
            if "already exists" in msg:
                # Ya hay un documento con ese nombre: subimos con sufijo de fecha
                path = path.rename(Path(tmp) / f"{name} ({datetime.now():%Y-%m-%d %H%M}).{ext}")
                rmapi.upload(path, folder)
            else:
                # Token caducado o config corrupta: la próxima vez se regenera
                rmapi.reset_config()
                raise

    print(f"Subido: {path.name} ({len(data) // 1024} KB) a {folder}")
    return {"ok": True, "title": title, "folder": folder, "file": path.name}
