#!/usr/bin/env python3
"""Empareja esta herramienta con tu cuenta de reMarkable (se hace una sola vez).

1. Entra en https://my.remarkable.com/device/browser/connect y copia el código
   de un solo uso (8 caracteres).
2. Ejecuta:  python scripts/emparejar.py [--region eu-west-1] [--param /remarkable/device-token]
3. Pega el código. El script pide a reMarkable un "device token" y lo guarda
   cifrado en AWS SSM Parameter Store (SecureString). No se guarda en disco.

Solo necesita Python 3 y credenciales de AWS (las mismas que usas con `sam deploy`).
Usa boto3 si está instalado; si no, la CLI `aws`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

AUTH_HOST = "https://webapp-prod.cloud.remarkable.engineering"
NEW_DEVICE_URL = f"{AUTH_HOST}/token/json/2/device/new"
NEW_USER_URL = f"{AUTH_HOST}/token/json/2/user/new"
CONNECT_URL = "https://my.remarkable.com/device/browser/connect"


def _post(url: str, body: dict | None, bearer: str | None = None) -> str:
    data = json.dumps(body).encode() if body is not None else b""
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {bearer or ''}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode().strip()


def get_device_token(code: str) -> str:
    # Mismo formato que usa rmapi (ddvk/rmapi, api/auth.go)
    body = {"code": code, "deviceDesc": "desktop-linux", "deviceID": str(uuid.uuid4())}
    return _post(NEW_DEVICE_URL, body)


def check_device_token(token: str) -> None:
    """Comprueba que el token sirve pidiendo un user token (no se guarda)."""
    _post(NEW_USER_URL, None, bearer=token)


def save_parameter(name: str, value: str, region: str | None) -> None:
    try:
        import boto3  # noqa: PLC0415

        kwargs = {"region_name": region} if region else {}
        boto3.client("ssm", **kwargs).put_parameter(
            Name=name, Value=value, Type="SecureString", Overwrite=True,
            Description="Device token del reMarkable (scripts/emparejar.py)",
        )
        return
    except ImportError:
        pass

    if not shutil.which("aws"):
        sys.exit("Necesito boto3 (pip install boto3) o la CLI de AWS (`aws`) para guardar el token.")
    cmd = ["aws", "ssm", "put-parameter", "--name", name, "--type", "SecureString",
           "--overwrite", "--value", value]
    if region:
        cmd += ["--region", region]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--param", default="/remarkable/device-token", help="nombre del parámetro SSM")
    ap.add_argument("--region", default=None, help="región de AWS (por defecto la de tu perfil)")
    ap.add_argument("--code", default=None, help="código de un solo uso (si no, se pide)")
    args = ap.parse_args()

    print(f"Abre {CONNECT_URL} y copia el código de un solo uso.")
    code = (args.code or input("Código (8 caracteres): ")).strip()
    if len(code) != 8:
        sys.exit("El código debe tener 8 caracteres.")

    try:
        token = get_device_token(code)
        if not token or len(token) < 20:
            sys.exit(f"Respuesta inesperada de reMarkable: {token!r}")
        check_device_token(token)
    except urllib.error.HTTPError as exc:
        sys.exit(f"reMarkable rechazó el código (HTTP {exc.code}). ¿Ha caducado? Genera otro y repite.")

    save_parameter(args.param, token, args.region)
    print(f"✓ Emparejado. Token guardado en SSM como {args.param} (SecureString).")


if __name__ == "__main__":
    main()
