import asyncio
from contextlib import asynccontextmanager, suppress
import logging
from datetime import date, datetime, timezone
import json
import mimetypes

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import and_, func, inspect, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from .channel_checks import FAILURE_THRESHOLD, is_playback_verified, playback_unavailable, playback_verified
from .config import settings
from .db import Base, SessionLocal, engine, get_db
from .models import AuditLog, Channel, ChannelPlaybackCheck, Device, PlaybackProgress, Room, Source, VodAsset, VodEpisode, VodLicense, VodSeason, VodTitle, VodTranslation
from .security import (
    check_credentials,
    csrf_token,
    decrypt_text,
    encrypt_text,
    is_admin,
    mask_url,
    verify_csrf,
)
from .services import is_restricted, sync_source
from .streaming import probe_url, proxy_url, telewebion_hls
from .netguard import ensure_allowed_url
from .localization import SUPPORTED_CODES, get_translation, supported_languages
from .m3u import parse_m3u
from .vod import (
    absolute_asset_path,
    episode_asset,
    media_root,
    movie_asset,
    resolve_device,
    save_video_upload,
    title_available,
    title_has_valid_license,
    translated_title,
)
from .media_engine import (
    browser_compatibility,
    ffprobe_local_media,
    ffprobe_media_cached,
    transcode_manager,
    transcode_plan,
    transport_engine,
    vod_browser_compatibility,
    vod_transcode_manager,
)

from .vod_removal import clean_vod_removals, queue_vod_removal

templates = Jinja2Templates(directory="app/templates")
templates.env.globals.update(product_name=settings.product_name)
logger = logging.getLogger(__name__)
SERVER_VERSION = "0.5.5"


def _run_vod_cleanup():
    try:
        clean_vod_removals()
    except Exception as error:
        logger.error("VOD upload cleanup will retry (%s)", type(error).__name__)


async def _retry_vod_cleanup():
    while True:
        await asyncio.to_thread(_run_vod_cleanup)
        await asyncio.sleep(30)

def add_audit(db: Session, event_type: str, details: str):
    db.add(AuditLog(event_type=event_type, details=details))
    db.commit()


def channel_request_headers(channel: Channel) -> dict[str, str]:
    if not getattr(channel, "stream_headers_enc", None):
        return {}
    try:
        value = json.loads(decrypt_text(channel.stream_headers_enc))
        if not isinstance(value, dict):
            return {}
        allowed = {}
        for key in ("User-Agent", "Referer", "Origin"):
            if value.get(key):
                allowed[key] = str(value[key])
        return allowed
    except Exception:
        return {}


def _parse_optional_date(value: str):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")


def _vod_translation_map(title: VodTitle):
    return {row.language_code: row for row in title.translations}


def _vod_asset_json(asset: VodAsset | None, progress: PlaybackProgress | None = None):
    if not asset:
        return None
    return {
        "id": asset.id,
        "stream_url": f"/api/v1/vod/assets/{asset.id}/stream",
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "progress_seconds": progress.position_seconds if progress else 0,
        "duration_seconds": progress.duration_seconds if progress else 0,
    }

def source_view(source: Source):
    source_type = getattr(source, "source_type", "url") or "url"
    if source_type == "file":
        playlist_display = f"Uploaded file: {getattr(source, 'original_filename', None) or 'playlist.m3u'}"
    else:
        playlist_display = mask_url(decrypt_text(source.playlist_url_enc))

    return {
        "id": source.id,
        "name": source.name,
        "source_type": source_type,
        "playlist_url": playlist_display,
        "original_filename": getattr(source, "original_filename", None),
        "epg_url": mask_url(decrypt_text(source.epg_url_enc)) if source.epg_url_enc else "",
        "enabled": source.enabled,
        "test_only": source.test_only,
        "last_sync_at": source.last_sync_at,
        "last_error": source.last_error,
        "last_channel_count": source.last_channel_count,
        "created_at": source.created_at,
    }

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Lightweight forward-compatible migration for existing LAB databases.
    with engine.begin() as conn:
        schema = inspect(conn)
        columns = {
            "channels": {
                "stream_headers_enc": "TEXT",
                "playback_mode": "VARCHAR(16) NOT NULL DEFAULT 'auto'",
            },
            "sources": {
                "source_type": "VARCHAR(16) NOT NULL DEFAULT 'url'",
                "playlist_content_enc": "TEXT",
                "original_filename": "VARCHAR(255)",
            },
        }
        for table, definitions in columns.items():
            existing = {column["name"] for column in schema.get_columns(table)}
            for name, definition in definitions.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {definition}"))
    await transcode_manager.start()
    if settings.app_env == "lab" and settings.lab_source_url:
        with SessionLocal() as db:
            existing = db.execute(select(Source).where(Source.name == "IPTV-ORG LAB TEST")).scalar_one_or_none()
            if not existing:
                db.add(Source(
                    name="IPTV-ORG LAB TEST",
                    playlist_url_enc=encrypt_text(settings.lab_source_url),
                    enabled=True,
                    test_only=True,
                ))
                db.add(AuditLog(event_type="lab_seed", details="Created local LAB test source"))
                db.commit()
    cleanup_worker = asyncio.create_task(_retry_vod_cleanup()) if settings.vod_cleanup_enabled else None
    try:
        yield
    finally:
        if cleanup_worker is not None:
            cleanup_worker.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_worker
        await transcode_manager.stop()

app = FastAPI(
    title=f"{settings.product_name} Server",
    version=SERVER_VERSION,
    lifespan=lifespan,
    docs_url="/docs" if settings.app_env == "lab" else None,
    redoc_url=None,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    same_site="strict",
    https_only=settings.admin_secure_cookies,
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

@app.get("/health")
def health():
    return {"ok": True, "environment": settings.app_env, "version": SERVER_VERSION}

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/admin", status_code=302)

@app.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request):
    if is_admin(request):
        return RedirectResponse("/admin", status_code=302)
    return templates.TemplateResponse(request, "login.html", {"error": None})

@app.post("/login", response_class=HTMLResponse, include_in_schema=False)
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if check_credentials(username, password):
        request.session.clear()
        request.session["admin"] = True
        csrf_token(request)
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": "Invalid username or password"}, status_code=401)

@app.post("/logout", include_in_schema=False)
def logout(request: Request, csrf: str = Form(...)):
    verify_csrf(request, csrf)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)

def redirect_login_if_needed(request: Request):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    return None


MAX_M3U_UPLOAD_BYTES = 30 * 1024 * 1024

async def read_uploaded_m3u(upload: UploadFile) -> tuple[str, str]:
    filename = (upload.filename or "playlist.m3u").strip()
    lower = filename.lower()
    if not lower.endswith((".m3u", ".m3u8")):
        raise HTTPException(status_code=400, detail="Only .m3u or .m3u8 files are accepted")

    raw = await upload.read(MAX_M3U_UPLOAD_BYTES + 1)
    if len(raw) > MAX_M3U_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="M3U file exceeds 30 MB limit")

    text_value = raw.decode("utf-8", errors="replace").lstrip("\\ufeff")
    if not text_value.lstrip().startswith("#EXTM3U"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid extended M3U playlist")

    entries = parse_m3u(text_value)
    if not entries:
        raise HTTPException(status_code=400, detail="No playable HTTP/HTTPS channels were found in the M3U file")

    return filename[:255], text_value


@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate

    total = db.scalar(select(func.count(Channel.id))) or 0
    approved = db.scalar(select(func.count(Channel.id)).where(Channel.status == "approved", Channel.present == True)) or 0
    pending = db.scalar(select(func.count(Channel.id)).where(Channel.status == "pending", Channel.present == True)) or 0
    blocked = db.scalar(select(func.count(Channel.id)).where(Channel.status == "blocked", Channel.present == True)) or 0
    sources = db.scalar(select(func.count(Source.id))) or 0
    recent = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(10)).scalars().all()

    return templates.TemplateResponse(request, "dashboard.html", {
        "csrf": csrf_token(request),
        "env": settings.app_env,
        "android_app_name": settings.android_app_name,
        "android_app_version": settings.android_app_version,
        "android_apk_available": settings.android_apk_path.is_file() and settings.android_apk_path.suffix.lower() == ".apk",
        "stats": {
            "sources": sources,
            "total": total,
            "approved": approved,
            "pending": pending,
            "blocked": blocked,
        },
        "recent": recent,
    })


@app.api_route("/admin/downloads/android", methods=["GET", "HEAD"], include_in_schema=False)
def download_android_app(request: Request):
    gate = redirect_login_if_needed(request)
    if gate:
        gate.headers["Cache-Control"] = "private, no-store"
        return gate
    apk = settings.android_apk_path
    if not apk.is_file() or apk.suffix.lower() != ".apk":
        raise HTTPException(404, "Android TV installer unavailable")
    return FileResponse(
        apk,
        filename=apk.name,
        media_type="application/vnd.android.package-archive",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/admin/sources", response_class=HTMLResponse, include_in_schema=False)
def sources_page(request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    sources = db.execute(select(Source).order_by(Source.id.desc())).scalars().all()
    return templates.TemplateResponse(request, "sources.html", {
        "csrf": csrf_token(request),
        "env": settings.app_env,
        "sources": [source_view(s) for s in sources],
    })

@app.post("/admin/sources", include_in_schema=False)
async def create_source(
    request: Request,
    name: str = Form(...),
    playlist_url: str = Form(...),
    epg_url: str = Form(""),
    test_only: bool = Form(False),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    await ensure_allowed_url(playlist_url)
    if epg_url.strip():
        await ensure_allowed_url(epg_url.strip())
    if test_only and settings.app_env != "lab":
        raise HTTPException(status_code=400, detail="Test-only sources may only be created in LAB mode")

    source = Source(
        name=name.strip()[:160],
        playlist_url_enc=encrypt_text(playlist_url.strip()),
        source_type="url",
        epg_url_enc=encrypt_text(epg_url.strip()) if epg_url.strip() else None,
        enabled=True,
        test_only=test_only,
    )
    db.add(source)
    db.flush()
    db.add(AuditLog(event_type="source_created", details=f"source={source.id} name={source.name} test_only={source.test_only}"))
    db.commit()
    return RedirectResponse("/admin/sources", status_code=303)


@app.post("/admin/sources/upload", include_in_schema=False)
async def upload_source(
    request: Request,
    name: str = Form(...),
    playlist_file: UploadFile = File(...),
    epg_url: str = Form(""),
    test_only: bool = Form(False),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)

    if test_only and settings.app_env != "lab":
        raise HTTPException(status_code=400, detail="Test-only sources may only be created in LAB mode")

    if epg_url.strip():
        await ensure_allowed_url(epg_url.strip())

    filename, playlist_text = await read_uploaded_m3u(playlist_file)

    source = Source(
        name=name.strip()[:160],
        playlist_url_enc=encrypt_text("uploaded://m3u"),
        source_type="file",
        playlist_content_enc=encrypt_text(playlist_text),
        original_filename=filename,
        epg_url_enc=encrypt_text(epg_url.strip()) if epg_url.strip() else None,
        enabled=True,
        test_only=test_only,
    )
    db.add(source)
    db.flush()
    db.add(AuditLog(
        event_type="source_file_uploaded",
        details=f"source={source.id} name={source.name} filename={filename} test_only={source.test_only}"
    ))
    db.commit()

    try:
        await sync_source(db, source)
    except Exception:
        pass

    return RedirectResponse("/admin/sources", status_code=303)


@app.post("/admin/sources/{source_id}/replace-file", include_in_schema=False)
async def replace_source_file(
    source_id: int,
    request: Request,
    playlist_file: UploadFile = File(...),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)

    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404)
    if getattr(source, "source_type", "url") != "file":
        raise HTTPException(status_code=400, detail="This source is URL-based")

    filename, playlist_text = await read_uploaded_m3u(playlist_file)
    source.playlist_content_enc = encrypt_text(playlist_text)
    source.original_filename = filename
    db.add(AuditLog(
        event_type="source_file_replaced",
        details=f"source={source.id} filename={filename}"
    ))
    db.commit()

    try:
        await sync_source(db, source)
    except Exception:
        pass

    return RedirectResponse("/admin/sources", status_code=303)


@app.post("/admin/sources/{source_id}/edit", include_in_schema=False)
async def edit_source(
    source_id: int,
    request: Request,
    name: str = Form(...),
    playlist_url: str = Form(""),
    epg_url: str = Form(""),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404)

    source.name = name.strip()[:160]
    if playlist_url.strip():
        await ensure_allowed_url(playlist_url.strip())
        source.playlist_url_enc = encrypt_text(playlist_url.strip())
        source.source_type = "url"
        source.playlist_content_enc = None
        source.original_filename = None
    if epg_url.strip():
        await ensure_allowed_url(epg_url.strip())
        source.epg_url_enc = encrypt_text(epg_url.strip())

    db.add(AuditLog(event_type="source_edited", details=f"source={source.id}"))
    db.commit()
    return RedirectResponse("/admin/sources", status_code=303)

@app.post("/admin/sources/{source_id}/sync", include_in_schema=False)
async def sync_source_route(source_id: int, request: Request, csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404)
    try:
        await sync_source(db, source)
    except Exception:
        pass
    return RedirectResponse("/admin/sources", status_code=303)

@app.post("/admin/sources/{source_id}/toggle", include_in_schema=False)
def toggle_source(source_id: int, request: Request, csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404)
    source.enabled = not source.enabled
    db.add(AuditLog(event_type="source_toggle", details=f"source={source.id} enabled={source.enabled}"))
    db.commit()
    return RedirectResponse("/admin/sources", status_code=303)

@app.get("/admin/channels", response_class=HTMLResponse, include_in_schema=False)
def channels_page(
    request: Request,
    status: str = Query(""),
    source_id: str = Query(""),
    q: str = Query(""),
    playback: str = Query(""),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate

    stmt = select(Channel).where(Channel.present == True)
    count_stmt = select(func.count(Channel.id)).where(Channel.present == True)

    if status in {"pending", "approved", "blocked"}:
        stmt = stmt.where(Channel.status == status)
        count_stmt = count_stmt.where(Channel.status == status)
    playback_conditions = {
        "verified": playback_verified(),
        "unavailable": playback_unavailable(),
        "unverified": ~playback_verified() & ~playback_unavailable(),
    }
    if playback in playback_conditions:
        stmt = stmt.where(playback_conditions[playback])
        count_stmt = count_stmt.where(playback_conditions[playback])
    parsed_source_id = None
    if source_id.strip():
        try:
            parsed_source_id = int(source_id)
        except ValueError:
            parsed_source_id = None

    if parsed_source_id:
        stmt = stmt.where(Channel.source_id == parsed_source_id)
        count_stmt = count_stmt.where(Channel.source_id == parsed_source_id)
    if q.strip():
        pattern = f"%{q.strip()}%"
        cond = or_(Channel.name.ilike(pattern), Channel.group_title.ilike(pattern), Channel.tvg_id.ilike(pattern))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    per_page = 100
    total = db.scalar(count_stmt) or 0
    channels = db.execute(
        stmt.order_by(Channel.id.desc()).offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()
    sources = db.execute(select(Source).order_by(Source.name)).scalars().all()
    playback_checks = {check.channel_id: check for check in db.scalars(
        select(ChannelPlaybackCheck).where(ChannelPlaybackCheck.channel_id.in_([ch.id for ch in channels]))
    )}

    return templates.TemplateResponse(request, "channels.html", {
        "csrf": csrf_token(request),
        "channels": channels,
        "sources": sources,
        "filters": {"status": status, "source_id": parsed_source_id, "q": q, "playback": playback},
        "playback_checks": playback_checks,
        "is_playback_verified": is_playback_verified,
        "playback_failure_threshold": FAILURE_THRESHOLD,
        "tv_verified_only": settings.tv_verified_only,
        "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "total": total,
    })

@app.post("/admin/channels/bulk", include_in_schema=False)
def channels_bulk(
    request: Request,
    action: str = Form(...),
    channel_ids: list[int] = Form(default=[]),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    if action not in {"approved", "blocked", "pending"}:
        raise HTTPException(400, "Invalid action")
    if channel_ids:
        channels = db.execute(select(Channel).where(Channel.id.in_(channel_ids))).scalars().all()
        for ch in channels:
            ch.status = action
        db.add(AuditLog(event_type="channel_bulk_status", details=f"action={action} count={len(channels)}"))
        db.commit()
    return RedirectResponse(request.headers.get("referer", "/admin/channels"), status_code=303)

def guest_catalog_query(*fields):
    stmt = (
        select(*fields)
        .join(Source, Source.id == Channel.source_id)
        .where(Channel.status == "approved", Channel.present == True, Source.enabled == True)
    )
    if settings.tv_verified_only:
        stmt = stmt.where(playback_verified())
    return stmt


@app.get("/api/v1/channels")
def api_channels(db: Session = Depends(get_db)):
    rows = db.execute(
        guest_catalog_query(Channel)
        .order_by(Channel.group_title.nulls_last(), Channel.name)
    ).scalars().all()
    rows = [ch for ch in rows if not is_restricted(ch.name, ch.group_title)]
    return [{
        "id": ch.id,
        "name": ch.name,
        "tvg_id": ch.tvg_id,
        "logo": ch.logo,
        "group": ch.group_title,
        "stream_url": f"/stream/{ch.id}",
    } for ch in rows]

@app.get("/api/v1/channels/{channel_id}")
def api_channel(channel_id: int, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved" or not ch.source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(404)
    return {
        "id": ch.id,
        "name": ch.name,
        "tvg_id": ch.tvg_id,
        "logo": ch.logo,
        "group": ch.group_title,
        "stream_url": f"/stream/{ch.id}",
    }

@app.get("/stream/{channel_id}")
async def stream_channel(channel_id: int, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved" or not ch.source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(404, "Channel not available")
    return await proxy_url(decrypt_text(ch.stream_url_enc), ch.id, channel_request_headers(ch))

@app.get("/hls/{channel_id}")
async def hls_proxy(channel_id: int, u: str, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved" or not ch.source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(404, "Channel not available")
    try:
        url = decrypt_text(u)
    except Exception:
        raise HTTPException(400, "Invalid HLS token")
    return await proxy_url(url, ch.id, channel_request_headers(ch))



def _tv_group_name(value: str | None) -> str:
    value = (value or "").strip()
    if not value or value.lower() in {"undefined", "uncategorized", "unknown", "n/a"}:
        return "Other"
    return value[:120]

def _stream_type(url: str) -> str:
    clean = url.lower().split("?", 1)[0]
    if clean.endswith(".m3u8"):
        return "hls"
    if clean.endswith((".mp4", ".m4v", ".webm", ".ogg")):
        return "file"
    return "direct"

@app.get("/api/v1/tv/categories")
def tv_categories(db: Session = Depends(get_db)):
    rows = db.execute(guest_catalog_query(Channel.name, Channel.group_title)).all()

    counts: dict[str, int] = {}
    for name, group_title in rows:
        if is_restricted(name, group_title):
            continue
        group = _tv_group_name(group_title)
        counts[group] = counts.get(group, 0) + 1

    items = [
        {"name": name, "count": count}
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))
    ]
    return {"items": items, "total": sum(counts.values())}

@app.get("/api/v1/tv/channels")
def tv_channels(
    group: str = Query(""),
    q: str = Query(""),
    limit: int = Query(100, ge=1, le=250),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    stmt = guest_catalog_query(Channel).order_by(Channel.name)

    if q.strip():
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(Channel.name.ilike(pattern), Channel.group_title.ilike(pattern), Channel.tvg_id.ilike(pattern)))

    # Fetch enough rows to safely apply the final restricted-content and normalized-group filters in Python.
    rows = db.execute(stmt).scalars().all()
    safe_rows = []
    wanted_group = group.strip()
    for ch in rows:
        if is_restricted(ch.name, ch.group_title):
            continue
        normalized_group = _tv_group_name(ch.group_title)
        if wanted_group and normalized_group != wanted_group:
            continue
        safe_rows.append(ch)

    total = len(safe_rows)
    selected = safe_rows[offset: offset + limit]
    items = []
    for ch in selected:
        original_url = decrypt_text(ch.stream_url_enc)
        items.append({
            "id": ch.id,
            "name": ch.name,
            "logo": ch.logo,
            "group": _tv_group_name(ch.group_title),
            "tvg_id": ch.tvg_id,
            "stream_url": f"/stream/{ch.id}",
            "stream_type": _stream_type(original_url),
        })

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(items) < total,
    }




@app.get("/api/v1/tv/channels/{channel_id}/playback")
async def tv_channel_playback(channel_id: int, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved":
        raise HTTPException(status_code=404, detail="Channel not available")
    source = db.get(Source, ch.source_id)
    if not source or not source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(status_code=404, detail="Channel not available")

    url = decrypt_text(ch.stream_url_enc)
    headers = channel_request_headers(ch)
    mode = getattr(ch, "playback_mode", "auto") or "auto"

    if mode == "direct" and telewebion_hls(url):
        return {
            "id": ch.id,
            "engine": "hls",
            "stream_url": f"/stream/{ch.id}",
            "mode": mode,
            "transcoded": False,
            "can_transcode": False,
            "sample_video_variant": True,
        }

    try:
        probe = await ffprobe_media_cached(ch.id, url, headers)
        engine = transport_engine(probe, url)
        compatibility = browser_compatibility(probe, engine)
    except HTTPException as exc:
        # If metadata inspection fails, try Direct Play first; JS can request FFmpeg fallback on failure.
        try:
            lightweight = await probe_url(url, headers)
            engine = lightweight.get("engine", _stream_type(url))
        except Exception:
            engine = _stream_type(url)
        probe = {"ok": False, "error": str(exc.detail), "video": None, "audio": None, "format_name": "unknown"}
        compatibility = {"compatible": True, "reason": "Probe unavailable; attempting Direct Play first"}

    if mode == "transcode" or (mode == "auto" and not compatibility.get("compatible")):
        playlist = await transcode_manager.ensure_started(ch.id, url, headers, probe)
        return {
            "id": ch.id,
            "engine": "hls",
            "stream_url": playlist,
            "mode": "transcode",
            "transcoded": True,
            "can_transcode": True,
            "compatibility": compatibility,
            "probe": probe,
        }

    return {
        "id": ch.id,
        "engine": engine,
        "stream_url": f"/stream/{ch.id}",
        "mode": mode,
        "transcoded": False,
        "can_transcode": mode != "direct",
        "compatibility": compatibility,
        "probe": probe,
    }


@app.get("/api/v1/tv/channels/{channel_id}/transcode")
async def tv_channel_transcode(channel_id: int, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved":
        raise HTTPException(status_code=404, detail="Channel not available")
    source = db.get(Source, ch.source_id)
    if not source or not source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(status_code=404, detail="Channel not available")
    if getattr(ch, "playback_mode", "auto") == "direct":
        raise HTTPException(status_code=409, detail="Channel is configured as Direct only")

    url = decrypt_text(ch.stream_url_enc)
    headers = channel_request_headers(ch)
    try:
        probe = await ffprobe_media_cached(ch.id, url, headers)
    except HTTPException:
        probe = {"ok": False, "video": None, "audio": None, "format_name": "unknown"}
    playlist = await transcode_manager.ensure_started(ch.id, url, headers, probe)
    return {"id": ch.id, "engine": "hls", "stream_url": playlist, "transcoded": True}


@app.get("/transcode/{channel_id}/{filename}")
async def transcode_file(channel_id: int, filename: str, db: Session = Depends(get_db)):
    ch = db.get(Channel, channel_id)
    if not ch or not ch.present or ch.status != "approved" or not ch.source.enabled or is_restricted(ch.name, ch.group_title):
        raise HTTPException(status_code=404, detail="Channel not available")
    path = await transcode_manager.file_path(channel_id, filename)
    if filename.endswith(".m3u8"):
        return FileResponse(path, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="video/mp2t", headers={"Cache-Control": "private, max-age=10"})


@app.get("/admin/channels/{channel_id}/media", response_class=HTMLResponse, include_in_schema=False)
async def channel_media_page(channel_id: int, request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    ch = db.get(Channel, channel_id)
    if not ch:
        raise HTTPException(status_code=404)
    url = decrypt_text(ch.stream_url_enc)
    headers = channel_request_headers(ch)
    probe_error = None
    probe = {"format_name": "unknown", "video": None, "audio": None}
    transport = _stream_type(url)
    compatibility = {"compatible": False, "reason": "Not probed"}
    plan = {"video": "h264", "audio": "aac"}
    try:
        probe = await ffprobe_media_cached(ch.id, url, headers, ttl=30)
        transport = transport_engine(probe, url)
        compatibility = browser_compatibility(probe, transport)
        plan = transcode_plan(probe)
    except HTTPException as exc:
        probe_error = str(exc.detail)

    return templates.TemplateResponse(request, "channel_media.html", {
        "csrf": csrf_token(request),
        "env": settings.app_env,
        "channel": ch,
        "probe": probe,
        "probe_error": probe_error,
        "transport": transport,
        "compatibility": compatibility,
        "plan": plan,
        "transcode": transcode_manager.status(ch.id),
    })



@app.post("/admin/channels/{channel_id}/test-transcode", include_in_schema=False)
async def channel_test_transcode(
    channel_id: int,
    request: Request,
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)

    ch = db.get(Channel, channel_id)
    if not ch:
        raise HTTPException(status_code=404)

    source = db.get(Source, ch.source_id)
    if not source or not source.enabled:
        raise HTTPException(status_code=404)

    url = decrypt_text(ch.stream_url_enc)
    headers = channel_request_headers(ch)

    try:
        probe = await ffprobe_media_cached(ch.id, url, headers, ttl=0)
    except HTTPException:
        probe = {"ok": False, "video": None, "audio": None, "format_name": "unknown"}

    try:
        await transcode_manager.ensure_started(ch.id, url, headers, probe)
    except HTTPException:
        pass

    return RedirectResponse(f"/admin/channels/{channel_id}/media", status_code=303)


@app.post("/admin/channels/{channel_id}/playback-mode", include_in_schema=False)
def channel_playback_mode(
    channel_id: int,
    request: Request,
    playback_mode: str = Form(...),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    if playback_mode not in {"auto", "direct", "transcode"}:
        raise HTTPException(status_code=400, detail="Invalid playback mode")
    ch = db.scalar(select(Channel).where(Channel.id == channel_id).with_for_update())
    if not ch:
        raise HTTPException(status_code=404)
    if ch.playback_mode != playback_mode:
        ch.playback_mode = playback_mode
        prior_check = db.get(ChannelPlaybackCheck, channel_id)
        if prior_check:
            db.delete(prior_check)
    db.add(AuditLog(event_type="channel_playback_mode", details=f"channel={ch.id} mode={playback_mode}"))
    db.commit()
    return RedirectResponse(f"/admin/channels/{channel_id}/media", status_code=303)



@app.get("/admin/vod", response_class=HTMLResponse, include_in_schema=False)
def vod_admin_page(request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    titles = db.execute(select(VodTitle).order_by(VodTitle.id.desc())).scalars().all()
    return templates.TemplateResponse(request, "vod.html", {"csrf": csrf_token(request), "env": settings.app_env, "titles": titles, "vod_notice": request.session.pop("vod_notice", None)})


@app.post("/admin/vod", include_in_schema=False)
def vod_create_title(request: Request, content_type: str = Form(...), title: str = Form(...), original_title: str = Form(""), year: str = Form(""), genre: str = Form(""), age_rating: str = Form(""), test_only: bool = Form(False), csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request): return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    if content_type not in {"movie", "series"}: raise HTTPException(400, "Invalid VOD type")
    if test_only and settings.app_env != "lab": raise HTTPException(400, "Test content is LAB-only")
    row = VodTitle(content_type=content_type, title=title.strip()[:300], original_title=original_title.strip()[:300] or None, year=int(year) if year.strip().isdigit() else None, genre=genre.strip()[:300] or None, age_rating=age_rating.strip()[:32] or None, test_only=test_only)
    db.add(row); db.flush(); db.add(AuditLog(event_type="vod_title_created", details=f"title={row.id} type={row.content_type}")); db.commit()
    return RedirectResponse(f"/admin/vod/{row.id}", status_code=303)


@app.get("/admin/vod/{title_id}", response_class=HTMLResponse, include_in_schema=False)
def vod_title_page(title_id: int, request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate: return gate
    row = db.get(VodTitle, title_id)
    if not row: raise HTTPException(404)
    return templates.TemplateResponse(request, "vod_detail.html", {"csrf": csrf_token(request), "env": settings.app_env, "title": row, "translations": _vod_translation_map(row), "languages": supported_languages(), "main_asset": movie_asset(row) if row.content_type == "movie" else None, "available": title_available(row), "vod_notice": request.session.pop("vod_notice", None)})



def _locked_vod_title(db: Session, title_id: int) -> VodTitle | None:
    return db.scalar(
        select(VodTitle).where(VodTitle.id == title_id).with_for_update()
        .execution_options(populate_existing=True)
    )


def _vod_episode_in_title(db: Session, title_id: int, episode_id: int) -> VodEpisode:
    episode = db.scalar(
        select(VodEpisode)
        .join(VodSeason, VodEpisode.season_id == VodSeason.id)
        .where(VodEpisode.id == episode_id, VodSeason.series_id == title_id)
    )
    if episode is None:
        raise HTTPException(404, "Episode not found")
    return episode


def _vod_delete_confirmation(request: Request, title: VodTitle, episode: VodEpisode | None = None):
    title_url = f"/admin/vod/{title.id}"
    action = f"{title_url}/episodes/{episode.id}/delete" if episode else f"{title_url}/delete"
    return templates.TemplateResponse(request, "vod_delete.html", {
        "csrf": csrf_token(request), "env": settings.app_env, "title": title,
        "episode": episode, "action": action, "cancel_url": title_url,
    })


@app.get("/admin/vod/{title_id}/delete", response_class=HTMLResponse, include_in_schema=False)
def confirm_vod_title_deletion(title_id: int, request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    title = db.get(VodTitle, title_id)
    if title is None:
        raise HTTPException(404, "Title not found")
    return _vod_delete_confirmation(request, title)


@app.get("/admin/vod/{title_id}/episodes/{episode_id}/delete", response_class=HTMLResponse, include_in_schema=False)
def confirm_vod_episode_deletion(title_id: int, episode_id: int, request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    episode = _vod_episode_in_title(db, title_id, episode_id)
    return _vod_delete_confirmation(request, episode.season.series, episode)


@app.post("/admin/vod/{title_id}/delete", include_in_schema=False)
def delete_vod_title(title_id: int, request: Request, background_tasks: BackgroundTasks,
                     csrf: str = Form(...), confirmed: bool = Form(False), db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    verify_csrf(request, csrf)
    if not confirmed:
        raise HTTPException(400, "Confirm deletion to continue")
    title = _locked_vod_title(db, title_id)
    if title is None:
        raise HTTPException(404, "Title not found")
    queue_vod_removal(db, title)
    background_tasks.add_task(_run_vod_cleanup)
    request.session["vod_notice"] = "Title deleted. Its unshared uploaded files are scheduled for removal."
    return RedirectResponse("/admin/vod", status_code=303)


@app.post("/admin/vod/{title_id}/episodes/{episode_id}/delete", include_in_schema=False)
def delete_vod_episode(title_id: int, episode_id: int, request: Request, background_tasks: BackgroundTasks,
                       csrf: str = Form(...), confirmed: bool = Form(False), db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    verify_csrf(request, csrf)
    if not confirmed:
        raise HTTPException(400, "Confirm deletion to continue")
    if _locked_vod_title(db, title_id) is None:
        raise HTTPException(404, "Title not found")
    episode = _vod_episode_in_title(db, title_id, episode_id)
    queue_vod_removal(db, episode)
    background_tasks.add_task(_run_vod_cleanup)
    request.session["vod_notice"] = "Episode deleted. Its unshared uploaded files are scheduled for removal."
    return RedirectResponse(f"/admin/vod/{title_id}", status_code=303)


@app.post("/admin/vod/{title_id}/edit", include_in_schema=False)
def vod_edit_title(title_id: int, request: Request, title: str = Form(...), original_title: str = Form(""), description: str = Form(""), year: str = Form(""), genre: str = Form(""), age_rating: str = Form(""), poster_url: str = Form(""), backdrop_url: str = Form(""), featured: bool = Form(False), published: bool = Form(False), csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request): return RedirectResponse("/login", 302)
    verify_csrf(request, csrf); row = db.get(VodTitle, title_id)
    if not row: raise HTTPException(404)
    row.title=title.strip()[:300]; row.original_title=original_title.strip()[:300] or None; row.description=description.strip() or None; row.year=int(year) if year.strip().isdigit() else None; row.genre=genre.strip()[:300] or None; row.age_rating=age_rating.strip()[:32] or None; row.poster_url=poster_url.strip() or None; row.backdrop_url=backdrop_url.strip() or None; row.featured=featured; row.published=published
    db.add(AuditLog(event_type="vod_title_updated", details=f"title={row.id} published={row.published}")); db.commit(); return RedirectResponse(f"/admin/vod/{row.id}",303)


@app.post("/admin/vod/{title_id}/translations", include_in_schema=False)
async def vod_save_translations(title_id: int, request: Request, csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request): return RedirectResponse("/login",302)
    verify_csrf(request, csrf); row=db.get(VodTitle,title_id)
    if not row: raise HTTPException(404)
    form=await request.form(); existing=_vod_translation_map(row)
    for code in SUPPORTED_CODES:
        t=(form.get(f"title_{code}") or "").strip(); d=(form.get(f"description_{code}") or "").strip()
        tr=existing.get(code)
        if not tr and (t or d): tr=VodTranslation(title_id=row.id, language_code=code); db.add(tr)
        if tr: tr.title=t[:300] or None; tr.description=d or None
    db.add(AuditLog(event_type="vod_translations_updated", details=f"title={row.id}")); db.commit(); return RedirectResponse(f"/admin/vod/{row.id}",303)


@app.post("/admin/vod/{title_id}/licenses", include_in_schema=False)
def vod_add_license(title_id:int, request:Request, provider:str=Form(...), license_number:str=Form(""), season_id:str=Form(""), valid_from:str=Form(""), valid_until:str=Form(""), territory:str=Form(""), hospitality_allowed:bool=Form(False), in_room_vod_allowed:bool=Form(False), notes:str=Form(""), csrf:str=Form(...), db:Session=Depends(get_db)):
    if not is_admin(request): return RedirectResponse("/login",302)
    verify_csrf(request,csrf); row=db.get(VodTitle,title_id)
    if not row: raise HTTPException(404)
    sid=int(season_id) if season_id.strip().isdigit() else None
    if sid and not db.get(VodSeason,sid): raise HTTPException(400,"Season not found")
    vf=_parse_optional_date(valid_from); vu=_parse_optional_date(valid_until)
    if vf and vu and vu < vf: raise HTTPException(400,"License end date is before start date")
    lic=VodLicense(title_id=row.id, season_id=sid, provider=provider.strip()[:240], license_number=license_number.strip()[:240] or None, valid_from=vf, valid_until=vu, territory=territory.strip()[:160] or None, hospitality_allowed=hospitality_allowed, in_room_vod_allowed=in_room_vod_allowed, notes=notes.strip() or None)
    db.add(lic); db.add(AuditLog(event_type="vod_license_added", details=f"title={row.id} provider={lic.provider} season={sid}")); db.commit(); return RedirectResponse(f"/admin/vod/{row.id}",303)


@app.post("/admin/vod/{title_id}/movie-upload", include_in_schema=False)
async def vod_movie_upload(title_id: int, request: Request, media_file: UploadFile = File(...),
                           csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    row = db.get(VodTitle, title_id)
    if not row or row.content_type != "movie":
        raise HTTPException(404)
    filename, relative, mime, size = await save_video_upload(media_file, f"movies/{title_id}")
    row = _locked_vod_title(db, title_id)
    if not row or row.content_type != "movie":
        (media_root() / relative).unlink(missing_ok=True)
        raise HTTPException(404, "Movie no longer exists")
    for asset in row.assets:
        if asset.kind == "main":
            asset.active = False
    db.add(VodAsset(title_id=title_id, kind="main", filename=filename, relative_path=relative,
                    mime_type=mime, size_bytes=size, active=True))
    db.add(AuditLog(event_type="vod_movie_uploaded", details=f"title={title_id} bytes={size}"))
    db.commit()
    return RedirectResponse(f"/admin/vod/{title_id}", status_code=303)


@app.post("/admin/vod/{title_id}/seasons", include_in_schema=False)
def vod_add_season(title_id:int, request:Request, season_number:int=Form(...), season_title:str=Form(""), csrf:str=Form(...), db:Session=Depends(get_db)):
    if not is_admin(request): return RedirectResponse("/login",302)
    verify_csrf(request,csrf); row=db.get(VodTitle,title_id)
    if not row or row.content_type!="series": raise HTTPException(404)
    if db.execute(select(VodSeason).where(VodSeason.series_id==row.id,VodSeason.season_number==season_number)).scalar_one_or_none(): raise HTTPException(400,"Season already exists")
    season=VodSeason(series_id=row.id,season_number=season_number,title=season_title.strip()[:300] or None,published=True); db.add(season); db.add(AuditLog(event_type="vod_season_created",details=f"title={row.id} season={season_number}")); db.commit(); return RedirectResponse(f"/admin/vod/{row.id}",303)


@app.post("/admin/vod/seasons/{season_id}/episodes", include_in_schema=False)
async def vod_add_episode(season_id: int, request: Request, episode_number: int = Form(...),
                          episode_title: str = Form(...), media_file: UploadFile = File(...),
                          csrf: str = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    season = db.get(VodSeason, season_id)
    if season is None:
        raise HTTPException(404)
    title_id = season.series_id
    season_number = season.season_number
    same_episode = select(VodEpisode.id).where(
        VodEpisode.season_id == season_id, VodEpisode.episode_number == episode_number
    )
    if db.scalar(same_episode) is not None:
        raise HTTPException(400, "Episode already exists")
    filename, relative, mime, size = await save_video_upload(
        media_file, f"series/{title_id}/season-{season_number}/episode-{episode_number}"
    )
    if _locked_vod_title(db, title_id) is None:
        (media_root() / relative).unlink(missing_ok=True)
        raise HTTPException(404, "Series no longer exists")
    if db.scalar(same_episode) is not None:
        (media_root() / relative).unlink(missing_ok=True)
        raise HTTPException(400, "Episode already exists")
    episode = VodEpisode(season_id=season_id, episode_number=episode_number,
                         title=episode_title.strip()[:300], published=True)
    episode.assets.append(VodAsset(kind="main", filename=filename, relative_path=relative,
                                   mime_type=mime, size_bytes=size, active=True))
    db.add(episode)
    db.add(AuditLog(event_type="vod_episode_created",
                    details=f"series={title_id} season={season_number} episode={episode_number}"))
    db.commit()
    return RedirectResponse(f"/admin/vod/{title_id}", status_code=303)


def _vod_progress_for(db:Session, device:Device|None, asset:VodAsset|None):
    if not device or not asset: return None
    return db.execute(select(PlaybackProgress).where(PlaybackProgress.device_id==device.id,PlaybackProgress.asset_id==asset.id)).scalar_one_or_none()



def _available_vod_asset_or_404(db: Session, asset_id: int) -> VodAsset:
    asset = db.get(VodAsset, asset_id)
    if not asset or not asset.active:
        raise HTTPException(status_code=404)
    title = asset.title_ref if asset.title_ref else (asset.episode.season.series if asset.episode else None)
    if not title or not title.published:
        raise HTTPException(status_code=404)
    if asset.episode:
        if not asset.episode.published or not asset.episode.season.published or not title_has_valid_license(title, asset.episode.season_id):
            raise HTTPException(status_code=404)
    elif not title_has_valid_license(title):
        raise HTTPException(status_code=404)
    path = absolute_asset_path(asset)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Media file missing")
    return asset

@app.get("/api/v1/vod/titles")
def vod_api_titles(type: str = Query("movie"), lang: str = Query("en"), device_uid: str = Query(""), db:Session=Depends(get_db)):
    if type not in {"movie","series"}: raise HTTPException(400,"Invalid VOD type")
    if lang not in SUPPORTED_CODES: lang="en"
    device=db.execute(select(Device).where(Device.device_uid==device_uid)).scalar_one_or_none() if device_uid else None
    rows=db.execute(select(VodTitle).where(VodTitle.content_type==type,VodTitle.published==True).order_by(VodTitle.featured.desc(),VodTitle.year.desc().nullslast(),VodTitle.title)).scalars().all()
    items=[]
    for row in rows:
        if not title_available(row): continue
        display,description=translated_title(row,lang); asset=movie_asset(row) if type=="movie" else None; progress=_vod_progress_for(db,device,asset)
        items.append({"id":row.id,"type":row.content_type,"title":display,"description":description,"year":row.year,"genre":row.genre,"age_rating":row.age_rating,"poster_url":row.poster_url,"backdrop_url":row.backdrop_url,"featured":row.featured,"progress_seconds":progress.position_seconds if progress else 0,"duration_seconds":progress.duration_seconds if progress else 0})
    return {"items":items,"total":len(items)}


@app.get("/api/v1/vod/titles/{title_id}")
def vod_api_title(title_id:int, lang:str=Query("en"), device_uid:str=Query(""), db:Session=Depends(get_db)):
    row=db.get(VodTitle,title_id)
    if not row or not title_available(row): raise HTTPException(404)
    if lang not in SUPPORTED_CODES: lang="en"
    device=db.execute(select(Device).where(Device.device_uid==device_uid)).scalar_one_or_none() if device_uid else None
    display,description=translated_title(row,lang)
    result={"id":row.id,"type":row.content_type,"title":display,"description":description,"year":row.year,"genre":row.genre,"age_rating":row.age_rating,"poster_url":row.poster_url,"backdrop_url":row.backdrop_url,"featured":row.featured}
    if row.content_type=="movie":
        asset=movie_asset(row); result["asset"]=_vod_asset_json(asset,_vod_progress_for(db,device,asset))
    else:
        seasons=[]
        for season in sorted(row.seasons,key=lambda x:x.season_number):
            if not season.published or not title_has_valid_license(row,season.id): continue
            episodes=[]
            for ep in sorted(season.episodes,key=lambda x:x.episode_number):
                asset=episode_asset(ep)
                if not ep.published or not asset: continue
                episodes.append({"id":ep.id,"episode_number":ep.episode_number,"title":ep.title,"description":ep.description or "","thumbnail_url":ep.thumbnail_url,"asset":_vod_asset_json(asset,_vod_progress_for(db,device,asset))})
            if episodes: seasons.append({"id":season.id,"season_number":season.season_number,"title":season.title,"episodes":episodes})
        result["seasons"]=seasons
    return result



@app.get("/api/v1/vod/assets/{asset_id}/playback")
async def vod_asset_playback(
    asset_id: int,
    force_transcode: bool = Query(False),
    db: Session = Depends(get_db),
):
    asset = _available_vod_asset_or_404(db, asset_id)
    path = absolute_asset_path(asset)
    probe = await ffprobe_local_media(asset.id, path)
    compatibility = vod_browser_compatibility(probe, path)

    if compatibility["compatible"] and not force_transcode:
        return {
            "asset_id": asset.id,
            "engine": "file",
            "stream_url": f"/api/v1/vod/assets/{asset.id}/stream",
            "transcoded": False,
            "probe": probe,
            "compatibility": compatibility,
        }

    stream_url = await vod_transcode_manager.ensure_started(asset.id, path, probe)
    return {
        "asset_id": asset.id,
        "engine": "hls",
        "stream_url": stream_url,
        "transcoded": True,
        "probe": probe,
        "compatibility": compatibility,
        "forced": force_transcode,
    }


@app.get("/vod-transcode/{asset_id}/{filename}", include_in_schema=False)
async def vod_transcode_file(asset_id: int, filename: str, db: Session = Depends(get_db)):
    _available_vod_asset_or_404(db, asset_id)
    path = await vod_transcode_manager.file_path(asset_id, filename)
    if filename.endswith(".m3u8"):
        return FileResponse(path, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="video/mp2t", headers={"Cache-Control": "no-store"})


@app.api_route("/api/v1/vod/assets/{asset_id}/stream", methods=["GET", "HEAD"])
def vod_stream_asset(asset_id: int, request: Request, db: Session = Depends(get_db)):
    asset = _available_vod_asset_or_404(db, asset_id)
    path = absolute_asset_path(asset)
    size = path.stat().st_size

    # Never trust the browser-supplied upload MIME as the only source of truth.
    # Chrome is much happier when MP4 is explicitly served as video/mp4.
    guessed_mime = mimetypes.guess_type(path.name)[0]
    mime = guessed_mime or asset.mime_type or "application/octet-stream"
    if path.suffix.lower() in {".mp4", ".m4v"}:
        mime = "video/mp4"
    elif path.suffix.lower() == ".webm":
        mime = "video/webm"

    common_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=0, must-revalidate",
        "X-Content-Type-Options": "nosniff",
    }

    if request.method == "HEAD":
        return Response(status_code=200, media_type=mime, headers={**common_headers, "Content-Length": str(size)})

    range_header = (request.headers.get("range") or "").strip()
    if not range_header:
        return FileResponse(path, media_type=mime, headers=common_headers)

    # Only one byte range is needed by HTML5 video. Explicitly reject a
    # multipart Range instead of mis-parsing it.
    if not range_header.lower().startswith("bytes=") or "," in range_header:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **common_headers})

    spec = range_header[6:].strip()
    match = re.fullmatch(r"(\d*)-(\d*)", spec)
    if not match or (not match.group(1) and not match.group(2)):
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **common_headers})

    first, last = match.groups()
    if first:
        start = int(first)
        end = int(last) if last else size - 1
        if start >= size or start < 0:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **common_headers})
        end = min(end, size - 1)
        if end < start:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **common_headers})
    else:
        # Suffix form: bytes=-500 means the final 500 bytes.
        suffix_length = int(last)
        if suffix_length <= 0:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **common_headers})
        suffix_length = min(suffix_length, size)
        start = size - suffix_length
        end = size - 1

    length = end - start + 1

    def iterator():
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        iterator(),
        status_code=206,
        media_type=mime,
        headers={
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        },
    )


@app.post("/api/v1/vod/progress")
def vod_save_progress(payload:dict=Body(...),db:Session=Depends(get_db)):
    device=resolve_device(db,str(payload.get("device_uid","")).strip()); asset_id=int(payload.get("asset_id") or 0); asset=db.get(VodAsset,asset_id)
    if not asset: raise HTTPException(404)
    position=max(0,int(float(payload.get("position_seconds") or 0))); duration=max(0,int(float(payload.get("duration_seconds") or 0))); completed=bool(duration and position>=max(0,duration-30))
    row=db.execute(select(PlaybackProgress).where(PlaybackProgress.device_id==device.id,PlaybackProgress.asset_id==asset.id)).scalar_one_or_none()
    if not row: row=PlaybackProgress(device_id=device.id,asset_id=asset.id); db.add(row)
    row.position_seconds=0 if completed else position; row.duration_seconds=duration; row.completed=completed; row.updated_at=datetime.now(timezone.utc); db.commit(); return {"ok":True,"completed":completed}


@app.get("/tv", response_class=HTMLResponse, include_in_schema=False)
def tv_simulator(request: Request):
    return templates.TemplateResponse(request, "tv.html")

@app.get("/api/v1/languages")
def api_languages():
    return supported_languages()

@app.get("/api/v1/i18n/{language_code}")
def api_i18n(language_code: str):
    return get_translation(language_code)

@app.post("/api/v1/tv/devices/register")
@app.post("/api/v1/lab/devices/register", include_in_schema=False)
def register_tv_device(request: Request, payload: dict = Body(...), db: Session = Depends(get_db)):
    legacy_lab = request.url.path == "/api/v1/lab/devices/register"
    if not settings.tv_device_registration or (legacy_lab and settings.app_env != "lab"):
        raise HTTPException(404)

    device_uid = str(payload.get("device_uid", "")).strip()[:160]
    if not device_uid:
        raise HTTPException(400, "device_uid is required")
    language = str(payload.get("language_code") or "").lower().strip() or None
    if language and language not in SUPPORTED_CODES:
        raise HTTPException(400, "Unsupported language")

    seen = datetime.now(timezone.utc)
    display_name = str(payload.get("display_name") or "")[:160] or None
    platform = str(payload.get("platform") or "")[:40] or None
    added = db.scalar(
        pg_insert(Device)
        .values(device_uid=device_uid, display_name=display_name or "TV",
                platform=platform or "web-tv-simulator", language_code=language, last_seen_at=seen)
        .on_conflict_do_nothing(index_elements=[Device.device_uid])
        .returning(Device.id)
    )
    device = db.scalar(select(Device).where(Device.device_uid == device_uid).with_for_update())
    if added is not None:
        db.add(AuditLog(event_type="tv_device_registered", details=f"device={device.id}"))
    else:
        device.last_seen_at = seen
        if language:
            device.language_code = language
        if display_name:
            device.display_name = display_name
        if platform:
            device.platform = platform
    db.commit()

    return {
        "id": device.id,
        "device_uid": device.device_uid,
        "language_code": device.language_code,
        "room": (
            {"id": device.room.id, "number": device.room.number, "name": device.room.name}
            if device.room else None
        ),
    }


@app.get("/admin/rooms", response_class=HTMLResponse, include_in_schema=False)
def rooms_page(request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    rooms = db.execute(select(Room).order_by(Room.number)).scalars().all()
    return templates.TemplateResponse(request, "rooms.html", {
        "csrf": csrf_token(request),
        "env": settings.app_env,
        "rooms": rooms,
        "languages": supported_languages(),
    })

@app.post("/admin/rooms", include_in_schema=False)
def create_room(
    request: Request,
    number: str = Form(...),
    name: str = Form(""),
    default_language: str = Form("en"),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    number = number.strip()[:40]
    if default_language not in SUPPORTED_CODES:
        raise HTTPException(status_code=400, detail="Unsupported language")
    if db.execute(select(Room).where(Room.number == number)).scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Room already exists")

    room = Room(
        number=number,
        name=name.strip()[:160] or None,
        default_language=default_language,
    )
    db.add(room)
    db.flush()
    db.add(AuditLog(event_type="room_created", details=f"room={room.id} number={room.number}"))
    db.commit()
    return RedirectResponse("/admin/rooms", status_code=303)

@app.get("/admin/devices", response_class=HTMLResponse, include_in_schema=False)
def devices_page(request: Request, db: Session = Depends(get_db)):
    gate = redirect_login_if_needed(request)
    if gate:
        return gate
    devices = db.execute(select(Device).order_by(Device.id.desc())).scalars().all()
    rooms = db.execute(select(Room).where(Room.enabled == True).order_by(Room.number)).scalars().all()
    return templates.TemplateResponse(request, "devices.html", {
        "csrf": csrf_token(request),
        "env": settings.app_env,
        "devices": devices,
        "rooms": rooms,
    })

@app.post("/admin/devices/{device_id}/assign", include_in_schema=False)
def assign_device(
    device_id: int,
    request: Request,
    room_id: str = Form(""),
    csrf: str = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/login", status_code=302)
    verify_csrf(request, csrf)
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(status_code=404)

    if room_id.strip():
        room = db.get(Room, int(room_id))
        if not room:
            raise HTTPException(status_code=404, detail="Room not found")
        device.room_id = room.id
        if not device.language_code:
            device.language_code = room.default_language
    else:
        device.room_id = None

    db.add(AuditLog(event_type="device_room_assignment", details=f"device={device.id} room={device.room_id}"))
    db.commit()
    return RedirectResponse("/admin/devices", status_code=303)
