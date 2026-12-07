"""Detecção de IP local, certificado HTTPS autoassinado e geração de QR Code para celular."""

from __future__ import annotations

import datetime as dt
import ipaddress
import socket
from pathlib import Path

from config import DATA_DIR, ensure_dirs

CERTS_DIR = DATA_DIR / "certs"
CERT_FILE = CERTS_DIR / "local_cert.pem"
KEY_FILE = CERTS_DIR / "local_key.pem"


def get_lan_ip() -> str:
    """Descobre o IP principal da rede local (Wi-Fi / Ethernet)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


def ensure_local_https_cert() -> tuple[Path, Path] | None:
    """Gera (uma vez) certificado HTTPS local válido para localhost e IP da LAN."""
    ensure_dirs()
    CERTS_DIR.mkdir(parents=True, exist_ok=True)
    if CERT_FILE.exists() and KEY_FILE.exists():
        return CERT_FILE, KEY_FILE

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        lan_ip = get_lan_ip()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Grupo CPA"),
                x509.NameAttribute(NameOID.COMMON_NAME, "CPA Copilot Local"),
            ]
        )

        sans: list[x509.GeneralName] = [
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]
        try:
            if lan_ip != "127.0.0.1":
                sans.append(x509.IPAddress(ipaddress.ip_address(lan_ip)))
        except Exception:
            pass

        now = dt.datetime.now(dt.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .sign(key, hashes.SHA256())
        )

        KEY_FILE.write_bytes(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        CERT_FILE.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return CERT_FILE, KEY_FILE
    except Exception:
        return None


def make_qr_svg(url: str) -> str:
    """Gera QR Code SVG 100% offline em alto contraste (preto no branco) para leitura instantânea por qualquer câmera."""
    import io
    import segno

    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", xmldecl=False, scale=6, border=4, dark="#000000", light="#ffffff")
    return buf.getvalue().decode("utf-8")
