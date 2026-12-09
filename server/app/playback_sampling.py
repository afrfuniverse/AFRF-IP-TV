import json
import os
import re
import subprocess
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from time import monotonic
from urllib.parse import urlsplit


_HOST = "127.0.0.1"
_PORT = 8080
_API_TIMEOUT = 70
_SAMPLE_TIMEOUT = 38
_SAMPLE_SECONDS = 12
_MIN_SAMPLE_MICROSECONDS = 11_750_000
_MAX_INFO_BYTES = 64 * 1024
_MASTER_TIMEOUT = 3
_MANY_AUDIO_RENDITIONS = 8


def _playback_info(path: str) -> dict | None:
    try:
        with closing(HTTPConnection(_HOST, _PORT, timeout=_API_TIMEOUT)) as connection:
            connection.request("GET", path, headers={"Accept": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                body = response.read(_MAX_INFO_BYTES + 1)
                if len(body) > _MAX_INFO_BYTES:
                    return None
        info = json.loads(body)
    except (HTTPException, OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def _sample_master_variant(path: str, channel_id: int, *, prefer_low_bandwidth: bool = False) -> str:
    """Avoid opening dozens of alternate-audio renditions in the video-only check."""
    deadline = monotonic() + _MASTER_TIMEOUT
    master = bytearray()
    try:
        with closing(HTTPConnection(_HOST, _PORT, timeout=_MASTER_TIMEOUT)) as connection:
            connection.request("GET", path)
            with connection.getresponse() as response:
                if response.status != 200:
                    return path
                while len(master) <= _MAX_INFO_BYTES and monotonic() < deadline:
                    chunk = response.read1(min(4096, _MAX_INFO_BYTES + 1 - len(master)))
                    if not chunk:
                        break
                    master.extend(chunk)
                else:
                    return path
    except (HTTPException, OSError, ValueError):
        return path

    lines = master.decode("utf-8", errors="replace").splitlines()
    if not lines or lines[0] != "#EXTM3U":
        return path
    if not prefer_low_bandwidth and sum(line.startswith("#EXT-X-MEDIA:TYPE=AUDIO,") for line in lines) < _MANY_AUDIO_RENDITIONS:
        return path

    candidates = []
    for metadata, url in zip(lines, lines[1:]):
        if not metadata.startswith("#EXT-X-STREAM-INF:") or "RESOLUTION=" not in metadata:
            continue
        if not re.search(r'CODECS="[^"]*avc[13]\.', metadata):
            continue
        bandwidth = re.search(r'(?:[:,])BANDWIDTH=(\d{1,12})(?:,|$)', metadata)
        if not bandwidth:
            continue
        try:
            child = urlsplit(url.strip())
        except ValueError:
            continue
        if (child.scheme or child.netloc or child.fragment
                or child.path != f"/hls/{channel_id}"
                or not re.fullmatch(r"u=[A-Za-z0-9_-]+={0,2}", child.query)):
            continue
        candidates.append((int(bandwidth.group(1)), f"{child.path}?{child.query}"))

    return min(candidates)[1] if candidates else path


def _decodes_video(path: str, *, hls: bool) -> bool:
    input_options = (
        ["-f", "hls", "-allowed_extensions", "ALL", "-extension_picky", "0"]
        if hls else []
    )
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-rw_timeout", "8000000", "-probesize", "3000000",
        "-analyzeduration", "5000000",
        "-protocol_whitelist", "http,tcp,crypto",
        *input_options,
        "-i", f"http://{_HOST}:{_PORT}{path}",
        "-t", str(_SAMPLE_SECONDS), "-map", "0:v:0", "-an",
        "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ]
    try:
        # A stray absolute reference in an unrewritten manifest must not bypass the app.
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "http_proxy": "http://127.0.0.1:1", "no_proxy": _HOST},
            text=True, timeout=_SAMPLE_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False

    metrics = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        if key in {"frame", "out_time_us"}:
            try:
                metrics[key] = int(value)
            except ValueError:
                continue
    return metrics.get("frame", 0) >= 12 and metrics.get("out_time_us", 0) >= _MIN_SAMPLE_MICROSECONDS


def sample_channel(channel_id: int) -> str | None:
    """Verify decoded media from the original playback routes for one channel."""
    route = f"/api/v1/tv/channels/{channel_id}"
    direct_path = f"/stream/{channel_id}"
    fallback_path = f"/transcode/{channel_id}/index.m3u8"
    info = _playback_info(f"{route}/playback")
    if info is None:
        return None

    path = info.get("stream_url")
    if path == fallback_path:
        return "fallback" if _decodes_video(fallback_path, hls=True) else None
    if path != direct_path:
        return None
    is_hls = info.get("engine") == "hls"
    sample_path = direct_path
    if is_hls:
        sample_path = _sample_master_variant(
            direct_path, channel_id, prefer_low_bandwidth=info.get("sample_video_variant") is True
        )
    if _decodes_video(sample_path, hls=is_hls):
        return "direct"
    if info.get("can_transcode") is not True:
        return None

    fallback = _playback_info(f"{route}/transcode")
    if fallback is None or fallback.get("stream_url") != fallback_path:
        return None
    return "fallback" if _decodes_video(fallback_path, hls=True) else None
