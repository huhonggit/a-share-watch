package com.asharewatch.mobile;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.IBinder;
import android.speech.tts.TextToSpeech;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.Locale;

public final class WatchService extends Service implements WatchModel.Observer {
    private static final String MONITOR = "monitor", ALERT_SOUND = "signals", ALERT_SILENT = "signals_silent";
    private static final String STOP = "stop_watch";
    private WatchModel model;
    private TextToSpeech speech;
    private boolean speechReady;

    @Override public void onCreate() {
        super.onCreate();
        model = WatchModel.get(this);
        model.observers.add(this);
        channels(this);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        PendingIntent stop = PendingIntent.getService(this, 1,
                new Intent(this, WatchService.class).setAction(STOP), PendingIntent.FLAG_IMMUTABLE);
        startForeground(1, new Notification.Builder(this, MONITOR)
                .setContentTitle("A 股盯盘正在运行").setContentText("点此返回应用")
                .setSmallIcon(android.R.drawable.ic_menu_view).setOngoing(true)
                .setContentIntent(open(this)).addAction(new Notification.Action.Builder(null, "停止", stop).build())
                .build());
        model.start();
        return START_NOT_STICKY;
    }

    private static void channels(Context context) {
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(MONITOR, "盯盘状态", NotificationManager.IMPORTANCE_LOW));
        manager.createNotificationChannel(new NotificationChannel(ALERT_SOUND, "股票信号", NotificationManager.IMPORTANCE_HIGH));
        NotificationChannel silent = new NotificationChannel(ALERT_SILENT, "股票信号（静音）", NotificationManager.IMPORTANCE_HIGH);
        silent.setSound(null, null);
        manager.createNotificationChannel(silent);
    }

    private static PendingIntent open(Context context) {
        return PendingIntent.getActivity(context, 0,
                new Intent(context, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE);
    }

    static String alertTitle(JSONObject alert) {
        String name = alert.optString("name");
        if (name.isEmpty()) name = alert.optString("code").toUpperCase(Locale.ROOT);
        return name + " · " + alert.optString("label");
    }

    static String alertChange(JSONObject alert) {
        double change = alert.optDouble("change_percent");
        if (!Double.isFinite(change)) return "当前涨幅 —";
        return "当前涨幅 " + (Math.abs(change) < 0.005 ? "0.00%" : String.format(Locale.US, "%+.2f%%", change));
    }

    static void send(Context context, JSONObject config, JSONArray alerts) {
        if (!config.optBoolean("notifications") || alerts.length() == 0 ||
                (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED)) return;
        channels(context);
        JSONObject first = alerts.optJSONObject(0);
        if (first == null) return;
        String title = alertTitle(first);
        if (alerts.length() > 1) title += " 等 " + alerts.length() + " 条";
        String change = alertChange(first);
        StringBuilder details = new StringBuilder(change);
        for (int i = 1; i < Math.min(5, alerts.length()); i++) {
            JSONObject alert = alerts.optJSONObject(i);
            details.append('\n').append(alertTitle(alert)).append(" · ").append(alertChange(alert));
        }
        String firstDetail = first.optString("detail");
        if (!firstDetail.isEmpty()) details.append('\n').append(firstDetail);
        String channel = config.optBoolean("sound") ? ALERT_SOUND : ALERT_SILENT;
        context.getSystemService(NotificationManager.class).notify(2, new Notification.Builder(context, channel)
                .setSmallIcon(android.R.drawable.ic_popup_reminder).setContentTitle(title)
                .setContentText(change).setStyle(new Notification.BigTextStyle().bigText(details.toString()))
                .setAutoCancel(true).setContentIntent(open(context)).build());
    }

    @Override public void changed(JSONArray alerts) {
        if (alerts.length() == 0) return;
        send(this, model.config, alerts);
        if (model.config.optBoolean("speech")) {
            JSONObject first = alerts.optJSONObject(0);
            String phrase = first.optString("name") + "，" + first.optString("label");
            if (speechReady) speak(phrase);
            else if (speech == null) speech = new TextToSpeech(this, status -> {
                if (status == TextToSpeech.SUCCESS && speech != null) {
                    speechReady = speech.setLanguage(Locale.SIMPLIFIED_CHINESE) >= TextToSpeech.LANG_AVAILABLE;
                    if (speechReady && model.running) speak(phrase);
                }
            });
        }
    }

    private void speak(String phrase) {
        speech.speak(phrase, TextToSpeech.QUEUE_FLUSH, null, "stock-alert");
    }

    @Override public void onDestroy() {
        model.observers.remove(this);
        model.stop();
        if (speech != null) speech.shutdown();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
