import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import re
from unicodedata import normalize

from sqlalchemy import and_, or_, select

from .db import SessionLocal
from .models import Channel, ChannelPlaybackCheck, Source


FAILURE_THRESHOLD = 2
FAILURE_RETRY_INTERVAL = timedelta(minutes=5)
FIRST_MISS_RECHECK_INTERVAL = timedelta(minutes=15)
UNAVAILABLE_RECHECK_INTERVAL = timedelta(hours=12)
VERIFIED_RECHECK_INTERVAL = timedelta(hours=24)
VERIFICATION_MAX_AGE = timedelta(hours=48)
URGENT_RECHECK_AGE = timedelta(hours=36)


def has_playback_check(*conditions):
    return select(ChannelPlaybackCheck.channel_id).where(
        ChannelPlaybackCheck.channel_id == Channel.id, *conditions
    ).exists()


def playback_verified(now: datetime | None = None):
    cutoff = (now or datetime.now(timezone.utc)) - VERIFICATION_MAX_AGE
    return has_playback_check(
        ChannelPlaybackCheck.verified_at >= cutoff,
        ChannelPlaybackCheck.failures == 0,
    )


def is_playback_verified(check: ChannelPlaybackCheck | None, now: datetime | None = None) -> bool:
    if not check or not check.verified_at or check.failures != 0:
        return False
    cutoff = (now or datetime.now(timezone.utc)) - VERIFICATION_MAX_AGE
    verified_at = check.verified_at
    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=timezone.utc)
    return verified_at >= cutoff


def playback_unavailable():
    return has_playback_check(ChannelPlaybackCheck.failures >= FAILURE_THRESHOLD)


def apply_result(check: ChannelPlaybackCheck, method: str | None, now: datetime) -> bool:
    if method:
        check.checked_at = check.verified_at = now
        check.method = method
        check.failures = 0
        return True

    if check.failures:
        checked_at = check.checked_at
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=timezone.utc)
        if now - checked_at < FAILURE_RETRY_INTERVAL:
            return False

    check.checked_at = now
    check.failures = min(FAILURE_THRESHOLD, check.failures + 1)
    return True


def eligible_channels(*columns):
    return select(*columns).join(Source, Source.id == Channel.source_id).where(
        Channel.present.is_(True), Channel.status == "approved", Source.enabled.is_(True)
    )


def channel_to_check(channel_id: int):
    return eligible_channels(Channel).where(Channel.id == channel_id)


_COUNTRY_PREFIX = re.compile(r"^[|¦│┃]\s*[a-z]{2,3}\s*[|¦│┃]\s*")
_VIDEO_SUFFIX = re.compile(
    r"(?:\s+|[([]\s*)(8k|4k|uhd|4kuhd|fhd|full\s+hd|hd|sd|(?:1080|720|480)p)\s*[)\]]?$"
)
_PRIMARY_GROUP = re.compile(r"\b(?:haber|ulusal|cocuk|belgesel|muzik|spor)\b")
_MOVIE_GROUP = re.compile(r"\b(?:sinema|cinema|dizi|movie|movies|series)\b")


def folded_label(value: str) -> str:
    decomposed = normalize("NFKD", value.casefold().replace("ı", "i"))
    return "".join(char for char in decomposed if not (0x300 <= ord(char) <= 0x36F))


def channel_brand(name: str) -> tuple[str, int]:
    label = _COUNTRY_PREFIX.sub("", folded_label(name)).strip()
    suffix = _VIDEO_SUFFIX.search(label)
    if suffix is None:
        return " ".join(label.split()), 0
    # Ordinary HD is a better first probe than a higher-bitrate version of the same channel.
    quality = 1 if suffix[1] in {"4k", "8k", "uhd", "4kuhd"} else 0
    return " ".join(label[:suffix.start()].split()) or label, quality


def next_channel_id(now: datetime | None = None) -> int | None:
    from .services import is_restricted

    now = now or datetime.now(timezone.utc)
    check = ChannelPlaybackCheck
    untested = check.channel_id.is_(None)
    nearing_expiry = and_(
        check.verified_at <= now - URGENT_RECHECK_AGE,
        check.failures < FAILURE_THRESHOLD,
    )
    due = or_(
        untested,
        and_(check.failures == 0, check.checked_at <= now - VERIFIED_RECHECK_INTERVAL),
        and_(check.failures == 1, check.checked_at <= now - FIRST_MISS_RECHECK_INTERVAL),
        and_(check.failures >= FAILURE_THRESHOLD, check.checked_at <= now - UNAVAILABLE_RECHECK_INTERVAL),
    )
    visible = and_(check.verified_at >= now - VERIFICATION_MAX_AGE, check.failures == 0)
    candidates = eligible_channels(
        Channel.id, Channel.source_id, Channel.name, Channel.group_title, check.checked_at,
        untested.label("untested"), nearing_expiry.label("urgent"), due.label("due"),
        visible.label("visible"),
    ).outerjoin(check, check.channel_id == Channel.id)

    with SessionLocal() as db:
        rows = [row for row in db.execute(candidates) if not is_restricted(row.name, row.group_title)]

    visible_by_group = Counter(
        (row.source_id, folded_label(row.group_title or "")) for row in rows if row.visible
    )
    checked_brands = {
        (row.source_id, channel_brand(row.name)[0]) for row in rows if not row.untested
    }

    def rank(row):
        if row.urgent:
            return 0, row.checked_at, row.id
        if not row.untested:
            return 5, row.checked_at, row.id

        group = folded_label(row.group_title or "")
        primary = bool(_PRIMARY_GROUP.search(group) and not _MOVIE_GROUP.search(group))
        brand, quality = channel_brand(row.name)
        attempted = (row.source_id, brand) in checked_brands
        if attempted:
            priority = 3 if primary else 4
        else:
            priority = 1 if primary else 2
        return priority, visible_by_group[row.source_id, group], quality, row.id

    selected = min((row for row in rows if row.due), key=rank, default=None)
    return selected.id if selected is not None else None


def channel_revision(channel: Channel) -> tuple:
    return channel.stream_url_enc, channel.stream_headers_enc, channel.playback_mode


def check_one(channel_id: int) -> dict:
    from .playback_sampling import sample_channel
    from .services import is_restricted

    with SessionLocal() as db:
        channel = db.scalar(channel_to_check(channel_id))
        if not channel or is_restricted(channel.name, channel.group_title):
            return {"channel_id": channel_id, "status": "ineligible"}
        revision = channel_revision(channel)

    method = sample_channel(channel_id)

    with SessionLocal() as db:
        channel = db.scalar(channel_to_check(channel_id).with_for_update(of=Channel))
        if not channel or channel_revision(channel) != revision or is_restricted(channel.name, channel.group_title):
            return {"channel_id": channel_id, "status": "changed_during_check"}
        check = db.get(ChannelPlaybackCheck, channel_id)
        if check is None:
            check = ChannelPlaybackCheck(channel_id=channel_id, failures=0)
            db.add(check)
        recorded = apply_result(check, method, datetime.now(timezone.utc))
        db.commit()
        return {
            "channel_id": channel_id,
            "status": "verified" if method else "playback_failed",
            "method": method,
            "recorded": recorded,
            "consecutive_failures": check.failures,
        }


def main() -> int:
    import fcntl
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Check one approved live channel")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("channel_id", type=int, nargs="?")
    selection.add_argument("--next", action="store_true", help="select the next channel due for checking")
    args = parser.parse_args()
    with Path("/tmp/hotel-iptv-playback-check.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"status": "check_in_progress"}))
            return 0 if args.next else 2
        channel_id = next_channel_id() if args.next else args.channel_id
        if channel_id is None:
            print(json.dumps({"status": "no_channel_due"}))
            return 0
        result = check_one(channel_id)
        print(json.dumps(result))
        return 0 if args.next or result["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
