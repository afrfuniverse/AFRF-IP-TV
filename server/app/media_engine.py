import asyncio
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from .config import settings
from .netguard import ensure_allowed_url


def _safe_error(value: str, url: str = "") -> str:
    text = (value or "").strip()
    if url:
        text = text.replace(url, "<provider-stream>")
    # Keep diagnostics useful without leaking long query tokens.
    return text[-2500:]


def _input_header_args(headers: dict[str, str] | None) -> list[str]:
    headers = headers or {}
    args: list[str] = []
    user_agent = headers.get("User-Agent")
    if user_agent:
        args += ["-user_agent", user_agent]
    extra = []
    for key in ("Referer", "Origin"):
        value = headers.get(key)
        if value:
            extra.append(f"{key}: {value}")
    if extra:
        args += ["-headers", "\r\n".join(extra) + "\r\n"]
    return args


def _rational_to_float(value: str | None) -> float | None:
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        if "/" in value:
            a, b = value.split("/", 1)
            b = float(b)
            return round(float(a) / b, 3) if b else None
        return round(float(value), 3)
    except Exception:
        return None


def summarise_probe(payload: dict[str, Any], url: str = "") -> dict[str, Any]:
    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    return {
        "ok": True,
        "format_name": fmt.get("format_name") or "unknown",
        "duration": fmt.get("duration"),
        "bit_rate": fmt.get("bit_rate"),
        "video": None if not video else {
            "codec": video.get("codec_name") or "unknown",
            "profile": video.get("profile"),
            "pix_fmt": video.get("pix_fmt"),
            "width": video.get("width"),
            "height": video.get("height"),
            "fps": _rational_to_float(video.get("avg_frame_rate") or video.get("r_frame_rate")),
            "bit_rate": video.get("bit_rate"),
        },
        "audio": None if not audio else {
            "codec": audio.get("codec_name") or "unknown",
            "channels": audio.get("channels"),
            "sample_rate": audio.get("sample_rate"),
            "bit_rate": audio.get("bit_rate"),
        },
    }


async def ffprobe_media(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    await ensure_allowed_url(url)
    cmd = [
        "ffprobe", "-v", "error",
        "-probesize", "3000000",
        "-analyzeduration", "5000000",
        *_input_header_args(headers),
        "-show_entries",
        "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,profile,pix_fmt,width,height,r_frame_rate,avg_frame_rate,bit_rate,channels,sample_rate",
        "-of", "json",
        url,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=settings.ffprobe_timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise HTTPException(status_code=504, detail="Media probe timed out")

    if proc.returncode != 0:
        raise HTTPException(
            status_code=502,
            detail="Media probe failed: " + _safe_error(stderr.decode("utf-8", errors="replace"), url),
        )
    try:
        payload = json.loads(stdout.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="Media probe returned invalid metadata")
    return summarise_probe(payload, url)


_probe_cache: dict[int, tuple[float, dict[str, Any]]] = {}


async def ffprobe_media_cached(channel_id: int, url: str, headers: dict[str, str] | None = None, ttl: int = 300) -> dict[str, Any]:
    now = time.monotonic()
    cached = _probe_cache.get(channel_id)
    if cached and now - cached[0] < ttl:
        return cached[1]
    result = await ffprobe_media(url, headers)
    _probe_cache[channel_id] = (now, result)
    return result


_vod_probe_cache: dict[int, tuple[float, dict[str, Any]]] = {}


async def ffprobe_local_media(asset_id: int, path: Path, ttl: int = 3600) -> dict[str, Any]:
    now = time.monotonic()
    cached = _vod_probe_cache.get(asset_id)
    if cached and now - cached[0] < ttl:
        return cached[1]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="VOD media file is missing")
    cmd = [
        "ffprobe", "-v", "error",
        "-probesize", "10000000",
        "-analyzeduration", "10000000",
        "-show_entries",
        "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,profile,pix_fmt,width,height,r_frame_rate,avg_frame_rate,bit_rate,channels,sample_rate",
        "-of", "json",
        str(path),
    ]
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=max(settings.ffprobe_timeout_seconds, 30))
    except asyncio.TimeoutError:
        proc.kill(); await proc.wait()
        raise HTTPException(status_code=504, detail="VOD media probe timed out")
    if proc.returncode != 0:
        raise HTTPException(status_code=502, detail="VOD media probe failed: " + _safe_error(stderr.decode("utf-8", errors="replace")))
    try:
        payload = json.loads(stdout.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="VOD media probe returned invalid metadata")
    result = summarise_probe(payload)
    _vod_probe_cache[asset_id] = (now, result)
    return result


def vod_browser_compatibility(probe: dict[str, Any], path: Path) -> dict[str, Any]:
    video = probe.get("video") or {}
    audio = probe.get("audio") or {}
    vcodec = (video.get("codec") or "").lower()
    acodec = (audio.get("codec") or "").lower()
    pix_fmt = (video.get("pix_fmt") or "").lower()
    ext = path.suffix.lower()
    if not vcodec:
        return {"compatible": False, "reason": "No video stream detected"}
    if ext in {".mp4", ".m4v"}:
        ok_video = vcodec == "h264" and (not pix_fmt or pix_fmt in {"yuv420p", "yuvj420p", "nv12"})
        ok_audio = not acodec or acodec in {"aac", "mp3"}
        if ok_video and ok_audio:
            return {"compatible": True, "reason": "Browser-safe MP4 H.264/AAC"}
        return {"compatible": False, "reason": f"MP4 codecs require fallback ({vcodec}/{acodec or 'no-audio'})"}
    if ext == ".webm":
        if vcodec in {"vp8", "vp9", "av1"} and (not acodec or acodec in {"opus", "vorbis"}):
            return {"compatible": True, "reason": "Browser-safe WebM"}
        return {"compatible": False, "reason": "WebM codecs require fallback"}
    return {"compatible": False, "reason": f"{ext or 'container'} is routed through VOD fallback"}


def transport_engine(probe: dict[str, Any], url: str) -> str:
    fmt = (probe.get("format_name") or "").lower()
    clean = url.lower().split("?", 1)[0]
    if "hls" in fmt or clean.endswith(".m3u8"):
        return "hls"
    if "mpegts" in fmt or clean.endswith((".ts", ".mpegts")):
        return "mpegts"
    if any(x in fmt for x in ("mov", "mp4", "matroska", "webm")) or clean.endswith((".mp4", ".m4v", ".webm")):
        return "file"
    return "direct"


def browser_compatibility(probe: dict[str, Any], engine: str) -> dict[str, Any]:
    video = probe.get("video") or {}
    audio = probe.get("audio") or {}
    vcodec = (video.get("codec") or "").lower()
    acodec = (audio.get("codec") or "").lower()
    pix_fmt = (video.get("pix_fmt") or "").lower()

    if not vcodec:
        return {"compatible": False, "reason": "No video stream detected"}

    # Conservative browser matrix. Android TV Media3 will support more combinations.
    if engine in {"hls", "mpegts", "direct"}:
        if vcodec != "h264":
            return {"compatible": False, "reason": f"Video codec {vcodec or 'unknown'} requires fallback"}
        if pix_fmt and pix_fmt not in {"yuv420p", "yuvj420p", "nv12"}:
            return {"compatible": False, "reason": f"Pixel format {pix_fmt} is not browser-safe"}
        if acodec and acodec not in {"aac", "mp3"}:
            return {"compatible": False, "reason": f"Audio codec {acodec} requires fallback"}
        return {"compatible": True, "reason": "H.264 + browser-compatible audio"}

    if engine == "file":
        if vcodec == "h264" and (not acodec or acodec in {"aac", "mp3"}):
            return {"compatible": True, "reason": "Browser-compatible MP4-style codecs"}
        if vcodec in {"vp8", "vp9", "av1"} and (not acodec or acodec in {"opus", "vorbis"}):
            return {"compatible": True, "reason": "Browser-compatible WebM-style codecs"}
        return {"compatible": False, "reason": "File codecs require fallback"}

    return {"compatible": False, "reason": "Unknown transport/codec combination"}


def transcode_plan(probe: dict[str, Any]) -> dict[str, str]:
    # Direct Play has already been attempted before this path. A fallback
    # should normalize both video and audio instead of merely remuxing the
    # same problematic elementary streams.
    if settings.transcode_profile == "lab_compat":
        return {
            "video": "h264",
            "audio": "aac",
            "profile": "lab_compat",
            "max_width": "960",
            "max_height": "540",
            "preset": "ultrafast",
            "crf": "27",
            "maxrate": "2400k",
            "bufsize": "4800k",
        }

    return {
        "video": "h264",
        "audio": "aac",
        "profile": "balanced",
        "max_width": "1280",
        "max_height": "720",
        "preset": "veryfast",
        "crf": "23",
        "maxrate": "4500k",
        "bufsize": "9000k",
    }


@dataclass
class TranscodeSession:
    channel_id: int
    process: asyncio.subprocess.Process
    directory: Path
    log_path: Path
    log_handle: Any
    started_at: float
    last_access: float
    plan: dict[str, str]


class TranscodeManager:
    def __init__(self):
        self.root = Path(settings.transcode_dir)
        self.sessions: dict[int, TranscodeSession] = {}
        self.last_errors: dict[int, dict[str, Any]] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.cleanup_task: asyncio.Task | None = None

    async def start(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def stop(self):
        if self.cleanup_task:
            self.cleanup_task.cancel()
            try:
                await self.cleanup_task
            except asyncio.CancelledError:
                pass
        for channel_id in list(self.sessions):
            await self._stop_session(channel_id)

    async def _cleanup_loop(self):
        while True:
            await asyncio.sleep(20)
            now = time.monotonic()
            for channel_id, session in list(self.sessions.items()):
                if session.process.returncode is not None or now - session.last_access > settings.transcode_idle_seconds:
                    await self._stop_session(channel_id)

    async def _stop_session(self, channel_id: int):
        session = self.sessions.pop(channel_id, None)
        if not session:
            return
        proc = session.process
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=4)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        try:
            session.log_handle.close()
        except Exception:
            pass
        shutil.rmtree(session.directory, ignore_errors=True)

    async def touch(self, channel_id: int):
        session = self.sessions.get(channel_id)
        if session:
            session.last_access = time.monotonic()

    def status(self, channel_id: int) -> dict[str, Any]:
        session = self.sessions.get(channel_id)
        last_error = self.last_errors.get(channel_id)
        if not session:
            return {"active": False, "last_error": last_error}
        return {
            "active": session.process.returncode is None,
            "started_seconds_ago": round(time.monotonic() - session.started_at, 1),
            "plan": session.plan,
            "last_error": last_error,
        }

    def _remember_error(self, channel_id: int, kind: str, detail: str):
        self.last_errors[channel_id] = {
            "kind": kind,
            "detail": (detail or "Unknown FFmpeg error")[-2500:],
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    @staticmethod
    def _read_log_tail(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[-6000:]
        except Exception:
            return ""

    async def ensure_started(self, channel_id: int, url: str, headers: dict[str, str] | None, probe: dict[str, Any]) -> str:
        await ensure_allowed_url(url)
        lock = self.locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            current = self.sessions.get(channel_id)
            if current and current.process.returncode is None:
                current.last_access = time.monotonic()
                playlist = current.directory / "index.m3u8"
                if playlist.exists() and playlist.stat().st_size > 0:
                    return f"/transcode/{channel_id}/index.m3u8"

            if current:
                await self._stop_session(channel_id)

            directory = self.root / str(channel_id)
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True, exist_ok=True)
            log_path = directory / "ffmpeg.log"
            log_handle = log_path.open("ab", buffering=0)
            playlist = directory / "index.m3u8"
            segment_pattern = directory / "segment_%06d.ts"
            plan = transcode_plan(probe)

            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
                *_input_header_args(headers),

                # Tolerate common IPTV transport/timestamp defects.
                "-rw_timeout", "20000000",
                "-reconnect", "1",
                "-reconnect_streamed", "1",
                "-reconnect_at_eof", "1",
                "-reconnect_delay_max", "3",
                "-probesize", "10000000",
                "-analyzeduration", "10000000",
                "-fflags", "+genpts+discardcorrupt",
                "-err_detect", "ignore_err",
                "-thread_queue_size", "2048",
                "-i", url,

                "-map", "0:v:0?",
                "-map", "0:a:0?",
                "-sn", "-dn",
                "-max_muxing_queue_size", "4096",
                "-max_interleave_delta", "0",

                # Real safe fallback: always normalize to browser-friendly
                # H.264 8-bit + AAC rather than copying the failed stream.
                "-c:v", "libx264",
                "-preset", plan["preset"],
                "-tune", "zerolatency",
                "-pix_fmt", "yuv420p",
                "-profile:v", "main",
                "-crf", plan["crf"],
                "-maxrate", plan["maxrate"],
                "-bufsize", plan["bufsize"],
                "-vf",
                (
                    "scale=w='min(" + plan["max_width"] + ",iw)'"
                    ":h='min(" + plan["max_height"] + ",ih)'"
                    ":force_original_aspect_ratio=decrease"
                    ":force_divisible_by=2,setsar=1"
                ),
                "-force_key_frames", "expr:gte(t,n_forced*2)",

                "-c:a", "aac",
                "-b:a", "128k",
                "-ar", "48000",
                "-ac", "2",
                "-af", "aresample=async=1:first_pts=0",

                "-avoid_negative_ts", "make_zero",
                "-f", "hls",
                "-hls_time", "2",
                "-hls_list_size", "8",
                "-hls_delete_threshold", "4",
                "-hls_flags", "delete_segments+independent_segments+omit_endlist+temp_file",
                "-hls_segment_filename", str(segment_pattern),
                str(playlist),
            ]

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=log_handle,
            )
            session = TranscodeSession(
                channel_id=channel_id,
                process=proc,
                directory=directory,
                log_path=log_path,
                log_handle=log_handle,
                started_at=time.monotonic(),
                last_access=time.monotonic(),
                plan=plan,
            )
            self.sessions[channel_id] = session
            self.last_errors.pop(channel_id, None)

            deadline = time.monotonic() + settings.transcode_start_timeout_seconds
            while time.monotonic() < deadline:
                if proc.returncode is not None:
                    break
                if playlist.exists() and playlist.stat().st_size > 40 and list(directory.glob("segment_*.ts")):
                    return f"/transcode/{channel_id}/index.m3u8"
                await asyncio.sleep(0.25)

            if proc.returncode is None:
                log_text = self._read_log_tail(log_path)
                safe_log = _safe_error(log_text, url)
                self._remember_error(
                    channel_id,
                    "startup_timeout",
                    safe_log or (
                        "FFmpeg remained alive but could not create a playable HLS segment "
                        f"within {settings.transcode_start_timeout_seconds}s. "
                        "The feed may be very high resolution/bitrate or too heavy for software transcoding."
                    ),
                )
                await self._stop_session(channel_id)
                raise HTTPException(
                    status_code=504,
                    detail="FFmpeg fallback did not become ready in time. See Admin → Channels → Media.",
                )

            await proc.wait()
            log_text = self._read_log_tail(log_path)
            safe_log = _safe_error(log_text, url)
            self._remember_error(
                channel_id,
                "ffmpeg_exit",
                safe_log or f"FFmpeg exited with code {proc.returncode}",
            )
            await self._stop_session(channel_id)
            raise HTTPException(
                status_code=502,
                detail="FFmpeg fallback failed. See Admin → Channels → Media.",
            )

    async def file_path(self, channel_id: int, filename: str) -> Path:
        if filename not in {"index.m3u8"} and not (filename.startswith("segment_") and filename.endswith(".ts")):
            raise HTTPException(status_code=404)
        session = self.sessions.get(channel_id)
        if not session or session.process.returncode is not None:
            raise HTTPException(status_code=404, detail="Transcode session is not active")
        path = session.directory / filename
        if not path.exists() or not path.is_file():
            raise HTTPException(status_code=404)
        session.last_access = time.monotonic()
        return path


@dataclass
class VodTranscodeSession:
    asset_id: int
    process: asyncio.subprocess.Process
    directory: Path
    log_path: Path
    log_handle: Any
    started_at: float
    plan: dict[str, str]


class VodTranscodeManager:
    def __init__(self):
        self.root = Path(settings.vod_media_root) / ".hls-cache"
        self.sessions: dict[int, VodTranscodeSession] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.last_errors: dict[int, dict[str, Any]] = {}

    async def start(self):
        self.root.mkdir(parents=True, exist_ok=True)

    async def stop(self):
        for asset_id in list(self.sessions):
            await self._stop_session(asset_id)

    async def _stop_session(self, asset_id: int):
        session = self.sessions.pop(asset_id, None)
        if not session:
            return
        if session.process.returncode is None:
            session.process.terminate()
            try:
                await asyncio.wait_for(session.process.wait(), timeout=4)
            except asyncio.TimeoutError:
                session.process.kill(); await session.process.wait()
        try:
            session.log_handle.close()
        except Exception:
            pass

    def _remember_error(self, asset_id: int, kind: str, detail: str):
        self.last_errors[asset_id] = {
            "kind": kind,
            "detail": (detail or "Unknown VOD FFmpeg error")[-2500:],
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    @staticmethod
    def _read_log_tail(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[-6000:]
        except Exception:
            return ""

    async def _watch(self, asset_id: int, session: VodTranscodeSession):
        code = await session.process.wait()
        try:
            session.log_handle.close()
        except Exception:
            pass
        if code == 0:
            (session.directory / ".complete").write_text("ok", encoding="utf-8")
            self.last_errors.pop(asset_id, None)
        else:
            self._remember_error(asset_id, "ffmpeg_exit", _safe_error(self._read_log_tail(session.log_path)) or f"FFmpeg exited with code {code}")
        self.sessions.pop(asset_id, None)

    async def ensure_started(self, asset_id: int, path: Path, probe: dict[str, Any]) -> str:
        if not path.is_file():
            raise HTTPException(status_code=404, detail="VOD media file is missing")
        lock = self.locks.setdefault(asset_id, asyncio.Lock())
        async with lock:
            directory = self.root / str(asset_id)
            playlist = directory / "index.m3u8"
            complete = directory / ".complete"
            if complete.exists() and playlist.exists() and playlist.stat().st_size > 40:
                return f"/vod-transcode/{asset_id}/index.m3u8"
            current = self.sessions.get(asset_id)
            if current and current.process.returncode is None and playlist.exists() and playlist.stat().st_size > 40 and list(directory.glob("segment_*.ts")):
                return f"/vod-transcode/{asset_id}/index.m3u8"
            if current:
                await self._stop_session(asset_id)
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True, exist_ok=True)
            log_path = directory / "ffmpeg.log"
            log_handle = log_path.open("ab", buffering=0)
            segment_pattern = directory / "segment_%06d.ts"
            plan = transcode_plan(probe)
            has_audio = bool(probe.get("audio"))
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
                "-probesize", "10000000", "-analyzeduration", "10000000",
                "-fflags", "+genpts+discardcorrupt", "-err_detect", "ignore_err",
                "-i", str(path), "-map", "0:v:0?",
            ]
            if has_audio:
                cmd += ["-map", "0:a:0?"]
            cmd += [
                "-sn", "-dn", "-max_muxing_queue_size", "4096",
                "-c:v", "libx264", "-preset", plan["preset"], "-pix_fmt", "yuv420p",
                "-profile:v", "main", "-crf", plan["crf"], "-maxrate", plan["maxrate"], "-bufsize", plan["bufsize"],
                "-vf", "scale=w='min(" + plan["max_width"] + ",iw)':h='min(" + plan["max_height"] + ",ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                "-force_key_frames", "expr:gte(t,n_forced*4)",
            ]
            if has_audio:
                cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-af", "aresample=async=1:first_pts=0"]
            cmd += [
                "-avoid_negative_ts", "make_zero", "-f", "hls", "-hls_time", "4",
                "-hls_list_size", "0", "-hls_playlist_type", "event",
                "-hls_flags", "independent_segments+temp_file",
                "-hls_segment_filename", str(segment_pattern), str(playlist),
            ]
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=log_handle)
            session = VodTranscodeSession(asset_id, proc, directory, log_path, log_handle, time.monotonic(), plan)
            self.sessions[asset_id] = session
            self.last_errors.pop(asset_id, None)
            asyncio.create_task(self._watch(asset_id, session))
            deadline = time.monotonic() + settings.transcode_start_timeout_seconds
            while time.monotonic() < deadline:
                if playlist.exists() and playlist.stat().st_size > 40 and list(directory.glob("segment_*.ts")):
                    return f"/vod-transcode/{asset_id}/index.m3u8"
                if proc.returncode is not None:
                    break
                await asyncio.sleep(0.25)
            log_text = self._read_log_tail(log_path)
            if proc.returncode is None:
                self._remember_error(asset_id, "startup_timeout", _safe_error(log_text) or "VOD fallback did not produce the first HLS segment in time.")
                await self._stop_session(asset_id)
                raise HTTPException(status_code=504, detail="VOD compatibility conversion did not become ready in time")
            self._remember_error(asset_id, "ffmpeg_exit", _safe_error(log_text) or f"FFmpeg exited with code {proc.returncode}")
            raise HTTPException(status_code=502, detail="VOD compatibility conversion failed")

    async def file_path(self, asset_id: int, filename: str) -> Path:
        if filename != "index.m3u8" and not re.fullmatch(r"segment_\d{6}\.ts", filename):
            raise HTTPException(status_code=404)
        path = self.root / str(asset_id) / filename
        if not path.is_file():
            raise HTTPException(status_code=404)
        return path


vod_transcode_manager = VodTranscodeManager()


transcode_manager = TranscodeManager()
