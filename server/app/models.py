from datetime import date, datetime, timezone
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base

def utcnow():
    return datetime.now(timezone.utc)

class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    playlist_url_enc: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), default="url", nullable=False)
    playlist_content_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    epg_url_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    test_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_channel_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    channels: Mapped[list["Channel"]] = relationship(back_populates="source", cascade="all, delete-orphan")

class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (UniqueConstraint("source_id", "external_key", name="uq_channel_source_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    external_key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    tvg_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    tvg_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    logo: Mapped[str | None] = mapped_column(Text, nullable=True)
    group_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    stream_url_enc: Mapped[str] = mapped_column(Text, nullable=False)
    stream_headers_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    playback_mode: Mapped[str] = mapped_column(String(16), default="auto", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    present: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    source: Mapped[Source] = relationship(back_populates="channels")

class ChannelPlaybackCheck(Base):
    __tablename__ = "channel_playback_checks"

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    method: Mapped[str | None] = mapped_column(String(12))

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    details: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    default_language: Mapped[str] = mapped_column(String(8), default="en", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    devices: Mapped[list["Device"]] = relationship(back_populates="room")

class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_uid: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True, index=True)
    language_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    platform: Mapped[str] = mapped_column(String(40), default="android-tv", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    room: Mapped[Room | None] = relationship(back_populates="devices")


class VodTitle(Base):
    __tablename__ = "vod_titles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # movie | series
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    original_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    genre: Mapped[str | None] = mapped_column(String(300), nullable=True)
    age_rating: Mapped[str | None] = mapped_column(String(32), nullable=True)
    poster_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    backdrop_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    test_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    translations: Mapped[list["VodTranslation"]] = relationship(back_populates="title_ref", cascade="all, delete-orphan")
    seasons: Mapped[list["VodSeason"]] = relationship(back_populates="series", cascade="all, delete-orphan")
    assets: Mapped[list["VodAsset"]] = relationship(back_populates="title_ref", cascade="all, delete-orphan")
    licenses: Mapped[list["VodLicense"]] = relationship(back_populates="title_ref", cascade="all, delete-orphan")


class VodTranslation(Base):
    __tablename__ = "vod_translations"
    __table_args__ = (UniqueConstraint("title_id", "language_code", name="uq_vod_translation_language"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("vod_titles.id", ondelete="CASCADE"), index=True)
    language_code: Mapped[str] = mapped_column(String(8), nullable=False)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    title_ref: Mapped[VodTitle] = relationship(back_populates="translations")


class VodSeason(Base):
    __tablename__ = "vod_seasons"
    __table_args__ = (UniqueConstraint("series_id", "season_number", name="uq_vod_series_season"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("vod_titles.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    poster_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    series: Mapped[VodTitle] = relationship(back_populates="seasons")
    episodes: Mapped[list["VodEpisode"]] = relationship(back_populates="season", cascade="all, delete-orphan")
    licenses: Mapped[list["VodLicense"]] = relationship(back_populates="season", cascade="all, delete-orphan")


class VodEpisode(Base):
    __tablename__ = "vod_episodes"
    __table_args__ = (UniqueConstraint("season_id", "episode_number", name="uq_vod_season_episode"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("vod_seasons.id", ondelete="CASCADE"), index=True)
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    season: Mapped[VodSeason] = relationship(back_populates="episodes")
    assets: Mapped[list["VodAsset"]] = relationship(back_populates="episode", cascade="all, delete-orphan")


class VodAsset(Base):
    __tablename__ = "vod_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title_id: Mapped[int | None] = mapped_column(ForeignKey("vod_titles.id", ondelete="CASCADE"), nullable=True, index=True)
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("vod_episodes.id", ondelete="CASCADE"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24), default="main", nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    title_ref: Mapped[VodTitle | None] = relationship(back_populates="assets")
    episode: Mapped[VodEpisode | None] = relationship(back_populates="assets")
    progress_rows: Mapped[list["PlaybackProgress"]] = relationship(back_populates="asset", cascade="all, delete-orphan")


class VodLicense(Base):
    __tablename__ = "vod_licenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("vod_titles.id", ondelete="CASCADE"), index=True)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("vod_seasons.id", ondelete="CASCADE"), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(240), nullable=False)
    license_number: Mapped[str | None] = mapped_column(String(240), nullable=True)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    territory: Mapped[str | None] = mapped_column(String(160), nullable=True)
    hospitality_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    in_room_vod_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    title_ref: Mapped[VodTitle] = relationship(back_populates="licenses")
    season: Mapped[VodSeason | None] = relationship(back_populates="licenses")


class PlaybackProgress(Base):
    __tablename__ = "playback_progress"
    __table_args__ = (UniqueConstraint("device_id", "asset_id", name="uq_playback_device_asset"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("vod_assets.id", ondelete="CASCADE"), index=True)
    position_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    asset: Mapped[VodAsset] = relationship(back_populates="progress_rows")


class PendingVodMediaRemoval(Base):
    __tablename__ = "vod_media_removals"

    relative_path: Mapped[str] = mapped_column(Text, primary_key=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
