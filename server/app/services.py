import json
from datetime import datetime, timezone
from cryptography.fernet import InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
import httpx

from .config import settings
from .m3u import parse_m3u
from .models import AuditLog, Channel, ChannelPlaybackCheck, Source
from .netguard import ensure_allowed_url
from .security import decrypt_text, encrypt_text

MAX_PLAYLIST_BYTES = 30 * 1024 * 1024

def is_restricted(name: str, group_title: str | None) -> bool:
    haystack = f"{name} {group_title or ''}".lower()
    return any(keyword in haystack for keyword in settings.block_keywords)


def has_same_stream(channel: Channel, url: str, headers: dict) -> bool:
    try:
        old_headers = json.loads(decrypt_text(channel.stream_headers_enc)) if channel.stream_headers_enc else {}
        return decrypt_text(channel.stream_url_enc) == url and old_headers == headers
    except (InvalidToken, ValueError):
        return False


async def download_playlist(url: str) -> str:
    await ensure_allowed_url(url)
    timeout = httpx.Timeout(25.0, connect=10.0)
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers={"User-Agent": "HotelIPTV-Lab/0.1"}) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > MAX_PLAYLIST_BYTES:
                    raise ValueError("Playlist exceeds 30 MB safety limit")
    return bytes(data).decode("utf-8", errors="replace")

async def sync_source(db: Session, source: Source) -> dict:
    if source.test_only and settings.app_env != "lab":
        raise ValueError("Test-only sources cannot be synced outside LAB mode")

    try:
        if getattr(source, "source_type", "url") == "file":
            if not getattr(source, "playlist_content_enc", None):
                raise ValueError("Uploaded M3U content is missing")
            text = decrypt_text(source.playlist_content_enc)
        else:
            playlist_url = decrypt_text(source.playlist_url_enc)
            text = await download_playlist(playlist_url)

        entries = parse_m3u(text)
        if not entries:
            raise ValueError("No playable http/https entries found in playlist")

        existing = {
            c.external_key: c
            for c in db.execute(select(Channel).where(Channel.source_id == source.id)).scalars().all()
        }

        for channel in existing.values():
            channel.present = False

        new_count = 0
        updated_count = 0
        blocked_count = 0
        changed_stream_ids = set()

        for entry in entries:
            ch = existing.get(entry.external_key)
            restricted = is_restricted(entry.name, entry.group_title)

            if ch is None:
                ch = Channel(
                    source_id=source.id,
                    external_key=entry.external_key,
                    name=entry.name[:300],
                    tvg_id=(entry.tvg_id or None),
                    tvg_name=(entry.tvg_name or None),
                    logo=(entry.logo or None),
                    group_title=(entry.group_title or None),
                    stream_url_enc=encrypt_text(entry.stream_url),
                    stream_headers_enc=encrypt_text(json.dumps(entry.headers, ensure_ascii=False)) if entry.headers else None,
                    status="blocked" if restricted else "pending",
                    present=True,
                )
                db.add(ch)
                existing[entry.external_key] = ch
                new_count += 1
            else:
                ch.name = entry.name[:300]
                ch.tvg_id = entry.tvg_id or None
                ch.tvg_name = entry.tvg_name or None
                ch.logo = entry.logo or None
                ch.group_title = entry.group_title or None
                if not has_same_stream(ch, entry.stream_url, entry.headers):
                    ch.stream_url_enc = encrypt_text(entry.stream_url)
                    ch.stream_headers_enc = encrypt_text(json.dumps(entry.headers, ensure_ascii=False)) if entry.headers else None
                    changed_stream_ids.add(ch.id)
                ch.present = True
                if restricted:
                    ch.status = "blocked"
                updated_count += 1

            if restricted:
                blocked_count += 1

        if changed_stream_ids:
            db.flush()
            db.execute(delete(ChannelPlaybackCheck).where(ChannelPlaybackCheck.channel_id.in_(changed_stream_ids)))

        source.last_sync_at = datetime.now(timezone.utc)
        source.last_error = None
        source.last_channel_count = len(entries)
        db.add(AuditLog(
            event_type="source_sync",
            details=f"source={source.id} entries={len(entries)} new={new_count} updated={updated_count} restricted={blocked_count}"
        ))
        db.commit()

        return {
            "entries": len(entries),
            "new": new_count,
            "updated": updated_count,
            "restricted": blocked_count,
        }
    except Exception as exc:
        source.last_error = str(exc)[:2000]
        db.commit()
        raise
