"""Envoltorio mínimo de la CLI rmapi (fork mantenido ddvk/rmapi) para Lambda."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import boto3

RMAPI_BIN = os.environ.get("RMAPI_BIN", "/opt/bin/rmapi")
WORKDIR = Path(os.environ.get("RMAPI_WORKDIR", "/tmp/rmapi"))
CONFIG = WORKDIR / "rmapi.conf"


class RmapiError(Exception):
    pass


def _env() -> dict:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    return {
        **os.environ,
        "RMAPI_CONFIG": str(CONFIG),
        "HOME": str(WORKDIR),
        "XDG_CACHE_HOME": str(WORKDIR / "cache"),
        "XDG_CONFIG_HOME": str(WORKDIR / "config"),
    }


def ensure_config(param_name: str) -> None:
    """Escribe el config de rmapi con el device token de SSM.

    rmapi añade al mismo fichero el user token (caduca y lo renueva solo), así que
    si el contenedor de Lambda sigue caliente reutilizamos el fichero.
    """
    if CONFIG.exists():
        return
    token = boto3.client("ssm").get_parameter(Name=param_name, WithDecryption=True)["Parameter"]["Value"]
    WORKDIR.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(f"devicetoken: {token.strip()}\n")
    CONFIG.chmod(0o600)


def reset_config() -> None:
    CONFIG.unlink(missing_ok=True)


def run(*args: str, timeout: int = 90) -> str:
    """Ejecuta `rmapi -ni <args>` (-ni: nunca pide el código por teclado)."""
    proc = subprocess.run(
        [RMAPI_BIN, "-ni", *args],
        env=_env(), cwd=WORKDIR, capture_output=True, text=True, timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    output = (proc.stdout + proc.stderr).strip()
    print(f"rmapi {' '.join(args)} → rc={proc.returncode}: {output[-800:]}")
    if proc.returncode != 0:
        raise RmapiError(output[-800:] or f"rmapi salió con código {proc.returncode}")
    return output


def ensure_folder(folder: str) -> None:
    """Crea la carpeta (y sus padres) si no existe. `folder` es tipo /A/B."""
    parts = [p for p in folder.strip("/").split("/") if p]
    current = ""
    for part in parts:
        current = f"{current}/{part}"
        run("mkdir", current)  # si ya existe imprime "entry already exists" sin error


def upload(path: Path, folder: str) -> None:
    dest = "/" + folder.strip("/") if folder.strip("/") else "/"
    if dest != "/":
        ensure_folder(dest)
    out = run("put", str(path), dest, timeout=180)
    if "OK" not in out:
        raise RmapiError(f"Respuesta inesperada de rmapi put: {out[-400:]}")
