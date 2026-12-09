import re
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse

from .netguard import ensure_allowed_url
from .security import encrypt_text

HLS_TYPES = {
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
}

MPEGTS_TYPES = {
    "video/mp2t",
    "video/mpegts",
    "application/mp2t",
}

URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

def _request_headers(extra_headers: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"User-Agent": "HotelIPTV-Gateway/0.3.1"}
    if extra_headers:
        for key, value in extra_headers.items():
            if key in {"User-Agent", "Referer", "Origin"} and value:
                headers[key] = value
    return headers

def _is_hls(url: str, content_type: str) -> bool:
    ct = content_type.split(";", 1)[0].strip().lower()
    return url.lower().split("?", 1)[0].endswith(".m3u8") or ct in HLS_TYPES

def _looks_like_mpegts(sample: bytes) -> bool:
    if len(sample) < 188 * 3:
        return False
    # MPEG-TS sync byte should recur at 188-byte packet intervals.
    for start in range(min(188, len(sample))):
        if start + 376 < len(sample):
            if sample[start] == 0x47 and sample[start + 188] == 0x47 and sample[start + 376] == 0x47:
                return True
    return False

def _detect_type(url: str, content_type: str, sample: bytes) -> str:
    ct = content_type.split(";", 1)[0].strip().lower()
    clean = url.lower().split("?", 1)[0]

    if _is_hls(url, content_type) or sample.lstrip().startswith(b"#EXTM3U"):
        return "hls"
    if ct in MPEGTS_TYPES or clean.endswith((".ts", ".mpegts")) or _looks_like_mpegts(sample):
        return "mpegts"
    if ct.startswith("video/mp4") or clean.endswith((".mp4", ".m4v")) or b"ftyp" in sample[:64]:
        return "file"
    if ct.startswith("video/webm") or clean.endswith(".webm"):
        return "file"
    return "direct"

def _proxy_token(url: str) -> str:
    return encrypt_text(url)

def telewebion_hls(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == "ncdn.telewebion.ir"
        and re.fullmatch(r"/(?:tv1|tv3|irinn|nasim|mostanad|varzesh)/live/playlist[.]m3u8", parts.path) is not None
        and not parts.query
        and not parts.fragment
    )

def _telewebion_cdn(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and re.fullmatch(r"live-aburayhan11[0-9]{2}[.]telewebion[.]ir", parts.netloc) is not None

def rewrite_hls(text: str, base_url: str, channel_id: int) -> str:
    out = []
    for raw in text.splitlines():
        line = raw.strip()

        if line.startswith("EXT-X-VERSION:") and _telewebion_cdn(base_url):
            out.append("#" + line)
        elif line.startswith("#") and 'URI="' in line:
            def repl(match):
                absolute = urljoin(base_url, match.group(1))
                token = _proxy_token(absolute)
                return f'URI="/hls/{channel_id}?u={token}"'
            out.append(URI_ATTR_RE.sub(repl, raw))
        elif line and not line.startswith("#"):
            absolute = urljoin(base_url, line)
            token = _proxy_token(absolute)
            out.append(f"/hls/{channel_id}?u={token}")
        else:
            out.append(raw)
    return "\n".join(out) + "\n"

async def probe_url(url: str, headers: dict[str, str] | None = None) -> dict:
    await ensure_allowed_url(url)
    timeout = httpx.Timeout(12.0, connect=8.0, read=8.0, write=8.0, pool=8.0)

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=timeout,
        headers=_request_headers(headers),
    ) as client:
        async with client.stream("GET", url) as response:
            if response.status_code >= 400:
                raise HTTPException(status_code=502, detail=f"Upstream returned HTTP {response.status_code}")

            sample = bytearray()
            async for chunk in response.aiter_bytes():
                sample.extend(chunk)
                if len(sample) >= 64 * 1024:
                    break

            final_url = str(response.url)
            content_type = response.headers.get("content-type", "application/octet-stream")
            engine = _detect_type(final_url, content_type, bytes(sample))

            return {
                "engine": engine,
                "content_type": content_type.split(";", 1)[0].strip().lower(),
            }

async def proxy_url(url: str, channel_id: int, headers: dict[str, str] | None = None):
    await ensure_allowed_url(url)

    client = httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(None, connect=10.0),
        headers=_request_headers(headers),
    )
    try:
        request = client.build_request("GET", url)
        response = await client.send(request, stream=True)

        if response.status_code >= 400:
            await response.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"Upstream returned HTTP {response.status_code}")

        content_type = response.headers.get("content-type", "application/octet-stream")
        final_url = str(response.url)

        if _is_hls(final_url, content_type):
            data = await response.aread()
            await response.aclose()
            await client.aclose()
            text = data.decode("utf-8", errors="replace")
            rewritten = rewrite_hls(text, final_url, channel_id)
            return Response(
                content=rewritten,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )

        async def body_iter():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        media_type = content_type
        clean = final_url.lower().split("?", 1)[0]
        if content_type.split(";", 1)[0].strip().lower() == "application/octet-stream" and clean.endswith((".ts", ".mpegts")):
            media_type = "video/mp2t"

        if _telewebion_cdn(final_url) and clean.endswith(".ts"):
            media_type = "video/mp2t"

        headers_out = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        return StreamingResponse(body_iter(), media_type=media_type, headers=headers_out)

    except HTTPException:
        raise
    except Exception as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Stream proxy error: {exc}")
