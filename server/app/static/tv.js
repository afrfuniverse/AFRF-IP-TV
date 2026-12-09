const state = {
  language: localStorage.getItem("hotel_tv_language"),
  translations: null,
  deviceUid: localStorage.getItem("hotel_tv_device_uid"),
  room: null,
  categories: [],
  categoryTotal: 0,
  selectedGroup: "",
  channelQuery: "",
  channels: [],
  channelOffset: 0,
  channelLimit: 100,
  hasMoreChannels: false,
  selectedChannelId: null,
  playingChannelId: null,
  liveGeneration: 0,
  channelRequest: null,
  hls: null,
  mpegtsPlayer: null,
  vodMode: "movie",
  vodItems: [],
  vodSelected: null,
  vodProgressTimer: null,
  vodCurrentAssetId: null,
  vodHls: null,
  playbackGeneration: 0,
};

const tvBrand = document.getElementById("tv-app").dataset.tvBrand || "AFRF IP TV";
const navigationSession = Date.now().toString(36);

function showGuestHistory(page, replace = false) {
  const method = replace ? "replaceState" : "pushState";
  history[method]({...history.state, tvSession: navigationSession, tvPage: page}, "");
}

function isGuestHistory(page) {
  return history.state?.tvSession === navigationSession && history.state.tvPage === page;
}

function currentScreen() {
  return document.querySelector(".screen:not(.hidden)")?.id;
}

function focusable(selector, scope = document) {
  return [...scope.querySelectorAll(selector)].filter(element =>
    !element.disabled && !element.closest("[hidden], .hidden") && element.getClientRects().length > 0
  );
}

function focusTv(element) {
  if (!element || element.disabled || !element.getClientRects().length) return false;
  element.focus({preventScroll: true});
  element.scrollIntoView({block: "nearest", inline: "nearest"});
  return true;
}

function makeUid() {
  if (crypto.randomUUID) return `websim-${crypto.randomUUID()}`;
  const random = crypto.getRandomValues(new Uint8Array(16));
  return "websim-" + Array.from(random, value => value.toString(16).padStart(2, "0")).join("");
}

async function fetchJson(url, options={}) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

async function loadLanguages() {
  const langs = await fetchJson("/api/v1/languages");
  const grid = document.getElementById("language-grid");
  grid.innerHTML = "";
  langs.forEach(lang => {
    const btn = document.createElement("button");
    btn.className = "language-button";
    btn.dataset.code = lang.code;
    btn.innerHTML = `<strong>${escapeHtml(lang.native_name)}</strong><span>${escapeHtml(lang.name)}</span>`;
    btn.addEventListener("click", () => selectLanguage(lang.code));
    grid.appendChild(btn);
  });
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function registerDevice() {
  if (!state.deviceUid) {
    state.deviceUid = makeUid();
    localStorage.setItem("hotel_tv_device_uid", state.deviceUid);
  }
  const body = {
    device_uid: state.deviceUid,
    display_name: "Browser TV Simulator",
    language_code: state.language,
    platform: "web-tv-simulator"
  };
  try {
    const data = await fetchJson("/api/v1/tv/devices/register", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify(body)
    });
    state.room = data.room;
  } catch (e) {
    console.warn("TV device registration unavailable", e);
  }
}

async function selectLanguage(code) {
  state.language = code;
  localStorage.setItem("hotel_tv_language", code);
  await registerDevice();
  await renderHome();
  if (isGuestHistory("language")) history.back();
}

async function loadTranslations() {
  state.translations = await fetchJson(`/api/v1/i18n/${state.language}`);
  const meta = state.translations._meta || {};
  document.documentElement.lang = state.language;
  document.documentElement.dir = meta.direction || "ltr";
}

function applyTranslations() {
  const t = state.translations;
  document.querySelectorAll("[data-i18n]").forEach(el => {
    el.textContent = t[el.dataset.i18n] || el.dataset.i18n;
  });
  document.getElementById("welcome-text").textContent = t.welcome;
  document.getElementById("hero-title").textContent = t.welcome;
  document.getElementById("change-language").textContent = t.change_language;
  const connected = document.getElementById("connected-label");
  if (connected) connected.textContent = t.connected;
  document.getElementById("live-eyebrow").textContent = t.live_tv_title;
  document.getElementById("live-title").textContent = t.live_tv_title;
  document.getElementById("live-back").setAttribute("aria-label", t.back);
  document.getElementById("channel-search").placeholder = t.search_channels;
  document.getElementById("choose-channel-label").textContent = t.choose_channel;
  document.getElementById("now-playing-label").textContent = t.now_playing;
  document.getElementById("load-more-channels").textContent = t.load_more;
  document.getElementById("live-video").tabIndex = -1;
  const playerBack = document.getElementById("tv-player-back");
  if (playerBack) playerBack.textContent = t.tv_channels || t.channels;
  setTheater(false, false);
  const streamNote = document.getElementById("browser-stream-note");
  if (streamNote) streamNote.textContent = t.browser_stream_note;
}

async function renderHome() {
  await loadTranslations();
  applyTranslations();
  showScreen("home-screen");

  const t = state.translations;
  if (state.room && state.room.number) {
    document.getElementById("room-title").textContent = `${t.room} ${state.room.number}`;
    document.getElementById("device-message").textContent = `${t.room} ${state.room.number}`;
  } else {
    document.getElementById("room-title").textContent = tvBrand;
    document.getElementById("device-message").textContent = "";
  }
  focusTv(document.querySelector('[data-route="live"]'));
}

function showScreen(id) {
  document.querySelectorAll(".screen").forEach(el => el.classList.add("hidden"));
  document.getElementById(id).classList.remove("hidden");
}

function showToast(text) {
  const toast = document.getElementById("toast");
  toast.textContent = text;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 1800);
}

function roomLabel() {
  const t = state.translations;
  return state.room?.number ? `${t.room} ${state.room.number}` : tvBrand;
}

async function openLiveTv() {
  if (currentScreen() === "live-screen") return;
  const generation = ++state.liveGeneration;
  if (!isGuestHistory("live")) showGuestHistory("live");
  showScreen("live-screen");
  focusTv(activeCategory() || document.getElementById("live-back"));
  document.getElementById("live-room-label").textContent = roomLabel();
  await loadCategories(generation);
  if (generation !== state.liveGeneration) return;
  if (document.activeElement?.id === "live-back") focusTv(activeCategory());
  await loadChannels({reset: true});
}

async function loadCategories(generation) {
  try {
    const result = await fetchJson("/api/v1/tv/categories");
    if (generation !== state.liveGeneration) return;
    updateCatalogStatus(result.hotel_catalog);
    state.categories = result.items || [];
    if (!state.categories.some(category => category.name === state.selectedGroup)) state.selectedGroup = "";
    state.categoryTotal = result.total || 0;
    renderCategories();
  } catch (error) {
    if (generation === state.liveGeneration) console.warn("Channel categories unavailable", error);
  }
}

function updateCatalogStatus(status) {
  const note = document.getElementById("tv-catalog-status");
  const message = {
    stale: state.translations.tv_catalog_stale,
    unavailable: state.translations.tv_catalog_unavailable,
    demo: state.translations.tv_catalog_demo,
  }[status];
  note.textContent = message || "";
  note.classList.toggle("hidden", !message);
}

function categoryOptions() {
  return [{name: "", label: state.translations.all_channels, count: state.categoryTotal}, ...state.categories];
}

function selectCategory(name) {
  if (state.selectedGroup === name) return;
  clearTimeout(searchTimer);
  state.selectedGroup = name;
  updateCategorySelection();
  loadChannels({reset: true});
}

function renderCategories() {
  const strip = document.getElementById("category-strip");
  const focusedGroup = document.activeElement?.dataset.tvGroup;
  strip.innerHTML = "";
  categoryOptions().forEach(category => {
    const button = document.createElement("button");
    button.className = "category-button";
    button.dataset.tvGroup = category.name;
    button.innerHTML = `<span dir="auto">${escapeHtml(category.label || displayChannelName(category.name))}</span><small>${category.count}</small>`;
    button.addEventListener("click", () => selectCategory(category.name));
    strip.appendChild(button);
  });
  updateCategorySelection();
  if (focusedGroup !== undefined) {
    const restored = [...strip.children].find(button => button.dataset.tvGroup === focusedGroup);
    focusTv(restored || activeCategory());
  }
  requestAnimationFrame(updateCategoryArrows);
}

function updateCategorySelection() {
  document.getElementById("tv-category-current").textContent =
    state.selectedGroup ? displayChannelName(state.selectedGroup) : state.translations.all_channels;
  document.querySelectorAll(".category-button, .crow-category-option").forEach(button => {
    const selected = button.dataset.tvGroup === state.selectedGroup;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", String(selected));
  });
}

function activeCategory() {
  return document.querySelector(".category-button.active") || document.querySelector(".category-button");
}

async function loadChannels({reset=false}={}) {
  const list = document.getElementById("channel-list");
  const summary = document.getElementById("channel-summary");
  const loadMore = document.getElementById("load-more-channels");
  if (!reset && (state.channelRequest || !state.hasMoreChannels)) return;
  state.channelRequest?.abort();
  const request = new AbortController();
  state.channelRequest = request;

  if (reset) {
    if (list.contains(document.activeElement) || document.activeElement === loadMore) {
      focusTv(activeCategory() || document.getElementById("channel-search"));
    }
    state.channelOffset = 0;
    state.channels = [];
    state.hasMoreChannels = false;
    loadMore.classList.add("hidden");
    list.innerHTML = `<div class="channel-empty">${escapeHtml(state.translations.loading_channels)}</div>`;
  }
  list.setAttribute("aria-busy", "true");

  const start = state.channelOffset;
  const params = new URLSearchParams({
    limit: String(state.channelLimit),
    offset: String(state.channelOffset),
  });
  if (state.selectedGroup) params.set("group", state.selectedGroup);
  if (state.channelQuery) params.set("q", state.channelQuery);

  try {
    const result = await fetchJson(`/api/v1/tv/channels?${params}`, {signal: request.signal});
    if (request !== state.channelRequest || currentScreen() !== "live-screen") return;
    updateCatalogStatus(result.hotel_catalog);
    const incoming = result.items || [];
    const focusMore = document.activeElement === loadMore;
    state.channels = reset ? incoming : [...state.channels, ...incoming];
    state.channelOffset = state.channels.length;
    state.hasMoreChannels = Boolean(result.has_more);
    renderChannelList();
    summary.textContent = `${result.total} ${state.translations.channels}`;
    loadMore.classList.toggle("hidden", !state.hasMoreChannels);
    if (focusMore && (!reset || !state.hasMoreChannels)) {
      const cards = list.querySelectorAll(".channel-card");
      focusTv(cards[start] || cards[cards.length - 1] || activeCategory());
    }
  } catch (error) {
    if (request !== state.channelRequest || request.signal.aborted) return;
    console.warn("Channel list unavailable", error);
    if (reset) {
      list.innerHTML = `<div class="channel-empty">${escapeHtml(state.translations.channels_unavailable || state.translations.no_channels)}</div>`;
      summary.textContent = "";
    }
  } finally {
    if (request === state.channelRequest) {
      state.channelRequest = null;
      list.removeAttribute("aria-busy");
    }
  }
}

function renderChannelList() {
  const list = document.getElementById("channel-list");
  const focusedId = document.activeElement?.dataset.channelId;
  list.innerHTML = "";
  if (!state.channels.length) {
    list.innerHTML = `<div class="channel-empty">${escapeHtml(state.translations.no_channels)}</div>`;
    return;
  }

  state.channels.forEach((channel, index) => {
    const button = document.createElement("button");
    button.className = "channel-card";
    button.dataset.channelId = channel.id;
    button.dataset.index = index;

    const logo = channel.logo
      ? `<img src="${escapeHtml(channel.logo)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none';this.nextElementSibling.style.display='grid'">`
      : "";
    const fallbackStyle = channel.logo ? 'style="display:none"' : '';
    button.innerHTML = `
      <div class="channel-logo-wrap">${logo}<span class="channel-logo-fallback" ${fallbackStyle}>TV</span></div>
      <div class="channel-copy"><strong dir="auto">${escapeHtml(displayChannelName(channel.name))}</strong></div>
      <span class="channel-play" aria-hidden="true">▶</span>`;
    button.addEventListener("click", () => playChannel(channel));
    list.appendChild(button);
  });
  updatePlayingCards();
  if (focusedId !== undefined) {
    const restored = [...list.children].find(card => card.dataset.channelId === focusedId);
    focusTv(restored || list.firstElementChild);
  }
}

function displayChannelName(value) {
  return String(value || "").replace(/^\s*[|¦│┃]\s*[A-Z]{2,3}\s*[|¦│┃]\s*/u, "").trim() || String(value || "");
}

function updatePlayingCards() {
  document.querySelectorAll(".channel-card").forEach(button => {
    const playing = state.playingChannelId !== null && button.dataset.channelId === String(state.playingChannelId);
    button.classList.toggle("active", playing);
    if (playing) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  });
}

function destroyPlayer() {
  const video = document.getElementById("live-video");
  video.oncanplay = null;
  video.onplaying = null;
  video.onerror = null;
  const {hls, mpegtsPlayer} = state;
  state.hls = null;
  state.mpegtsPlayer = null;
  hls?.destroy();
  try { mpegtsPlayer?.destroy(); } catch (_) {}
  video.pause();
  video.removeAttribute("src");
  video.load();
  document.querySelector(".now-playing-card").classList.add("hidden");
  state.playingChannelId = null;
  updatePlayingCards();
}


async function playChannel(channel) {
  state.selectedChannelId = channel.id;
  state.playbackGeneration += 1;
  const generation = state.playbackGeneration;

  const video = document.getElementById("live-video");
  const placeholder = document.getElementById("player-placeholder");
  const loading = document.getElementById("player-loading");
  const errorBox = document.getElementById("player-error");
  const nowPlaying = document.querySelector(".now-playing-card");
  const name = document.getElementById("now-playing-name");
  const group = document.getElementById("now-playing-group");
  const logo = document.getElementById("now-playing-logo");

  destroyPlayer();
  errorBox.classList.add("hidden");
  placeholder.classList.add("hidden");
  loading.classList.remove("hidden");

  let playbackInfo = null;
  let fallbackStarted = false;
  let finalErrorShown = false;

  const showFinalError = () => {
    if (generation !== state.playbackGeneration || finalErrorShown) return;
    finalErrorShown = true;
    destroyPlayer();
    loading.classList.add("hidden");
    errorBox.textContent = state.translations.channel_error;
    errorBox.classList.remove("hidden");
  };

  const ready = () => {
    if (generation !== state.playbackGeneration || video.paused || video.readyState < 2) return;
    video.onplaying = null;
    name.textContent = displayChannelName(channel.name);
    group.textContent = channel.group || "";
    if (channel.logo) {
      logo.innerHTML = `<img src="${escapeHtml(channel.logo)}" alt="" referrerpolicy="no-referrer">`;
    } else {
      logo.textContent = "TV";
    }
    nowPlaying.classList.remove("hidden");
    state.playingChannelId = channel.id;
    updatePlayingCards();
    loading.classList.add("hidden");
    errorBox.classList.add("hidden");
  };

  const startPlayback = () => {
    if (generation === state.playbackGeneration) video.play().catch(() => {});
  };

  const bindVideoEvents = (fatalHandler) => {
    video.onerror = fatalHandler;
    video.oncanplay = startPlayback;
    video.onplaying = ready;
  };

  const startHls = (url, fatalHandler) => {
    bindVideoEvents(fatalHandler);
    if (window.Hls && Hls.isSupported()) {
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: false,
        backBufferLength: 30,
        manifestLoadingTimeOut: 18000,
        levelLoadingTimeOut: 18000,
        fragLoadingTimeOut: 22000,
      });
      state.hls = hls;
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (state.hls === hls && data.fatal) {
          console.warn("HLS fatal error", data);
          fatalHandler();
        }
      });
      hls.loadSource(url);
      if (state.hls === hls) hls.attachMedia(video);
      return;
    }
    video.src = url;
    video.load();
  };

  const requestFallback = async () => {
    if (generation !== state.playbackGeneration || fallbackStarted) return;
    if (!playbackInfo?.can_transcode || playbackInfo?.transcoded || playbackInfo?.mode === "direct") {
      showFinalError();
      return;
    }
    fallbackStarted = true;
    destroyPlayer();
    loading.classList.remove("hidden");
    errorBox.classList.add("hidden");
    try {
      const fallback = await fetchJson(`/api/v1/tv/channels/${channel.id}/transcode`);
      if (generation !== state.playbackGeneration) return;
      playbackInfo = {...playbackInfo, ...fallback, transcoded: true};
      startHls(fallback.stream_url, showFinalError);
    } catch (error) {
      console.error("FFmpeg fallback error", error);
      showFinalError();
    }
  };

  try {
    playbackInfo = await fetchJson(`/api/v1/tv/channels/${channel.id}/playback`);
    if (generation !== state.playbackGeneration) return;
    const engine = playbackInfo.engine || channel.stream_type || "direct";
    const streamUrl = playbackInfo.stream_url || channel.stream_url;

    if (engine === "hls") {
      startHls(streamUrl, playbackInfo.transcoded ? showFinalError : requestFallback);
      return;
    }

    bindVideoEvents(requestFallback);
    if (engine === "mpegts" && window.mpegts && mpegts.isSupported()) {
      const mpegtsPlayer = mpegts.createPlayer(
        {type: "mpegts", isLive: true, url: streamUrl},
        {enableWorker: true, enableStashBuffer: false, lazyLoad: false, autoCleanupSourceBuffer: true}
      );
      state.mpegtsPlayer = mpegtsPlayer;
      mpegtsPlayer.on(mpegts.Events.ERROR, (...args) => {
        if (state.mpegtsPlayer !== mpegtsPlayer) return;
        console.warn("MPEG-TS player error", ...args);
        requestFallback();
      });
      mpegtsPlayer.attachMediaElement(video);
      if (state.mpegtsPlayer === mpegtsPlayer) mpegtsPlayer.load();
      setTimeout(() => {
        if (state.mpegtsPlayer === mpegtsPlayer) startPlayback();
      }, 250);
      return;
    }

    video.src = streamUrl;
    video.load();
  } catch (error) {
    console.error("Playback selection error", error);
    showFinalError();
  }
}

function finishLiveTv() {
  state.liveGeneration += 1;
  state.playbackGeneration += 1;
  state.channelRequest?.abort();
  state.channelRequest = null;
  clearTimeout(searchTimer);
  setCategoryPicker(false, false);
  setTheater(false, false);
  state.selectedChannelId = null;
  destroyPlayer();
  document.getElementById("player-placeholder").classList.remove("hidden");
  document.getElementById("player-loading").classList.add("hidden");
  document.getElementById("player-error").classList.add("hidden");
  showScreen("home-screen");
  focusTv(document.querySelector('[data-route="live"]'));
}

function closeLiveTv() {
  if (isGuestHistory("live")) history.back();
  else finishLiveTv();
}

function firstChannel() {
  return document.querySelector(".channel-card");
}

function preferredChannel() {
  return focusable(".channel-card").find(card => card.dataset.channelId === String(state.selectedChannelId))
    || firstChannel();
}

function focusChannelList() {
  focusTv(preferredChannel() || activeCategory() || document.getElementById("channel-search"));
}

function setTheater(enabled, restoreFocus = true) {
  const screen = document.getElementById("live-screen");
  screen.classList.toggle("tv-theater", enabled);
  const toggle = document.getElementById("tv-theater-toggle");
  if (toggle) {
    toggle.setAttribute("aria-pressed", String(enabled));
    const text = enabled
      ? state.translations?.tv_exit_fullscreen || "Exit full screen"
      : state.translations?.tv_fullscreen || "Full screen";
    toggle.textContent = text;
  }
  if (!restoreFocus) return;
  if (enabled) focusTv(toggle || document.getElementById("tv-player-back"));
  else focusChannelList();
}

function theaterOpen() {
  return document.getElementById("live-screen").classList.contains("tv-theater");
}

function leaveTheater() {
  if (isGuestHistory("theater")) history.back();
  else setTheater(false);
}

function openLanguagePicker() {
  if (currentScreen() === "home-screen") showGuestHistory("language");
  showScreen("language-screen");
  const buttons = focusable(".language-button");
  focusTv(buttons.find(button => button.dataset.code === state.language) || buttons[0]);
}

function categoryPickerOpen() {
  return !document.getElementById("tv-category-picker").classList.contains("hidden");
}

function setCategoryPicker(open, restoreFocus = true) {
  const toggle = document.getElementById("tv-category-toggle");
  document.getElementById("tv-category-picker").classList.toggle("hidden", !open);
  toggle.setAttribute("aria-expanded", String(open));
  if (!open) {
    if (restoreFocus) focusTv(toggle);
    return;
  }

  const grid = document.getElementById("tv-category-grid");
  grid.replaceChildren();
  for (const category of categoryOptions()) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "crow-category-option";
    button.dataset.tvGroup = category.name;
    button.innerHTML = `<span dir="auto">${escapeHtml(category.label || displayChannelName(category.name))}</span><small>${category.count}</small>`;
    button.addEventListener("click", () => {
      selectCategory(category.name);
      closeCategoryPicker();
    });
    grid.appendChild(button);
  }
  updateCategorySelection();
  focusTv(grid.querySelector(".active") || grid.firstElementChild || document.getElementById("tv-category-close"));
}

function openCategoryPicker() {
  if (!isGuestHistory("categories")) showGuestHistory("categories");
  setCategoryPicker(true);
}

function closeCategoryPicker() {
  if (isGuestHistory("categories")) history.back();
  else setCategoryPicker(false);
}


async function openVod(mode) {
  state.vodMode = mode;
  showScreen("vod-screen");
  document.getElementById("vod-room-label").textContent = roomLabel();
  document.getElementById("vod-eyebrow").textContent = mode === "movie" ? state.translations.movies : state.translations.series;
  document.getElementById("vod-title").textContent = mode === "movie" ? state.translations.movies_title : state.translations.series_title;
  const params = new URLSearchParams({type: mode, lang: state.language || "en", device_uid: state.deviceUid || ""});
  const result = await fetchJson(`/api/v1/vod/titles?${params}`);
  state.vodItems = result.items || [];
  renderVodGrid();
  setTimeout(() => document.querySelector(".vod-card")?.focus(), 0);
}

function renderVodGrid() {
  const grid = document.getElementById("vod-grid");
  grid.innerHTML = "";
  if (!state.vodItems.length) {
    grid.innerHTML = `<div class="vod-empty">${escapeHtml(state.translations.no_vod)}<p class="vod-license-note">${escapeHtml(state.translations.vod_license_note)}</p></div>`;
    return;
  }
  state.vodItems.forEach(item => {
    const btn = document.createElement("button");
    btn.className = "vod-card";
    const pct = item.duration_seconds ? Math.min(100, Math.round((item.progress_seconds / item.duration_seconds) * 100)) : 0;
    const poster = item.poster_url ? `<img src="${escapeHtml(item.poster_url)}" alt="" referrerpolicy="no-referrer">` : (item.type === "movie" ? "▶" : "S");
    btn.innerHTML = `<div class="vod-poster">${poster}</div><div class="vod-card-copy"><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml([item.year,item.genre].filter(Boolean).join(" · "))}</small>${pct ? `<div class="vod-progress"><span style="width:${pct}%"></span></div>` : ""}</div>`;
    btn.addEventListener("click", () => openVodDetail(item.id));
    grid.appendChild(btn);
  });
}

async function openVodDetail(id) {
  const params = new URLSearchParams({lang: state.language || "en", device_uid: state.deviceUid || ""});
  const item = await fetchJson(`/api/v1/vod/titles/${id}?${params}`);
  state.vodSelected = item;
  showScreen("vod-detail-screen");
  document.getElementById("vod-detail-type").textContent = item.type === "movie" ? state.translations.movies_title : state.translations.series_title;
  document.getElementById("vod-detail-title").textContent = item.title;
  document.getElementById("vod-detail-meta").textContent = [item.year,item.genre,item.age_rating].filter(Boolean).join(" · ");
  document.getElementById("vod-detail-description").textContent = item.description || "";
  const poster = document.getElementById("vod-detail-poster");
  poster.innerHTML = item.poster_url ? `<img src="${escapeHtml(item.poster_url)}" alt="">` : (item.type === "movie" ? "▶" : "S");
  const actions = document.getElementById("vod-detail-actions");
  const seasons = document.getElementById("vod-seasons");
  actions.innerHTML = ""; seasons.innerHTML = "";
  if (item.type === "movie" && item.asset) {
    const btn=document.createElement("button"); btn.className="vod-play-button"; btn.textContent=item.asset.progress_seconds>0?state.translations.resume:state.translations.play; btn.addEventListener("click",()=>playVodAsset(item.asset,item.title)); actions.appendChild(btn);
  }
  if (item.type === "series") {
    (item.seasons||[]).forEach(season => {
      const box=document.createElement("div"); box.className="vod-season"; box.innerHTML=`<h3>${escapeHtml(state.translations.season)} ${season.season_number}${season.title?` · ${escapeHtml(season.title)}`:""}</h3>`;
      const list=document.createElement("div"); list.className="episode-list";
      season.episodes.forEach(ep => { const btn=document.createElement("button"); btn.className="episode-card"; const resume=ep.asset?.progress_seconds>0?state.translations.resume:""; btn.innerHTML=`<span><strong>${escapeHtml(state.translations.episode)} ${ep.episode_number} · ${escapeHtml(ep.title)}</strong><small>${escapeHtml(ep.description||"")}</small></span><span>${escapeHtml(resume||"▶")}</span>`; btn.addEventListener("click",()=>playVodAsset(ep.asset,`${item.title} · ${state.translations.episode} ${ep.episode_number}`)); list.appendChild(btn); });
      box.appendChild(list); seasons.appendChild(box);
    });
  }
}

function stopVodProgress() {
  if (state.vodProgressTimer) { clearInterval(state.vodProgressTimer); state.vodProgressTimer=null; }
}

async function sendVodProgress() {
  const video=document.getElementById("vod-video");
  if (!state.vodCurrentAssetId || !state.deviceUid || !Number.isFinite(video.currentTime)) return;
  try { await fetchJson("/api/v1/vod/progress",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({device_uid:state.deviceUid,asset_id:state.vodCurrentAssetId,position_seconds:video.currentTime||0,duration_seconds:Number.isFinite(video.duration)?video.duration:0})}); } catch(e) { console.warn("VOD progress",e); }
}

async function playVodAsset(asset, title) {
  if (!asset) return;
  stopVodProgress();
  if (state.vodHls) { try { state.vodHls.destroy(); } catch (_) {} state.vodHls = null; }
  state.vodCurrentAssetId = asset.id;
  showScreen("vod-player-screen");
  document.getElementById("vod-player-title").textContent = title;

  const video = document.getElementById("vod-video");
  const err = document.getElementById("vod-player-error");
  err.classList.add("hidden");
  video.pause();
  video.removeAttribute("src");
  video.load();

  let started = false;
  let fallbackAttempted = false;

  const resumeAndPlay = () => {
    const resumeAt = Number(asset.progress_seconds || 0);
    if (resumeAt > 5 && Number.isFinite(video.duration) && resumeAt < video.duration - 30) {
      try { video.currentTime = resumeAt; } catch (_) {}
    }
    video.play().catch(() => {});
  };

  const startPlayback = () => {
    if (started) return;
    started = true;
    err.classList.add("hidden");
    if (video.readyState >= 1) resumeAndPlay();
    else video.addEventListener("loadedmetadata", resumeAndPlay, {once:true});
  };

  const finalFail = (error) => {
    console.error("VOD playback failed", error || "");
    err.textContent = state.translations.vod_error || state.translations.channel_error;
    err.classList.remove("hidden");
  };

  const attachHls = async (streamUrl) => {
    video.onerror = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    if (state.vodHls) { try { state.vodHls.destroy(); } catch (_) {} state.vodHls = null; }

    if (window.Hls && Hls.isSupported()) {
      state.vodHls = new Hls({
        enableWorker: true,
        lowLatencyMode: false,
        backBufferLength: 90,
        manifestLoadingTimeOut: 45000,
        levelLoadingTimeOut: 45000,
        fragLoadingTimeOut: 45000,
      });
      state.vodHls.attachMedia(video);
      state.vodHls.on(Hls.Events.MEDIA_ATTACHED, () => state.vodHls?.loadSource(streamUrl));
      state.vodHls.on(Hls.Events.MANIFEST_PARSED, startPlayback);
      state.vodHls.on(Hls.Events.ERROR, (_event, data) => {
        if (data.fatal) finalFail(data);
      });
      return;
    }

    if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = streamUrl;
      video.load();
      video.addEventListener("canplay", startPlayback, {once:true});
      video.onerror = finalFail;
      return;
    }

    finalFail("HLS is not supported by this browser");
  };

  const forceFallback = async (reason) => {
    if (fallbackAttempted) {
      finalFail(reason);
      return;
    }
    fallbackAttempted = true;
    console.warn("Direct VOD playback failed; requesting server HLS fallback", reason || "");
    try {
      const fallback = await fetchJson(`/api/v1/vod/assets/${asset.id}/playback?force_transcode=true`);
      if (fallback.engine !== "hls") throw new Error("Server did not return HLS fallback");
      await attachHls(fallback.stream_url);
    } catch (error) {
      finalFail(error);
    }
  };

  try {
    const info = await fetchJson(`/api/v1/vod/assets/${asset.id}/playback`);
    if (info.engine === "hls") {
      fallbackAttempted = true;
      await attachHls(info.stream_url);
    } else {
      video.src = info.stream_url;
      video.load();
      video.addEventListener("canplay", startPlayback, {once:true});
      video.onerror = () => forceFallback(video.error || "direct-media-error");

      // A few malformed/oddly served MP4s never fire a useful error but
      // remain stalled at HAVE_NOTHING. Turn that into a controlled fallback.
      setTimeout(() => {
        if (!started && !fallbackAttempted && video.readyState === 0) {
          forceFallback("direct-playback-timeout");
        }
      }, 8000);
    }
  } catch (error) {
    await forceFallback(error);
  }

  state.vodProgressTimer = setInterval(sendVodProgress, 10000);
}


function updateCategoryArrows() {
  const strip = document.getElementById("category-strip");
  const prev = document.getElementById("category-prev");
  const next = document.getElementById("category-next");
  if (!strip || !prev || !next) return;

  const max = Math.max(0, strip.scrollWidth - strip.clientWidth);
  prev.disabled = strip.scrollLeft <= 3;
  next.disabled = strip.scrollLeft >= max - 3;
}

function scrollCategories(direction) {
  const strip = document.getElementById("category-strip");
  if (!strip) return;
  const amount = Math.max(240, Math.floor(strip.clientWidth * 0.72));
  strip.scrollBy({left: direction * amount, behavior: "smooth"});
  setTimeout(updateCategoryArrows, 260);
}

document.getElementById("category-prev").addEventListener("click", () => scrollCategories(-1));
document.getElementById("category-next").addEventListener("click", () => scrollCategories(1));
document.getElementById("category-strip").addEventListener("scroll", updateCategoryArrows, {passive:true});
window.addEventListener("resize", updateCategoryArrows);


let searchTimer = null;
document.getElementById("channel-search").addEventListener("input", event => {
  clearTimeout(searchTimer);
  state.channelQuery = event.target.value.trim();
  state.channelRequest?.abort();
  searchTimer = setTimeout(() => loadChannels({reset:true}), 250);
});

document.getElementById("load-more-channels").addEventListener("click", () => loadChannels({reset:false}));
document.getElementById("live-back").addEventListener("click", closeLiveTv);

document.getElementById("tv-theater-toggle")?.addEventListener("click", () => {
  if (theaterOpen()) leaveTheater();
  else {
    showGuestHistory("theater");
    setTheater(true);
  }
});
document.getElementById("tv-player-back")?.addEventListener("click", () => {
  if (theaterOpen()) leaveTheater();
  else focusChannelList();
});
document.getElementById("change-language").addEventListener("click", openLanguagePicker);
document.getElementById("tv-category-toggle").addEventListener("click", openCategoryPicker);
document.getElementById("tv-category-close").addEventListener("click", closeCategoryPicker);

document.getElementById("vod-back").addEventListener("click", () => renderHome());
document.getElementById("vod-detail-back").addEventListener("click", () => openVod(state.vodMode));
document.getElementById("vod-player-back").addEventListener("click", async () => {
  await sendVodProgress();
  stopVodProgress();
  state.vodCurrentAssetId = null;
  if (state.vodHls) { try { state.vodHls.destroy(); } catch (_) {} state.vodHls = null; }
  const video = document.getElementById("vod-video");
  video.pause();
  video.removeAttribute("src");
  video.load();
  if (state.vodSelected) await openVodDetail(state.vodSelected.id);
  else await openVod(state.vodMode);
});
document.getElementById("vod-video").addEventListener("pause", sendVodProgress);
document.getElementById("vod-video").addEventListener("ended", sendVodProgress);

document.querySelectorAll(".tile").forEach(tile => {
  tile.addEventListener("click", async () => {
    if (tile.id === "settings-tile") {
      openLanguagePicker();
      return;
    }
    const route = tile.dataset.route;
    if (route === "live") { await openLiveTv(); return; }
    if (route === "movies") { await openVod("movie"); return; }
    if (route === "series") { await openVod("series"); return; }
    showToast(state.translations?.coming_soon || "Coming soon");
  });
});

const playerActions = "#tv-theater-toggle, #tv-player-back, [data-tv-player]";
const focusTargets = "button, a[href], input";

function directionalTarget(current, candidates, key) {
  if (!candidates.includes(current)) return candidates[0];
  const origin = current.getBoundingClientRect();
  const horizontal = key === "ArrowLeft" || key === "ArrowRight";
  const positive = key === "ArrowRight" || key === "ArrowDown";
  let best;
  let bestScore = Infinity;
  for (const candidate of candidates) {
    if (candidate === current) continue;
    const rect = candidate.getBoundingClientRect();
    const x = rect.left + rect.width / 2 - origin.left - origin.width / 2;
    const y = rect.top + rect.height / 2 - origin.top - origin.height / 2;
    const distance = (horizontal ? x : y) * (positive ? 1 : -1);
    if (distance <= 2) continue;
    const cross = Math.abs(horizontal ? y : x);
    const score = distance + cross * 3;
    if (score < bestScore) {
      best = candidate;
      bestScore = score;
    }
  }
  return best;
}

function navigateLive(current, key) {
  const categories = focusable(".category-button");
  const cards = focusable(".channel-card");
  const actions = focusable(playerActions);
  if (theaterOpen()) return directionalTarget(current, actions, key);

  const search = document.getElementById("channel-search");
  const back = document.getElementById("live-back");
  const categoryToggle = document.getElementById("tv-category-toggle");
  const more = focusable("#load-more-channels")[0];
  const channel = preferredChannel();
  const catalogDirection = document.documentElement.dir === "rtl" ? "ArrowRight" : "ArrowLeft";
  const playerDirection = catalogDirection === "ArrowRight" ? "ArrowLeft" : "ArrowRight";

  if (current === categoryToggle) {
    if (key === "ArrowUp") return back;
    if (key === "ArrowDown") return activeCategory() || search;
    if (key === playerDirection) return actions[0];
    return;
  }
  if (categories.includes(current)) {
    if (key === "ArrowUp") return categoryToggle;
    if (key === "ArrowDown") return search;
    return directionalTarget(current, categories, key) || (key === playerDirection ? actions[0] : null);
  }
  if (current === search) {
    if (key === "ArrowUp") return activeCategory() || back;
    if (key === "ArrowDown") return firstChannel() || more || actions[0];
    return;
  }
  if (cards.includes(current)) {
    const index = cards.indexOf(current);
    if (key === "ArrowUp") return cards[index - 1] || search;
    if (key === "ArrowDown") return cards[index + 1] || more;
    if (key === playerDirection) return actions[0];
    if (key === catalogDirection) return activeCategory();
    return;
  }
  if (current === more) {
    if (key === "ArrowUp") return cards[cards.length - 1] || search;
    if (key === playerDirection) return actions[0];
    return;
  }
  if (actions.includes(current)) {
    return directionalTarget(current, actions, key) || (key === catalogDirection ? channel || search : null);
  }
  if (current === back) return key === playerDirection ? actions[0] || categoryToggle : categoryToggle;
  return activeCategory() || channel || search;
}

function handleTvBack(screen, target) {
  if (screen === "live-screen") {
    if (categoryPickerOpen()) closeCategoryPicker();
    else if (theaterOpen()) leaveTheater();
    else if (target?.id === "channel-search") focusTv(activeCategory() || document.getElementById("live-back"));
    else if (target?.matches?.(playerActions)) focusChannelList();
    else closeLiveTv();
    return true;
  }
  if (screen === "language-screen" && state.translations) {
    if (isGuestHistory("language")) history.back();
    else { showScreen("home-screen"); focusTv(document.getElementById("change-language")); }
  } else if (screen === "vod-screen") renderHome();
  else if (screen === "vod-detail-screen") openVod(state.vodMode);
  else if (screen === "vod-player-screen") document.getElementById("vod-player-back").click();
  else return false;
  return true;
}

document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
  const screen = currentScreen();
  const current = document.activeElement;
  const legacyKeys = {13: "Enter", 23: "DpadCenter", 461: "BrowserBack", 10009: "BrowserBack"};
  const key = !event.key || event.key === "Unidentified" ? legacyKeys[event.keyCode] : event.key;
  const editing = current?.matches?.("input, textarea, [contenteditable=true]");

  if (["Escape", "BrowserBack", "GoBack", "Back"].includes(key) || (key === "Backspace" && !editing)) {
    if (event.repeat) { event.preventDefault(); return; }
    if (handleTvBack(screen, current)) event.preventDefault();
    return;
  }
  if (["Enter", "Accept", "Select", "DpadCenter"].includes(key) && current?.matches?.("button, a[href]")) {
    event.preventDefault();
    if (!event.repeat && !current.disabled) current.click();
    return;
  }
  if (screen === "live-screen" && categoryPickerOpen()) {
    const controls = focusable("button", document.getElementById("tv-category-picker"));
    if (key === "Tab") {
      event.preventDefault();
      const direction = event.shiftKey ? -1 : 1;
      focusTv(controls[(controls.indexOf(current) + direction + controls.length) % controls.length]);
    } else if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(key)) {
      event.preventDefault();
      focusTv(directionalTarget(current, controls, key));
    }
    return;
  }
  if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(key)) return;
  if (editing && (screen !== "live-screen" || key === "ArrowLeft" || key === "ArrowRight")) return;
  const section = document.getElementById(screen);
  if (!section) return;
  const next = screen === "live-screen"
    ? navigateLive(current, key)
    : directionalTarget(current, focusable(focusTargets, section), key);
  if (!editing || next) event.preventDefault();
  if (focusTv(next) && next.classList.contains("category-button")) requestAnimationFrame(updateCategoryArrows);
});

window.addEventListener("popstate", () => {
  const screen = currentScreen();
  if (screen === "live-screen") {
    if (isGuestHistory("categories")) setCategoryPicker(true);
    else if (isGuestHistory("theater")) setTheater(true);
    else if (isGuestHistory("live")) {
      if (categoryPickerOpen()) setCategoryPicker(false);
      else setTheater(false);
    } else finishLiveTv();
  } else if (screen === "language-screen" && state.translations && !isGuestHistory("language")) {
    showScreen("home-screen");
    focusTv(document.getElementById("change-language"));
  } else if (screen === "home-screen") {
    if (isGuestHistory("live")) openLiveTv();
  }
});

(async () => {
  showGuestHistory("home", true);
  await loadLanguages();
  if (state.language) {
    await registerDevice();
    await renderHome();
  } else {
    focusTv(focusable(".language-button")[0]);
  }
})();
