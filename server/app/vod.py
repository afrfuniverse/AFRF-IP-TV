from __future__ import annotations

from datetime import date
from pathlib import Path
import mimetypes
import re
import secrets

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import Device, VodAsset, VodLicense, VodSeason, VodTitle, VodTranslation

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".m4v", ".webm", ".mkv", ".mov"}


def media_root() -> Path:
    root = Path(settings.vod_media_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_component(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "media").strip("-._")
    return value[:120] or "media"


def absolute_asset_path(asset: VodAsset) -> Path:
    root = media_root()
    path = (root / asset.relative_path).resolve()
    if path != root and root not in path.parents:
        raise HTTPException(status_code=400, detail="Invalid VOD media path")
    return path


async def save_video_upload(upload: UploadFile, relative_dir: str) -> tuple[str, str, str, int]:
    filename = (upload.filename or "video.mp4").strip()
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Supported video files: MP4, M4V, WebM, MKV, MOV")

    root = media_root()
    target_dir = (root / relative_dir).resolve()
    if target_dir != root and root not in target_dir.parents:
        raise HTTPException(status_code=400, detail="Invalid VOD target path")
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_name = safe_component(Path(filename).stem) + "-" + secrets.token_hex(4) + ext
    target = target_dir / safe_name
    size = 0
    try:
        with target.open("wb") as out:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > settings.vod_upload_max_bytes:
                    raise HTTPException(status_code=413, detail="VOD upload exceeds configured size limit")
                out.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise

    mime = upload.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    relative = str(target.relative_to(root)).replace("\\", "/")
    return filename[:255], relative, mime[:120], size


def active_license(license_row: VodLicense, today: date | None = None) -> bool:
    today = today or date.today()
    if not license_row.hospitality_allowed or not license_row.in_room_vod_allowed:
        return False
    if license_row.valid_from and today < license_row.valid_from:
        return False
    if license_row.valid_until and today > license_row.valid_until:
        return False
    return True


def title_has_valid_license(title: VodTitle, season_id: int | None = None) -> bool:
    if title.test_only and settings.app_env == "lab":
        return True
    for lic in title.licenses:
        if lic.season_id is None and active_license(lic):
            return True
        if season_id is not None and lic.season_id == season_id and active_license(lic):
            return True
    return False


def translated_title(title: VodTitle, language_code: str) -> tuple[str, str]:
    preferred = None
    english = None
    for row in title.translations:
        if row.language_code == language_code:
            preferred = row
        if row.language_code == "en":
            english = row
    chosen = preferred or english
    return (
        (chosen.title if chosen and chosen.title else title.title),
        (chosen.description if chosen and chosen.description is not None else (title.description or "")),
    )


def movie_asset(title: VodTitle) -> VodAsset | None:
    return next((a for a in title.assets if a.active and a.kind == "main"), None)


def episode_asset(episode) -> VodAsset | None:
    return next((a for a in episode.assets if a.active and a.kind == "main"), None)


def title_available(title: VodTitle) -> bool:
    if not title.published:
        return False
    if title.content_type == "movie":
        return movie_asset(title) is not None and title_has_valid_license(title)
    if title.content_type == "series":
        for season in sorted(title.seasons, key=lambda x: x.season_number):
            if not season.published or not title_has_valid_license(title, season.id):
                continue
            if any(ep.published and episode_asset(ep) for ep in season.episodes):
                return True
    return False


def resolve_device(db: Session, device_uid: str) -> Device:
    device = db.execute(select(Device).where(Device.device_uid == device_uid)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=404, detail="TV device is not registered")
    return device
