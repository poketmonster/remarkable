#!/usr/bin/env python3
"""Prueba en local la extracción + generación de EPUB (sin subir nada).

Uso:
    pip install -r src/process/requirements.txt
    python scripts/probar_local.py https://ejemplo.com/articulo [...]  [-o salida/]
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "process"))

from epubgen import build_epub, safe_filename  # noqa: E402
from extract import extract, fetch  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="+")
    ap.add_argument("-o", "--out", default="salida", help="carpeta de salida (por defecto ./salida)")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for url in args.urls:
        t0 = time.time()
        try:
            fetched = fetch(url)
            if fetched.text is None:
                print(f"[PDF] {url} → se subiría tal cual ({len(fetched.body) // 1024} KB)")
                continue
            article = extract(fetched)
            data = build_epub(article)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[ERROR] {url}: {exc}")
            continue
        path = out / f"{safe_filename(article.title)}.epub"
        path.write_bytes(data)
        print(
            f"[OK] {article.title!r} | autor={article.author!r} | web={article.site_name!r} | "
            f"lang={article.language} | imágenes={len(article.images)} | "
            f"{len(data) // 1024} KB | {time.time() - t0:.1f}s → {path}"
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
