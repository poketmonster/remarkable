import base64
import importlib.util
import json
import os

import pytest

from conftest import ROOT

TOKEN = "t" * 32


@pytest.fixture
def ingest(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setenv("PROCESS_FUNCTION", "process-fn")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    spec = importlib.util.spec_from_file_location("ingest_app", ROOT / "src" / "ingest" / "app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    calls = []

    class FakeLambda:
        def invoke(self, **kw):
            calls.append(kw)

    mod._lambda = FakeLambda()
    mod.calls = calls
    return mod


def ev(method="POST", body=None, headers=None, qs=None, b64=False):
    if body is not None and b64:
        body = base64.b64encode(body.encode()).decode()
    return {
        "requestContext": {"http": {"method": method}},
        "headers": headers or {},
        "queryStringParameters": qs,
        "body": body,
        "isBase64Encoded": b64,
    }


def payload(mod):
    assert len(mod.calls) == 1
    call = mod.calls[0]
    assert call["InvocationType"] == "Event" and call["FunctionName"] == "process-fn"
    return json.loads(call["Payload"])


def test_post_json_with_bearer(ingest):
    r = ingest.handler(ev(body=json.dumps({"url": "https://ej.com/a?b=1", "folder": "Lectura"}),
                          headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}), None)
    assert r["statusCode"] == 202
    p = payload(ingest)
    assert p["url"] == "https://ej.com/a?b=1" and p["folder"] == "/Lectura"


def test_android_share_text_with_title(ingest):
    """Android comparte a menudo 'Título del artículo https://...'."""
    body = "Un titular interesante - El Medio\nhttps://elmedio.es/noticia/123."
    r = ingest.handler(ev(body=body, headers={"x-token": TOKEN, "content-type": "text/plain"}, b64=True), None)
    assert r["statusCode"] == 202
    assert payload(ingest)["url"] == "https://elmedio.es/noticia/123"
    assert payload(ingest)["folder"] is None


def test_form_urlencoded(ingest):
    r = ingest.handler(ev(body=f"url=https%3A%2F%2Fej.com%2Fx&token={TOKEN}",
                          headers={"content-type": "application/x-www-form-urlencoded"}), None)
    assert r["statusCode"] == 202


def test_get_bookmarklet_returns_html(ingest):
    r = ingest.handler(ev("GET", qs={"url": "https://ej.com/x", "token": TOKEN}), None)
    assert r["statusCode"] == 202
    assert r["headers"]["Content-Type"].startswith("text/html")
    assert "Enviado" in r["body"]


@pytest.mark.parametrize("token", [None, "malo", TOKEN + "x"])
def test_bad_token(ingest, token):
    qs = {"url": "https://ej.com/x"}
    if token:
        qs["token"] = token
    r = ingest.handler(ev("POST", qs=qs), None)
    assert r["statusCode"] == 401 and not ingest.calls


@pytest.mark.parametrize("body", ['{"url": "ftp://x"}', '{"url": "no es url"}', "{}"])
def test_bad_url(ingest, body):
    r = ingest.handler(ev(body=body, headers={"x-token": TOKEN}), None)
    assert r["statusCode"] == 400 and not ingest.calls


def test_bad_folder(ingest):
    r = ingest.handler(ev(body=json.dumps({"url": "https://ej.com", "folder": "/a/../b"}),
                          headers={"x-token": TOKEN}), None)
    assert r["statusCode"] == 400


def test_plain_text_response_and_folder_in_query(ingest):
    r = ingest.handler(ev(body="https://ej.com/x", qs={"folder": "/Trabajo"},
                          headers={"x-token": TOKEN, "accept": "text/plain"}), None)
    assert r["statusCode"] == 202
    assert r["body"] == "Enviado al reMarkable ✓"
    assert payload(ingest)["folder"] == "/Trabajo"


def test_curl_default_form_content_type(ingest):
    r = ingest.handler(ev(body="https://ej.com/a-b", headers={
        "x-token": TOKEN, "content-type": "application/x-www-form-urlencoded"}), None)
    assert r["statusCode"] == 202 and payload(ingest)["url"] == "https://ej.com/a-b"


def test_get_without_url_shows_form(ingest):
    r = ingest.handler(ev("GET", qs={"token": TOKEN}), None)
    assert r["statusCode"] == 200 and "<form" in r["body"] and TOKEN in r["body"]
    assert not ingest.calls
    # sin token no se enseña el formulario
    assert ingest.handler(ev("GET", qs={}), None)["statusCode"] == 401
