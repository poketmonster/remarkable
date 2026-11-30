import functools
import http.server
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "process"))
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def site(tmp_path_factory):
    """Servidor HTTP local con el artículo de prueba y sus imágenes."""
    root = tmp_path_factory.mktemp("site")
    (root / "img").mkdir()
    Image.new("RGB", (2400, 1600), (200, 80, 40)).save(root / "img" / "foto.webp")
    Image.new("RGBA", (800, 600), (0, 0, 255, 128)).save(root / "img" / "grafico.png")
    Image.new("RGB", (1, 1)).save(root / "img" / "pixel.gif")
    (root / "articulo.html").write_bytes((FIXTURES / "articulo.html").read_bytes())
    (root / "doc.pdf").write_bytes(b"%PDF-1.4\n%fake\n")

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
