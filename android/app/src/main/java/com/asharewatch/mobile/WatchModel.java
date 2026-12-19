package com.asharewatch.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.AssetManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;

final class WatchModel {
    static final String NORMAL = "普通", BOARD = "抓板";
    private static WatchModel instance;
    private static final long HISTORY_AGE = 72L * 60 * 60 * 1000;

    interface Callback {
        void done(JSONObject result, String error);
    }

    interface Observer {
        void changed(JSONArray alerts);
    }

    static synchronized WatchModel get(Context context) {
        if (instance == null) instance = new WatchModel(context.getApplicationContext());
        return instance;
    }

    final Context app;
    final Handler handler = new Handler(Looper.getMainLooper());
    final SharedPreferences prefs;
    final Executor marketThread = Executors.newSingleThreadExecutor();
    final Executor catalogThread = Executors.newSingleThreadExecutor();
    final Executor radarThread = Executors.newSingleThreadExecutor();
    final Executor commands = Executors.newSingleThreadExecutor();
    final List<Observer> observers = new ArrayList<>();
    final JSONObject config;
    final JSONObject quotes = new JSONObject();
    JSONArray signalRows = new JSONArray();
    JSONArray boardKeys = new JSONArray();
    JSONArray history;
    JSONObject state;
    JSONArray baselines = new JSONArray();
    boolean ready, running, busy;
    String status = "正在载入行情引擎";
    long quoteRevision;
    private PyObject engine;
    private long revision;

    WatchModel(Context app) {
        this.app = app;
        prefs = app.getSharedPreferences("watch", Context.MODE_PRIVATE);
        config = parse(prefs.getString("settings", "{}"));
        putDefault("stocks", new JSONArray());
        putDefault("tags", array(NORMAL, BOARD));
        putDefault("imports", new JSONArray());
        putDefault("signal_tags", new JSONObject());
        putDefault("aliases", new JSONObject());
        putDefault("interval", 3);
        putDefault("cooldown", 10);
        putDefault("tolerance", .3);
        putDefault("duration", 8);
        putDefault("notifications", true);
        putDefault("sound", true);
        putDefault("speech", false);
        state = parse(prefs.getString("state", "{}"));
        history = prune(parseArray(prefs.getString("history", "[]")));
        reloadSignals();
    }

    private void putDefault(String key, Object value) {
        if (!config.has(key)) set(config, key, value);
    }

    private synchronized PyObject engine() throws IOException {
        if (engine != null) return engine;
        File directory = new File(app.getFilesDir(), "market");
        copyAssets(app.getAssets(), "market", directory);
        if (!Python.isStarted()) Python.start(new AndroidPlatform(app));
        engine = Python.getInstance().getModule("mobile_market").get("Market")
                .call(app.getFilesDir().getAbsolutePath(), directory.getAbsolutePath());
        return engine;
    }

    private static void copyAssets(AssetManager assets, String path, File destination) throws IOException {
        String[] children = assets.list(path);
        if (children == null) throw new IOException("资源不存在 " + path);
        if (children.length > 0) {
            if (!destination.mkdirs() && !destination.isDirectory()) throw new IOException("无法创建资源目录");
            for (String name : children) copyAssets(assets, path + "/" + name, new File(destination, name));
        } else {
            try (InputStream stream = assets.open(path); FileOutputStream output = new FileOutputStream(destination)) {
                byte[] buffer = new byte[8192];
                for (int read; (read = stream.read(buffer)) != -1;) output.write(buffer, 0, read);
            }
        }
    }

    void query(String operation, JSONObject payload, Callback callback) {
        Executor executor = operation.equals("search") ? catalogThread : operation.equals("radar") ? radarThread : commands;
        invoke(executor, operation, payload, callback);
    }

    private void invoke(Executor executor, String operation, JSONObject payload, Callback callback) {
        String request = payload.toString();
        executor.execute(() -> {
            JSONObject result = null;
            String error = null;
            try {
                result = new JSONObject(engine().callAttr("request", operation, request).toString());
            } catch (Exception exception) {
                Log.w("AShareWatch", operation, exception);
                error = exception.getMessage();
                if (error == null || error.isEmpty()) error = "操作失败";
            }
            JSONObject response = result;
            String message = error;
            handler.post(() -> callback.done(response, message));
        });
    }

    void reloadSignals() {
        query("signals", object("imports", arr(config, "imports")), (result, error) -> {
            if (error != null) {
                status = "载入信号失败 · " + error;
            } else {
                signalRows = arr(result, "rows");
                boardKeys = arr(result, "board");
                putDefault("signals", arr(result, "default"));
                ready = true;
                if (!running && !busy) status = "已停止";
                save();
            }
            notifyObservers(new JSONArray());
        });
    }

    final Runnable tick = () -> poll(false);

    void start() {
        if (running) return;
        running = true;
        revision++;
        baselines = new JSONArray();
        status = "正在启动盯盘";
        record("运行", "已开始盯盘");
        poll(true);
    }

    void stop() {
        if (!running) return;
        running = false;
        revision++;
        handler.removeCallbacks(tick);
        status = "已停止";
        record("运行", "已停止盯盘");
        notifyObservers(new JSONArray());
    }

    void poll(boolean manual) {
        if (busy || (!running && !manual)) return;
        handler.removeCallbacks(tick);
        long started = SystemClock.elapsedRealtime();
        long requestRevision = revision;
        busy = true;
        status = "正在获取行情";
        notifyObservers(new JSONArray());
        JSONObject options = object("settings", config, "state", state, "baselines", baselines,
                "alerts", running, "manual", manual);
        invoke(marketThread, "poll", options, (response, error) -> {
            busy = false;
            int delay = config.optInt("interval", 3);
            JSONArray alerts = new JSONArray();
            if (requestRevision != revision) {
                delay = 0;
            } else if (error != null) {
                status = "刷新失败 · " + error;
            } else {
                JSONArray updatedQuotes = arr(response, "quotes");
                if (updatedQuotes.length() > 0) quoteRevision++;
                for (JSONObject quote : rows(updatedQuotes)) set(quotes, quote.optString("code"), quote);
                JSONObject nextState = response.optJSONObject("state");
                if (nextState != null && running) {
                    baselines = arr(response, "baselines");
                    alerts = arr(response, "alerts");
                    state = nextState;
                    // Store the alert history and deduplication state together.
                    if (alerts.length() > 0) {
                        JSONArray combined = new JSONArray();
                        for (JSONObject alert : rows(alerts)) {
                            set(alert, "stamp", System.currentTimeMillis());
                            combined.put(alert);
                        }
                        for (JSONObject record : rows(history)) combined.put(record);
                        history = prune(combined);
                    }
                    prefs.edit().putString("state", state.toString()).putString("history", history.toString()).apply();
                }
                status = response.optString("status");
                delay = response.optInt("delay", delay);
            }
            notifyObservers(alerts);
            if (running) {
                long remaining = Math.min(delay, 300) * 1000L - (SystemClock.elapsedRealtime() - started);
                handler.postDelayed(tick, Math.max(150, remaining));
            }
        });
    }

    void save() {
        prefs.edit().putString("settings", config.toString()).apply();
    }

    void changed() {
        revision++;
        save();
        if (running && !busy) {
            handler.removeCallbacks(tick);
            handler.post(tick);
        }
        notifyObservers(new JSONArray());
    }

    boolean addStock(JSONObject candidate) {
        String code = candidate.optString("code");
        if (code.isEmpty() || findStock(code) != null) return false;
        arr(config, "stocks").put(object("code", code, "name", candidate.optString("name"),
                "note", "", "enabled", true, "tag", NORMAL));
        return true;
    }

    JSONObject findStock(String code) {
        for (JSONObject stock : rows(arr(config, "stocks"))) {
            if (code.equals(stock.optString("code"))) return stock;
        }
        return null;
    }

    void removeStock(String code) {
        JSONArray stocks = arr(config, "stocks");
        for (int i = 0; i < stocks.length(); i++) {
            if (code.equals(stocks.optJSONObject(i).optString("code"))) {
                stocks.remove(i);
                quotes.remove(code);
                changed();
                return;
            }
        }
    }

    void removeTag(String tag) {
        if (NORMAL.equals(tag) || BOARD.equals(tag)) return;
        JSONArray tags = arr(config, "tags");
        for (int i = 0; i < tags.length(); i++) if (tag.equals(tags.optString(i))) tags.remove(i);
        for (JSONObject stock : rows(arr(config, "stocks"))) {
            if (tag.equals(stock.optString("tag"))) set(stock, "tag", NORMAL);
        }
        JSONObject mappings = obj(config, "signal_tags");
        for (Iterator<String> keys = mappings.keys(); keys.hasNext();) {
            if (tag.equals(mappings.optString(keys.next()))) keys.remove();
        }
        changed();
    }

    private void record(String label, String detail) {
        JSONArray records = new JSONArray().put(object("label", label, "detail", detail,
                "stamp", System.currentTimeMillis()));
        for (JSONObject previous : rows(history)) records.put(previous);
        history = prune(records);
        prefs.edit().putString("history", history.toString()).apply();
    }

    void clearHistory() {
        history = new JSONArray();
        prefs.edit().remove("history").apply();
        notifyObservers(new JSONArray());
    }

    static JSONArray prune(JSONArray old) {
        JSONArray result = new JSONArray();
        long cutoff = System.currentTimeMillis() - HISTORY_AGE;
        for (JSONObject row : rows(old)) {
            if (row.optLong("stamp") >= cutoff && result.length() < 500) result.put(row);
        }
        return result;
    }

    private void notifyObservers(JSONArray alerts) {
        for (Observer observer : new ArrayList<>(observers)) observer.changed(alerts);
    }

    static JSONObject parse(String text) {
        try { return new JSONObject(text); }
        catch (JSONException ignored) { return new JSONObject(); }
    }

    static JSONArray parseArray(String text) {
        try { return new JSONArray(text); }
        catch (JSONException ignored) { return new JSONArray(); }
    }

    static JSONObject obj(JSONObject object, String key) {
        JSONObject value = object.optJSONObject(key);
        return value == null ? new JSONObject() : value;
    }

    static JSONArray arr(JSONObject object, String key) {
        JSONArray value = object.optJSONArray(key);
        return value == null ? new JSONArray() : value;
    }

    static List<JSONObject> rows(JSONArray value) {
        List<JSONObject> result = new ArrayList<>();
        for (int i = 0; i < value.length(); i++) {
            JSONObject row = value.optJSONObject(i);
            if (row != null) result.add(row);
        }
        return result;
    }

    static List<String> strings(JSONArray value) {
        List<String> result = new ArrayList<>();
        for (int i = 0; i < value.length(); i++) result.add(value.optString(i));
        return result;
    }

    static JSONObject object(Object... pairs) {
        JSONObject result = new JSONObject();
        for (int i = 0; i < pairs.length; i += 2) set(result, (String) pairs[i], pairs[i + 1]);
        return result;
    }

    static JSONArray array(String... items) {
        JSONArray result = new JSONArray();
        for (String item : items) result.put(item);
        return result;
    }

    static void set(JSONObject object, String key, Object value) {
        try { object.put(key, value); }
        catch (JSONException exception) { throw new IllegalArgumentException(key, exception); }
    }
}
