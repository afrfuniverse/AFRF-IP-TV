package com.oztemur.crowtowertv;

import android.content.Context;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.KeyEvent;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.annotation.OptIn;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.ResolvingDataSource;
import androidx.media3.datasource.okhttp.OkHttpDataSource;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.ui.PlayerView;

import org.json.JSONObject;

import java.io.IOException;
import java.util.Locale;
import java.util.concurrent.TimeUnit;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.HttpUrl;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

@OptIn(markerClass = UnstableApi.class)
final class NativeLive extends FrameLayout {
    interface PortalActions {
        void handle(String action);
    }

    private static final long PICTURE_TIMEOUT = 28_000;
    private static final int CREAM = Color.rgb(255, 246, 223);
    private final HttpUrl origin;
    private final PortalActions portal;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final OkHttpClient client = new OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(12, TimeUnit.SECONDS)
        .build();
    private final PlayerView video;
    private final LinearLayout controls;
    private final TextView title;
    private final TextView status;
    private final TextView programmes;
    private final Button retry;
    private final Button browser;
    private final Button back;
    private long channel;
    private long requestNumber;
    private Call metadata;
    private ExoPlayer player;
    private Context language;
    private Runnable timeout;
    private Runnable hideHud;
    private boolean allowTranscode;
    private boolean transcoding;
    private boolean firstPicture;
    private boolean liveWindowRecovered;
    private boolean suspended;

    NativeLive(Context context, String hotel, PortalActions portal) {
        super(context);
        origin = HttpUrl.get(hotel);
        this.portal = portal;
        setBackgroundColor(Color.BLACK);
        video = new PlayerView(context);
        video.setUseController(false);
        video.setFocusable(false);
        addView(video, new LayoutParams(-1, -1));

        controls = new LinearLayout(context);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.setGravity(Gravity.CENTER_HORIZONTAL);
        controls.setPadding(dp(18), dp(10), dp(18), dp(12));
        controls.setBackgroundColor(0xe5101914);
        LayoutParams position = new LayoutParams(-1, -2, Gravity.BOTTOM);
        addView(controls, position);
        title = text(25);
        status = text(17);
        controls.addView(title);
        controls.addView(status);
        programmes = text(16);
        programmes.setVisibility(GONE);
        controls.addView(programmes);
        LinearLayout buttons = new LinearLayout(context);
        buttons.setGravity(Gravity.CENTER_HORIZONTAL);
        retry = new Button(context);
        retry.setOnClickListener(v -> start(false));
        buttons.addView(retry);
        browser = new Button(context);
        browser.setOnClickListener(v -> portal.handle("browser"));
        buttons.addView(browser);
        back = new Button(context);
        back.setOnClickListener(v -> portal.handle("focus"));
        buttons.addView(back);
        controls.addView(buttons);
        setFocusable(true);
        setFocusableInTouchMode(true);
    }

    void select(long id, String name, String locale) {
        channel = id;
        programmes.setVisibility(GONE);
        Configuration config = new Configuration(getResources().getConfiguration());
        config.setLocale(Locale.forLanguageTag(locale.substring(0, Math.min(20, locale.length()))));
        language = getContext().createConfigurationContext(config);
        title.setText(name.substring(0, Math.min(160, name.length())));
        retry.setText(language.getString(R.string.live_retry));
        browser.setText(language.getString(R.string.live_web_player));
        back.setText(language.getString(R.string.live_back));
        start(false);
    }

    private void start(boolean fallback) {
        halt();
        allowTranscode = false;
        transcoding = fallback;
        firstPicture = false;
        liveWindowRecovered = false;
        long request = ++requestNumber;
        long selected = channel;
        show(fallback ? "compatibility" : "loading");
        HttpUrl url = origin.newBuilder().addPathSegments("api/v1/tv/channels")
            .addPathSegment(Long.toString(selected)).addPathSegment(fallback ? "transcode" : "playback").build();
        metadata = client.newCall(new Request.Builder().url(url).build());
        metadata.enqueue(new Callback() {
            @Override
            public void onFailure(Call call, IOException exception) {
                main.post(() -> fail(request));
            }

            @Override
            public void onResponse(Call call, Response response) {
                try (Response received = response) {
                    if (!received.isSuccessful()) {
                        main.post(() -> fail(request));
                        return;
                    }
                    JSONObject info = new JSONObject(received.peekBody(128 * 1024).string());
                    HttpUrl stream = origin.resolve(info.getString("stream_url"));
                    if (!isMediaUrl(stream, selected)) throw new IOException("Unexpected stream path");
                    boolean converted = fallback || info.optBoolean("transcoded");
                    boolean canConvert = info.optBoolean("can_transcode") && !"direct".equals(info.optString("mode"));
                    boolean hls = "hls".equals(info.optString("engine"));
                    main.post(() -> {
                        if (request != requestNumber) return;
                        transcoding = converted;
                        allowTranscode = canConvert;
                        if (!fallback) updateGuide(info);
                        prepare(stream, hls, request, selected);
                    });
                } catch (Exception exception) {
                    main.post(() -> fail(request));
                }
            }
        });
        timeout = () -> fail(request);
        main.postDelayed(timeout, PICTURE_TIMEOUT);
    }

    private boolean isMediaUrl(HttpUrl stream, long selected) {
        if (stream == null || !origin.scheme().equals(stream.scheme())
                || !origin.host().equals(stream.host()) || origin.port() != stream.port()
                || !stream.username().isEmpty() || !stream.password().isEmpty()) return false;
        String path = stream.encodedPath();
        return path.equals("/stream/" + selected) || path.equals("/hls/" + selected)
            || path.matches("/transcode/" + selected + "/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*");
    }

    private void prepare(HttpUrl stream, boolean hls, long request, long selected) {
        OkHttpDataSource.Factory http = new OkHttpDataSource.Factory(client).setUserAgent("AFRF-IP-TV");
        ResolvingDataSource.Factory media = new ResolvingDataSource.Factory(http, spec -> {
            if (!isMediaUrl(HttpUrl.parse(spec.uri.toString()), selected)) {
                throw new IOException("Unexpected media location");
            }
            return spec;
        });
        try {
            player = new ExoPlayer.Builder(getContext())
                .setMediaSourceFactory(new DefaultMediaSourceFactory(media))
                .build();
            video.setPlayer(player);
            player.addListener(new Player.Listener() {
                @Override
                public void onRenderedFirstFrame() {
                    if (request != requestNumber || firstPicture) return;
                    firstPicture = true;
                    portal.handle("played");
                    cancelTimeout();
                    show("playing");
                }

                @Override
                public void onPlaybackStateChanged(int playbackState) {
                    if (request != requestNumber) return;
                    if (playbackState == Player.STATE_ENDED) {
                        main.post(() -> fail(request));
                    } else if (firstPicture && playbackState == Player.STATE_BUFFERING) {
                        cancelTimeout();
                        timeout = () -> fail(request);
                        main.postDelayed(timeout, PICTURE_TIMEOUT);
                        show("loading");
                    } else if (firstPicture && playbackState == Player.STATE_READY) {
                        cancelTimeout();
                        show("playing");
                    }
                }

                @Override
                public void onPlayerError(PlaybackException error) {
                    main.post(() -> {
                        if (request != requestNumber) return;
                        if (error.errorCode == PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW
                                && !liveWindowRecovered && player != null) {
                            liveWindowRecovered = true;
                            cancelTimeout();
                            timeout = () -> fail(request);
                            main.postDelayed(timeout, PICTURE_TIMEOUT);
                            player.seekToDefaultPosition();
                            player.prepare();
                            show("loading");
                        } else {
                            fail(request);
                        }
                    });
                }
            });
            MediaItem.Builder item = new MediaItem.Builder().setUri(Uri.parse(stream.toString()));
            if (hls) item.setMimeType(MimeTypes.APPLICATION_M3U8);
            player.setMediaItem(item.build());
            player.prepare();
            player.setPlayWhenReady(!suspended);
        } catch (RuntimeException exception) {
            fail(request);
        }
    }

    private void updateGuide(JSONObject info) {
        String now = guideTitle(info, "now_playing", R.string.live_now);
        String next = guideTitle(info, "next_program", R.string.live_next);
        String guide = now.isEmpty() || next.isEmpty() ? now + next : now + "\n" + next;
        programmes.setText(guide);
        programmes.setVisibility(guide.isEmpty() ? GONE : VISIBLE);
    }

    private String guideTitle(JSONObject info, String key, int label) {
        Object value = info.opt(key);
        if (!(value instanceof String)) return "";
        String title = ((String) value).trim();
        if (title.isEmpty()) return "";
        return language.getString(label, title.substring(0, Math.min(120, title.length())));
    }

    private void fail(long request) {
        if (request != requestNumber) return;
        if (allowTranscode && !transcoding) {
            start(true);
        } else {
            halt();
            show("error");
        }
    }

    private void show(String mode) {
        cancelHud();
        controls.setVisibility(VISIBLE);
        retry.setVisibility("error".equals(mode) ? VISIBLE : GONE);
        int message;
        switch (mode) {
            case "error": message = R.string.live_failed; break;
            case "compatibility": message = R.string.live_compatibility; break;
            case "playing": message = R.string.live_switch; break;
            default: message = R.string.live_loading; break;
        }
        status.setText(language.getString(message));
        if ("error".equals(mode)) retry.requestFocus();
        else back.requestFocus();
        if ("playing".equals(mode)) {
            hideHud = () -> {
                controls.setVisibility(GONE);
                requestFocus();
            };
            main.postDelayed(hideHud, 4000);
        }
    }

    boolean handleKey(KeyEvent event) {
        String action;
        switch (event.getKeyCode()) {
            case KeyEvent.KEYCODE_LAST_CHANNEL: action = "last"; break;
            case KeyEvent.KEYCODE_CHANNEL_UP:
            case KeyEvent.KEYCODE_DPAD_UP: action = "previous"; break;
            case KeyEvent.KEYCODE_CHANNEL_DOWN:
            case KeyEvent.KEYCODE_DPAD_DOWN: action = "next"; break;
            case KeyEvent.KEYCODE_DPAD_CENTER:
            case KeyEvent.KEYCODE_ENTER:
                if (controls.getVisibility() == VISIBLE) return false;
                if (event.getAction() == KeyEvent.ACTION_DOWN) show("playing");
                return true;
            default: return false;
        }
        if (event.getAction() == KeyEvent.ACTION_DOWN && event.getRepeatCount() == 0) portal.handle(action);
        return true;
    }

    void suspend(boolean paused) {
        suspended = paused;
        if (player != null) player.setPlayWhenReady(!paused);
        if (paused) cancelTimeout();
        else if (player != null && (!firstPicture || player.getPlaybackState() == Player.STATE_BUFFERING)) {
            long request = requestNumber;
            timeout = () -> fail(request);
            main.postDelayed(timeout, PICTURE_TIMEOUT);
        }
    }

    void release() {
        halt();
        cancelHud();
    }

    private void halt() {
        ++requestNumber;
        if (metadata != null) metadata.cancel();
        metadata = null;
        cancelTimeout();
        video.setPlayer(null);
        if (player != null) player.release();
        player = null;
    }

    private void cancelHud() {
        if (hideHud != null) main.removeCallbacks(hideHud);
        hideHud = null;
    }

    private void cancelTimeout() {
        if (timeout != null) main.removeCallbacks(timeout);
        timeout = null;
    }

    private TextView text(float size) {
        TextView text = new TextView(getContext());
        text.setTextColor(CREAM);
        text.setTextSize(size);
        text.setGravity(Gravity.CENTER);
        return text;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
