import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit
from fastapi import HTTPException
from .config import settings

async def ensure_allowed_url(url: str) -> str:
    p = urlsplit(url)
    if p.scheme not in {"http", "https"} or not p.hostname:
        raise HTTPException(status_code=400, detail="Only http/https URLs are allowed")

    if settings.allow_private_upstreams:
        return url

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.run_in_executor(
            None,
            lambda: socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM),
        )
    except socket.gaierror:
        raise HTTPException(status_code=400, detail="Upstream host could not be resolved")

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise HTTPException(status_code=400, detail="Private/internal upstream URLs are blocked")

    return url
