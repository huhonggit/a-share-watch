package com.asharewatch.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.Locale;
import java.util.Set;
import java.util.function.Consumer;

/** Plays alert speech on the main thread after the Android engine is ready. */
final class AlertSpeech {
    private static final String TAG = "AlertSpeech";
    private static final String CHINESE_VOICE = "请在系统文字转语音设置中安装中文语音。";
    private final Context context;
    private final Consumer<String> onFailure;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ArrayDeque<String> pending = new ArrayDeque<>();
    private TextToSpeech engine;
    private boolean ready;
    private int generation;
    private long nextId;

    AlertSpeech(Context context, Consumer<String> onFailure) {
        this.context = context.getApplicationContext();
        this.onFailure = onFailure;
    }

    void speak(JSONArray alerts) {
        JSONObject first = alerts.optJSONObject(0);
        if (first == null) return;
        String phrase = WatchService.alertTitle(first).replace(" · ", "，");
        if (alerts.length() > 1) phrase += "，另有" + (alerts.length() - 1) + "条信号";
        pending.addLast(phrase);
        if (ready) {
            playPending();
        } else if (engine == null) {
            int attempt = ++generation;
            // Android can call OnInit before the constructor returns on failure.
            engine = new TextToSpeech(context, status -> handler.post(() -> initialized(attempt, status)));
        }
    }

    private void initialized(int attempt, int status) {
        if (attempt != generation) return;
        if (status != TextToSpeech.SUCCESS) {
            fail("无法启动语音播报，请检查系统文字转语音引擎。");
            return;
        }
        if (engine.setLanguage(Locale.SIMPLIFIED_CHINESE) < TextToSpeech.LANG_AVAILABLE
                && engine.setLanguage(Locale.CHINESE) < TextToSpeech.LANG_AVAILABLE) {
            fail(CHINESE_VOICE);
            return;
        }
        preferInstalledChineseVoice();
        engine.setAudioAttributes(new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build());
        engine.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String id) {}
            @Override public void onDone(String id) {}
            @Override public void onError(String id) { onError(id, TextToSpeech.ERROR); }
            @Override public void onError(String id, int errorCode) {
                handler.post(() -> {
                    if (attempt != generation) return;
                    Log.w(TAG, "Speech engine error: " + errorCode);
                    fail(errorCode == TextToSpeech.ERROR_NOT_INSTALLED_YET ? CHINESE_VOICE
                            : "语音播报失败，请检查系统文字转语音设置。");
                });
            }
        });
        ready = true;
        playPending();
    }

    private void preferInstalledChineseVoice() {
        Voice current = engine.getVoice();
        if (current != null && isInstalledLocalVoice(current)) return;
        Set<Voice> voices = engine.getVoices();
        if (voices == null) return;
        for (Voice voice : voices) {
            Locale locale = voice.getLocale();
            if (locale.getLanguage().equals("zh")
                    && (locale.getCountry().isEmpty() || locale.getCountry().equals("CN"))
                    && isInstalledLocalVoice(voice)
                    && engine.setVoice(voice) == TextToSpeech.SUCCESS) return;
        }
    }

    private static boolean isInstalledLocalVoice(Voice voice) {
        Set<String> features = voice.getFeatures();
        return !voice.isNetworkConnectionRequired()
                && (features == null || !features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED));
    }

    private void playPending() {
        while (!pending.isEmpty()) {
            String phrase = pending.removeFirst();
            if (engine.speak(phrase, TextToSpeech.QUEUE_ADD, null, "signal-" + ++nextId) != TextToSpeech.SUCCESS) {
                fail("语音播报失败，请检查系统文字转语音设置。");
                return;
            }
        }
    }

    private void fail(String message) {
        close();
        Log.w(TAG, message);
        onFailure.accept(message);
    }

    void close() {
        generation++;
        pending.clear();
        ready = false;
        if (engine != null) {
            engine.stop();
            engine.shutdown();
            engine = null;
        }
    }
}
