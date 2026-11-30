"""Lambda 'ingest' (Function URL): valida token + URL y lanza 'process' en asíncrono.

Acepta:
  * POST JSON  {"url": "...", "folder": "/Opcional"}  (o {"text": "..."} con la URL dentro)
  * POST texto plano / form-urlencoded con la URL (o un texto que la contenga)
  * GET ?url=...&folder=...  (para el bookmarklet; responde con una página HTML)
`folder` también puede ir en la query string. Con `Accept: text/plain` la respuesta
es solo el mensaje (cómodo para mostrarlo como aviso en Android).
El token va en la cabecera `Authorization: Bearer <token>`, en `X-Token` o en `?token=`.
"""

from __future__ import annotations

import base64
import hmac
import html
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import boto3

API_TOKEN = os.environ["API_TOKEN"]
PROCESS_FUNCTION = os.environ["PROCESS_FUNCTION"]
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
FOLDER_RE = re.compile(r"^/?[^\x00-\x1f]{1,200}$")

_lambda = boto3.client("lambda")


def _response(status: int, payload: dict, fmt: str = "json") -> dict:
    if fmt == "text":  # p. ej. HTTP Shortcuts en Android lo muestra como aviso
        return {"statusCode": status, "headers": {"Content-Type": "text/plain; charset=utf-8"},
                "body": payload["message"]}
    if fmt == "html":
        color = "#1a7f37" if payload.get("ok") else "#b42318"
        body = (
            "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Enviar a reMarkable</title></head>"
            "<body style='font-family:system-ui,sans-serif;padding:2em;text-align:center'>"
            f"<h2 style='color:{color}'>{html.escape(payload['message'])}</h2>"
            f"<p style='color:#555;word-break:break-all'>{html.escape(payload.get('url', ''))}</p>"
            "<script>setTimeout(function(){window.close()},2500)</script>"
            "</body></html>"
        )
        return {"statusCode": status, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": body}
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def _form_page(token: str) -> dict:
    """Página sin JavaScript para pegar una URL (útil si el navegador bloquea scripts).
    Se guarda como marcador normal: https://.../?token=XXX"""
    t = html.escape(token, quote=True)
    body = (
        "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Enviar a reMarkable</title></head>"
        "<body style='font-family:system-ui,sans-serif;max-width:40em;margin:2em auto;padding:0 1em'>"
        "<h2>Enviar a reMarkable</h2>"
        "<form method='get' action=''>"
        f"<input type='hidden' name='token' value='{t}'>"
        "<p><label>URL del artículo<br>"
        "<input name='url' type='url' required autofocus style='width:100%;padding:.5em;font-size:1em'></label></p>"
        "<p><label>Carpeta (opcional)<br>"
        "<input name='folder' placeholder='/Artículos' style='width:100%;padding:.5em;font-size:1em'></label></p>"
        "<p><button type='submit' style='padding:.6em 1.4em;font-size:1em'>Enviar</button></p>"
        "</form></body></html>"
    )
    return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": body}


def _parse(event: dict) -> tuple[dict, str | None]:
    """Devuelve (campos, token) a partir de query string, cabeceras y cuerpo."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    fields: dict = {k: v for k, v in (event.get("queryStringParameters") or {}).items()}

    body = event.get("body") or ""
    if body and event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", errors="replace")
    ctype = headers.get("content-type", "")
    if body:
        if "json" in ctype or body.lstrip().startswith("{"):
            try:
                data = json.loads(body)
                if isinstance(data, dict):
                    fields.update({k: v for k, v in data.items() if isinstance(v, str)})
            except ValueError:
                fields.setdefault("text", body)
        elif "x-www-form-urlencoded" in ctype:
            fields.update({k: v[0] for k, v in parse_qs(body).items()})
            fields.setdefault("text", body)  # p. ej. `curl -d https://...` sin clave
        else:
            fields.setdefault("text", body)

    token = None
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    token = token or headers.get("x-token") or fields.pop("token", None)
    fields.pop("token", None)
    return fields, token


def _find_url(fields: dict) -> str | None:
    """La URL puede venir sola o dentro de un texto compartido ('Título https://...')."""
    for key in ("url", "text", "link"):
        value = (fields.get(key) or "").strip()
        m = URL_RE.search(value)
        if m:
            return m.group(0).rstrip(").,;]")
    return None


def handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "POST").upper()
    accept = {k.lower(): v for k, v in (event.get("headers") or {}).items()}.get("accept", "")
    fmt = "html" if method == "GET" else "text" if accept.startswith("text/plain") else "json"
    fields, token = _parse(event)

    if not token or not hmac.compare_digest(token.encode(), API_TOKEN.encode()):
        return _response(401, {"ok": False, "message": "Token incorrecto"}, fmt)

    url = _find_url(fields)
    if not url and method == "GET" and not any(fields.get(k) for k in ("url", "text", "link")):
        return _form_page(token)
    if not url:
        return _response(400, {"ok": False, "message": "No se encontró ninguna URL"}, fmt)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return _response(400, {"ok": False, "message": "URL no válida", "url": url}, fmt)

    folder = (fields.get("folder") or "").strip() or None
    if folder:
        if not FOLDER_RE.match(folder) or ".." in folder:
            return _response(400, {"ok": False, "message": "Carpeta no válida"}, fmt)
        folder = "/" + folder.strip("/")

    payload = {
        "url": url,
        "folder": folder,
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    _lambda.invoke(
        FunctionName=PROCESS_FUNCTION,
        InvocationType="Event",
        Payload=json.dumps(payload).encode(),
    )
    print(f"Encolado: {payload}")
    return _response(202, {"ok": True, "message": "Enviado al reMarkable ✓", "url": url}, fmt)
