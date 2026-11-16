"""TLS: certificado local (LAN) ou arquivos Let's Encrypt / Caddy (nuvem).

Navegadores só dão acesso a `getUserMedia` em contexto seguro. `localhost` conta
como seguro; `http://192.168.x.x` não. Na LAN o Infinite gera um certificado
autoassinado. Na nuvem o Caddy (Let's Encrypt) termina o TLS; se o uvicorn
precisar de certificado próprio, use INFINITE_TLS_CERT e INFINITE_TLS_KEY.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def cloud_cert() -> tuple[Path, Path, bool] | None:
    """Certificado já emitido (Let's Encrypt / volume). None = gerar o local."""
    cert = os.environ.get("INFINITE_TLS_CERT", "").strip()
    key = os.environ.get("INFINITE_TLS_KEY", "").strip()
    if cert and key and Path(cert).is_file() and Path(key).is_file():
        return Path(cert), Path(key), False
    return None


def public_url(scheme: str, host: str, port: int, pair_code: str, hide_port: bool = False) -> str:
    default = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    origin = f"{scheme}://{host}" if hide_port or default else f"{scheme}://{host}:{port}"
    return f"{origin}/?code={pair_code}"


def lan_ip() -> str:
    """IP da interface que fala com o mundo (sem enviar pacote de verdade)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def local_ips() -> list[str]:
    ips = {"127.0.0.1", lan_ip()}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ips)


def ensure_cert(directory: Path) -> tuple[Path, Path, bool]:
    """Gera (ou reutiliza) cert.pem/key.pem. Retorna (cert, key, criado_agora)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    cert_path = directory / "cert.pem"
    key_path = directory / "key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path, False

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    hostname = socket.gethostname()
    names: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.DNSName(hostname),
    ]
    for ip in local_ips():
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            continue

    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "Infinite Local"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Infinite"),
        ]
    )
    now = dt.datetime.now(dt.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path, True
