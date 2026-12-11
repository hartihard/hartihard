"""Eingabeprüfung für die Web-App: URLs und Download-Pfade."""
from __future__ import annotations

import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlsplit

# Für die Web-App: den "generic"-Extractor ausschließen, damit nur
# bekannte Plattform-Extractoren beliebige Seiten abrufen.
WEB_YDL_OPTS = {"allowed_extractors": ["default", "-generic"]}

ALLOWED_SCHEMES = {"http", "https"}
MAX_URL_LENGTH = 2048


class InvalidInput(ValueError):
    """Eingabe abgelehnt; die Meldung darf dem Client gezeigt werden."""


def _resolve(host: str) -> list[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise InvalidInput("Host nicht auflösbar") from exc
    return [ipaddress.ip_address(info[4][0].split("%", 1)[0]) for info in infos]


def validate_url(url: str) -> str:
    """Nur öffentliche http(s)-Ziele zulassen. Gibt die bereinigte URL zurück."""
    url = (url or "").strip()
    if not url:
        raise InvalidInput("Keine URL angegeben")
    if len(url) > MAX_URL_LENGTH:
        raise InvalidInput("URL zu lang")
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        has_credentials = bool(parts.username or parts.password)
        parts.port  # wirft ValueError bei ungültigem Port
    except ValueError as exc:
        raise InvalidInput("Ungültige URL") from exc
    if parts.scheme.lower() not in ALLOWED_SCHEMES or not hostname:
        raise InvalidInput("Nur http(s)-URLs erlaubt")
    if has_credentials:
        raise InvalidInput("URL mit Zugangsdaten nicht erlaubt")
    addresses = _resolve(hostname)
    if not addresses or not all(addr.is_global for addr in addresses):
        raise InvalidInput("Ziel nicht erlaubt")
    return url


def validate_download_dir(raw: str, home: Path | None = None) -> Path:
    """Download-Ordner muss unterhalb von $HOME liegen und darf nicht versteckt sein."""
    home = (home or Path.home()).resolve()
    if not raw or not isinstance(raw, str):
        raise InvalidInput("Kein Ordner angegeben")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = home / path
    path = path.resolve()
    try:
        rel = path.relative_to(home)
    except ValueError as exc:
        raise InvalidInput("Ordner muss im Home-Verzeichnis liegen") from exc
    if any(part.startswith(".") for part in rel.parts):
        raise InvalidInput("Versteckte Ordner sind nicht erlaubt")
    if "custom_nodes" in rel.parts:
        raise InvalidInput("Dieser Ordner ist nicht erlaubt")
    return path
