from __future__ import annotations

import logging
import re
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import AuditLog, PendingVodMediaRemoval, VodAsset, VodEpisode, VodTitle, utcnow
from .vod import media_root

logger = logging.getLogger(__name__)
UPLOAD_PATH = re.compile(
    r"(?:movies/[1-9]\d*|series/[1-9]\d*/season--?\d+/episode--?\d*)/"
    r"[A-Za-z0-9._-]+-[0-9a-f]{8}\.(?:mp4|m4v|webm|mkv|mov)\Z"
)


def queue_vod_removal(db: Session, target: VodTitle | VodEpisode) -> None:
    if isinstance(target, VodEpisode):
        episodes = [target]
        assets = []
    else:
        episodes = [episode for season in target.seasons for episode in season.episodes]
        assets = [(asset, f"movies/{target.id}") for asset in target.assets]

    for episode in episodes:
        season = episode.season
        directory = f"series/{season.series_id}/season-{season.season_number}/episode-{episode.episode_number}"
        assets.extend((asset, directory) for asset in episode.assets)

    paths = {
        asset.relative_path for asset, directory in assets
        if UPLOAD_PATH.fullmatch(asset.relative_path)
        and PurePosixPath(asset.relative_path).parent.as_posix() == directory
    }
    for path in paths:
        db.merge(PendingVodMediaRemoval(relative_path=path))

    kind = "episode" if isinstance(target, VodEpisode) else target.content_type
    db.add(AuditLog(event_type="vod_deleted", details=f"{kind}={target.id} uploaded_files={len(paths)}"))
    db.delete(target)
    db.commit()


def clean_vod_removals() -> None:
    # Rows are written in the same commit as the catalog deletion, so a restart can safely retry cleanup.
    with SessionLocal() as db:
        tasks = db.scalars(
            select(PendingVodMediaRemoval)
            .order_by(PendingVodMediaRemoval.last_attempt_at.nulls_first(), PendingVodMediaRemoval.relative_path)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        if not tasks:
            return

        root = media_root()
        for task in tasks:
            relative = task.relative_path
            path = root / relative
            try:
                if not UPLOAD_PATH.fullmatch(relative) or path.resolve() != path or path.is_dir():
                    db.add(AuditLog(event_type="vod_cleanup_skipped", details="Kept an unmanaged media path"))
                else:
                    references = db.scalars(
                        select(VodAsset.relative_path).where(
                            VodAsset.relative_path.endswith(path.name, autoescape=True)
                        )
                    )
                    if any((root / reference).resolve() == path for reference in references):
                        db.add(AuditLog(event_type="vod_cleanup_skipped", details="Kept a shared media file"))
                    else:
                        path.unlink(missing_ok=True)
            except (OSError, RuntimeError) as error:
                task.last_attempt_at = utcnow()
                logger.warning("VOD upload cleanup will retry (%s)", type(error).__name__)
                continue
            db.delete(task)
        db.commit()
