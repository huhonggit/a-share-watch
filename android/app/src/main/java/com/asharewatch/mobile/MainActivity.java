package com.asharewatch.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.database.Cursor;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.function.Consumer;

import static com.asharewatch.mobile.WatchModel.*;

public final class MainActivity extends Activity implements WatchModel.Observer {
    private static final int BLUE = 0xff1f5eeb, INK = 0xff132344, MUTED = 0xff536380;
    private static final int BG = 0xfff5f7fc, WHITE = Color.WHITE, PALE = 0xffe8efff;
    private static final int BORDER = 0xffdbe3f1, RED = 0xffbb2936, GREEN = 0xff087857;
    private static final int IMPORT_WATCHLIST = 1, IMPORT_MINUTE = 2, IMPORT_DAILY = 3, NOTIFICATIONS = 8;
    private static final String[] PAGES = {"自选", "信号", "记录", "设置"};
    private final Handler ui = new Handler(Looper.getMainLooper());
    private WatchModel model;
    private AlertSpeech previewSpeech;
    private LinearLayout body, navigation;
    private TextView subtitle, banner, startButton, refreshButton;
    private RowAdapter listAdapter;
    private TextView emptyState;
    private int page;
    private String stockFilter = "全部", signalFilter = "全部", historyFilter = "全部", historyQuery = "";
    private boolean startAfterPermission;
    private final Runnable hideBanner = () -> banner.setVisibility(View.GONE);

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        model = WatchModel.get(this);
        previewSpeech = new AlertSpeech(this, this::toast);
        if (state != null) page = state.getInt("page");
        LinearLayout root = column();
        root.setBackgroundColor(BG);
        setContentView(root);
        LinearLayout header = column();
        header.setPadding(dp(20), dp(10), dp(20), dp(12));
        header.addView(label("A 股盯盘", 27, INK, true));
        subtitle = label("", 12, MUTED, false);
        header.addView(subtitle);
        root.addView(header);
        banner = label("", 14, WHITE, true);
        banner.setBackgroundColor(INK);
        banner.setPadding(dp(18), dp(11), dp(18), dp(11));
        banner.setVisibility(View.GONE);
        banner.setOnClickListener(v -> showPage(2));
        root.addView(banner);
        body = column();
        root.addView(body, new LinearLayout.LayoutParams(-1, 0, 1));
        navigation = row();
        navigation.setPadding(dp(12), dp(5), dp(12), dp(5));
        navigation.setBackgroundColor(WHITE);
        root.addView(navigation);
        showPage(page);
    }

    @Override protected void onStart() {
        super.onStart();
        model.observers.add(this);
        changed(new JSONArray());
    }

    @Override protected void onStop() {
        model.observers.remove(this);
        super.onStop();
    }

    @Override protected void onDestroy() {
        previewSpeech.close();
        super.onDestroy();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        state.putInt("page", page);
        super.onSaveInstanceState(state);
    }

    @Override public void onBackPressed() {
        if (page != 0) showPage(0);
        else super.onBackPressed();
    }

    private void showPage(int selected) {
        page = selected;
        listAdapter = null;
        emptyState = null;
        startButton = refreshButton = null;
        body.removeAllViews();
        navigation.removeAllViews();
        String[] icons = {"▤", "◈", "◷", "⚙"};
        for (int i = 0; i < PAGES.length; i++) {
            int destination = i;
            TextView item = label(icons[i] + "\n" + PAGES[i], 13, i == page ? BLUE : MUTED, i == page);
            item.setGravity(Gravity.CENTER);
            item.setMinHeight(dp(54));
            item.setBackground(ripple(i == page ? PALE : WHITE, 14));
            item.setContentDescription(PAGES[i]);
            item.setSelected(i == page);
            item.setOnClickListener(v -> showPage(destination));
            navigation.addView(item, new LinearLayout.LayoutParams(0, -2, 1));
        }
        switch (page) {
            case 1: signalPage(); break;
            case 2: historyPage(); break;
            case 3: settingsPage(); break;
            default: watchPage(); break;
        }
        changed(new JSONArray());
    }

    private void watchPage() {
        LinearLayout dashboard = column();
        dashboard.setPadding(dp(16), dp(12), dp(16), dp(13));
        GradientDrawable gradient = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0xff173c9b, 0xff2360f3});
        gradient.setCornerRadius(dp(18));
        dashboard.setBackground(gradient);
        LinearLayout.LayoutParams bounds = new LinearLayout.LayoutParams(-1, -2);
        bounds.setMargins(dp(16), 0, dp(16), dp(8));
        body.addView(dashboard, bounds);
        labelIn(dashboard, "自选盯盘", 19, WHITE, true);
        LinearLayout actions = row();
        startButton = action("开始盯盘", true, () -> toggleMonitoring());
        refreshButton = action("刷新", false, () -> {
            if (requireStocks()) model.poll(true);
        });
        refreshButton.setMinWidth(dp(72));
        actions.addView(startButton, weighted());
        actions.addView(refreshButton, spaced());
        dashboard.addView(actions);
        LinearLayout tools = toolbar();
        tools.addView(action("+ 添加股票", true, this::addStockDialog), weighted());
        tools.addView(action("导入自选", false, () -> filePicker(IMPORT_WATCHLIST)), spaced());
        List<String> tags = new ArrayList<>();
        tags.add("全部");
        tags.addAll(strings(arr(model.config, "tags")));
        if (!tags.contains(stockFilter)) stockFilter = "全部";
        filters(tags, stockFilter, value -> { stockFilter = value; showPage(0); });
        rowsView();
    }

    private void signalPage() {
        LinearLayout tools = toolbar();
        tools.addView(action("导入抓板信号", true, this::importBoard), weighted());
        tools.addView(action("导入公式", false, () -> new AlertDialog.Builder(this).setTitle("导入公式")
                .setItems(new String[]{"分时公式（TXT）", "日线公式（TXT）"},
                        (d, i) -> filePicker(i == 0 ? IMPORT_MINUTE : IMPORT_DAILY)).show()), spaced());
        filters(Arrays.asList("全部", "分时", "日线", "已启用"), signalFilter,
                value -> { signalFilter = value; showPage(1); });
        rowsView();
    }

    private void historyPage() {
        LinearLayout tools = toolbar();
        EditText search = entry("搜索代码、名称或信号", historyQuery, InputType.TYPE_CLASS_TEXT);
        search.setSingleLine(true);
        tools.addView(search, weighted());
        tools.addView(action("清空", false, () -> confirm("清空记录", "删除本机保存的盯盘记录？",
                model::clearHistory)), spaced());
        onText(search, value -> { historyQuery = value.trim(); updateRows(); });
        filters(Arrays.asList("全部", "信号", "运行"), historyFilter,
                value -> { historyFilter = value; showPage(2); });
        rowsView();
    }

    private void settingsPage() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout content = column();
        content.setPadding(dp(16), dp(6), dp(16), dp(16));
        scroll.addView(content);
        body.addView(scroll);
        LinearLayout tags = card();
        labelIn(tags, "标签设置", 18, INK, true);
        HorizontalScrollView tagScroll = new HorizontalScrollView(this);
        tagScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout tagRow = row();
        tagScroll.addView(tagRow);
        tags.addView(tagScroll, spacedRow());
        for (String tag : strings(arr(model.config, "tags"))) {
            boolean builtIn = tag.equals(NORMAL) || tag.equals(BOARD);
            TextView chip = pill(tag + (builtIn ? "" : "  ×"), true);
            tagRow.addView(chip, spaced());
            if (!builtIn) chip.setOnClickListener(v -> confirm("删除标签", "使用「" + tag +
                    "」的股票和信号将改为「普通」。", () -> { model.removeTag(tag); showPage(3); }));
        }
        tags.addView(action("+ 新增标签", false, this::addTag), spacedRow());
        content.addView(tags, cardBounds());
        LinearLayout polling = card();
        labelIn(polling, "轮询与弹窗", 18, INK, true);
        setting(polling, "interval", "轮询间隔", "秒", 1, 3600, false);
        setting(polling, "cooldown", "同类提醒间隔", "秒", 0, 86400, false);
        setting(polling, "tolerance", "接近价位阈值", "%", .01, 10, true);
        setting(polling, "duration", "弹窗时长", "秒", 3, 120, false);
        content.addView(polling, cardBounds());
        LinearLayout alerts = card();
        labelIn(alerts, "提醒方式", 18, INK, true);
        switchSetting(alerts, "notifications", "系统通知");
        switchSetting(alerts, "sound", "通知提示音");
        switchSetting(alerts, "speech", "语音播报");
        labelIn(alerts, "熄屏后继续盯盘，请在电池设置中将 A 股盯盘设为不受优化限制。", 13, MUTED, false);
        alerts.addView(action("熄屏盯盘 · 电池设置", false, this::openBatterySettings), spacedRow());
        alerts.addView(action("测试提醒", false, () -> {
            if (canAskNotifications()) requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS);
            JSONArray sample = new JSONArray().put(object("name", "示例股票", "label", "测试提醒",
                    "change_percent", 1.23, "detail", "应用内与系统通知测试"));
            showBanner(sample);
            if (model.config.optBoolean("speech")) previewSpeech.speak(sample);
            WatchService.send(this, model.config, sample);
        }));
        content.addView(alerts, cardBounds());
    }

    private void updateRows() {
        if (listAdapter == null) return;
        String key;
        if (page == 0) key = stockFilter + "|" + arr(model.config, "stocks") + "|" + model.quoteRevision;
        else if (page == 1) key = signalFilter + "|" + model.signalRows + "|" + arr(model.config, "signals") +
                obj(model.config, "aliases") + obj(model.config, "signal_tags");
        else key = historyFilter + "|" + historyQuery + "|" + model.history;
        if (key.equals(listAdapter.key)) return;
        listAdapter.key = key;
        List<JSONObject> data = new ArrayList<>();
        String empty;
        if (page == 0) {
            for (JSONObject stock : rows(arr(model.config, "stocks"))) {
                if ("全部".equals(stockFilter) || stockFilter.equals(stock.optString("tag"))) data.add(stock);
            }
            empty = "全部".equals(stockFilter) ? "还没有自选股票\n点击「添加股票」开始" : "这个标签下还没有股票";
        } else if (page == 1) {
            List<String> enabled = strings(arr(model.config, "signals"));
            for (JSONObject signal : rows(model.signalRows)) {
                boolean daily = "daily".equals(signal.optString("period"));
                if ("全部".equals(signalFilter) || ("日线".equals(signalFilter) && daily) ||
                        ("分时".equals(signalFilter) && !daily) ||
                        ("已启用".equals(signalFilter) && enabled.contains(signal.optString("key")))) data.add(signal);
            }
            empty = model.ready ? "没有符合条件的信号" : "正在读取信号";
        } else {
            String query = historyQuery.toLowerCase(Locale.ROOT);
            for (JSONObject entry : rows(prune(model.history))) {
                boolean run = "运行".equals(entry.optString("label"));
                if (("运行".equals(historyFilter) && !run) || ("信号".equals(historyFilter) && run)) continue;
                if ((entry.optString("code") + entry.optString("name") + entry.optString("label")).toLowerCase(Locale.ROOT)
                        .contains(query)) data.add(entry);
            }
            empty = "暂无匹配记录";
        }
        listAdapter.data = data;
        emptyState.setText(empty);
        listAdapter.notifyDataSetChanged();
    }

    @Override public void changed(JSONArray alerts) {
        updateHeader();
        if (alerts.length() > 0) showBanner(alerts);
        updateRows();
    }

    private void updateHeader() {
        String state = model.running ? "盯盘中" : "未盯盘";
        subtitle.setText(state + " · " + model.status);
        subtitle.setMaxLines(2);
        if (startButton != null) {
            startButton.setText(model.running ? "停止盯盘" : "开始盯盘");
            startButton.setEnabled(model.ready);
            refreshButton.setText(model.busy ? "刷新中" : "刷新");
            refreshButton.setEnabled(model.ready && !model.busy);
        }
    }

    private void showBanner(JSONArray alerts) {
        JSONObject alert = alerts.optJSONObject(0);
        banner.setText(WatchService.alertTitle(alert) +
                (alerts.length() > 1 ? "  +" + (alerts.length() - 1) : "") + "\n" +
                WatchService.alertChange(alert) + "\n" + alert.optString("detail"));
        banner.setMaxLines(3);
        banner.setVisibility(View.VISIBLE);
        ui.removeCallbacks(hideBanner);
        ui.postDelayed(hideBanner, model.config.optInt("duration", 8) * 1000L);
    }

    private View stockCard(JSONObject stock) {
        String code = stock.optString("code");
        JSONObject quote = obj(model.quotes, code);
        LinearLayout card = card(), top = row();
        LinearLayout title = column();
        String name = stock.optString("note");
        if (name.isEmpty()) name = quote.optString("name", stock.optString("name"));
        labelIn(title, name.isEmpty() ? code.toUpperCase(Locale.ROOT) : name, 17, INK, true);
        labelIn(title, code.toUpperCase(Locale.ROOT) + "  ·  " + stock.optString("tag"), 12, MUTED, false);
        top.addView(title, weighted());
        LinearLayout prices = column();
        double change = quote.optDouble("change", 0);
        int color = change > 0 ? RED : change < 0 ? GREEN : INK;
        TextView last = label(number(quote, "price", "%.3f"), 21, color, true);
        last.setGravity(Gravity.END);
        prices.addView(last);
        TextView delta = label(number(quote, "change", "%+.2f%%"), 13, color, false);
        delta.setGravity(Gravity.END);
        prices.addView(delta);
        top.addView(prices);
        card.addView(top);
        JSONArray line = arr(quote, "line");
        if (line.length() > 1) card.addView(new Trend(line, quote.optDouble("previous")), new LinearLayout.LayoutParams(-1, dp(47)));
        String state = stock.optBoolean("enabled") ? quote.optString("status", "等待行情") : "已暂停";
        labelIn(card, state, 12, MUTED, false).setMaxLines(2);
        card.setOnClickListener(v -> stockDetails(stock));
        card.setOnLongClickListener(v -> { editStock(stock); return true; });
        return listTile(card);
    }

    private View signalCard(JSONObject signal) {
        String key = signal.optString("key");
        JSONObject aliases = obj(model.config, "aliases");
        String name = aliases.optString(key, signal.optString("label"));
        LinearLayout card = card(), title = row(), info = column();
        labelIn(info, name, 16, INK, true);
        boolean daily = "daily".equals(signal.optString("period"));
        labelIn(info, (daily ? "日线" : "分时") + " · " + signal.optString("source"), 12, MUTED, false);
        title.addView(info, weighted());
        Switch enabled = new Switch(this);
        enabled.setContentDescription("启用 " + name);
        enabled.setChecked(strings(arr(model.config, "signals")).contains(key));
        enabled.setMinHeight(dp(46));
        enabled.setOnCheckedChangeListener((button, value) -> changeEnabled(key, value));
        title.addView(enabled);
        card.addView(title);
        LinearLayout tools = row();
        String tag = obj(model.config, "signal_tags").optString(key, NORMAL);
        tools.addView(action(tag + "  ▾", false, () -> chooseTag(tag, next -> {
            set(obj(model.config, "signal_tags"), key, next);
            model.changed();
        })), weighted());
        tools.addView(action("更多", false, () -> signalOptions(signal)), spaced());
        card.addView(tools);
        return listTile(card);
    }

    private View historyCard(JSONObject entry) {
        LinearLayout card = card();
        String title = entry.optString("name");
        if (!title.isEmpty()) title += " · ";
        labelIn(card, title + entry.optString("label"), 16, INK, true);
        String stamp = new SimpleDateFormat("MM-dd HH:mm:ss", Locale.SIMPLIFIED_CHINESE)
                .format(new Date(entry.optLong("stamp")));
        labelIn(card, stamp + "  " + entry.optString("code").toUpperCase(Locale.ROOT), 12, MUTED, false);
        labelIn(card, entry.optString("detail"), 14, INK, false);
        return listTile(card);
    }

    private void rowsView() {
        ListView list = new ListView(this);
        list.setDivider(null);
        list.setClipToPadding(false);
        list.setPadding(0, dp(2), 0, dp(8));
        listAdapter = new RowAdapter();
        list.setAdapter(listAdapter);
        LinearLayout.LayoutParams listBounds = new LinearLayout.LayoutParams(-1, 0, 1);
        body.addView(list, listBounds);
        emptyState = label("", 15, MUTED, false);
        emptyState.setGravity(Gravity.CENTER);
        body.addView(emptyState, new LinearLayout.LayoutParams(-1, 0, 1));
        list.setEmptyView(emptyState);
        updateRows();
    }

    private final class RowAdapter extends BaseAdapter {
        List<JSONObject> data = new ArrayList<>();
        String key;
        @Override public int getCount() { return data.size(); }
        @Override public JSONObject getItem(int i) { return data.get(i); }
        @Override public long getItemId(int i) { return i; }
        @Override public View getView(int i, View previous, ViewGroup parent) {
            JSONObject item = getItem(i);
            if (page == 0) return stockCard(item);
            if (page == 1) return signalCard(item);
            return historyCard(item);
        }
    }

    private void stockDetails(JSONObject stock) {
        String code = stock.optString("code");
        JSONObject quote = obj(model.quotes, code);
        LinearLayout content = dialogContent();
        labelIn(content, "最新价  " + number(quote, "price", "%.3f") +
                "        涨跌  " + number(quote, "change", "%+.2f%%"), 17, INK, true);
        JSONArray line = arr(quote, "line");
        if (line.length() > 1) content.addView(new Trend(line, quote.optDouble("previous")), new LinearLayout.LayoutParams(-1, dp(140)));
        labelIn(content, "开盘 " + number(quote, "opening", "%.3f") +
                "   支撑 " + number(quote, "support", "%.3f") +
                "   阻力 " + number(quote, "resistance", "%.3f"), 14, MUTED, false);
        labelIn(content, quote.optString("status", "等待行情"), 14, MUTED, false);
        String daily = quote.optString("daily");
        if (!daily.isEmpty()) labelIn(content, daily, 14, MUTED, false);
        String time = quote.optString("time");
        if (time.length() == 14) labelIn(content, "北京时间 " + time.substring(8, 10) + ":" +
                time.substring(10, 12) + ":" + time.substring(12), 12, MUTED, false);
        new AlertDialog.Builder(this).setTitle(code.toUpperCase(Locale.ROOT) + "  " + stock.optString("name"))
                .setView(content).setNegativeButton("关闭", null)
                .setNeutralButton("大单雷达", (d, w) -> radar(stock))
                .setPositiveButton("编辑自选", (d, w) -> editStock(stock)).show();
    }

    private void radar(JSONObject stock) {
        RadarPanel panel = new RadarPanel(stock);
        panel.dialog.show();
        panel.fetch("orders", "");
    }

    private final class RadarPanel {
        final JSONObject stock;
        final AlertDialog dialog;
        final LinearLayout results = column();
        int request;

        RadarPanel(JSONObject stock) {
            this.stock = stock;
            LinearLayout content = dialogContent(), controls = row();
            controls.addView(action("大单成交", true, () -> fetch("orders", "")), weighted());
            controls.addView(action("龙虎榜", false, () -> fetch("leaderboard", "")), spaced());
            content.addView(controls);
            ScrollView scroll = new ScrollView(MainActivity.this);
            scroll.addView(results);
            content.addView(scroll, new LinearLayout.LayoutParams(-1, dp(350)));
            dialog = new AlertDialog.Builder(MainActivity.this).setTitle("大单雷达 · " + stock.optString("name"))
                    .setView(content).setNegativeButton("关闭", null).create();
        }

        void fetch(String kind, String date) {
            int current = ++request;
            results.removeAllViews();
            labelIn(results, "正在加载", 14, MUTED, false);
            model.query("radar", object("code", stock.optString("code"), "kind", kind, "date", date),
                    (response, error) -> {
                if (!dialog.isShowing() || current != request) return;
                results.removeAllViews();
                if (error != null) {
                    labelIn(results, "查询失败 · " + error, 14, MUTED, false);
                    results.addView(action("重试", false, () -> fetch(kind, date)));
                    return;
                }
                List<JSONObject> entries = rows(arr(response, "rows"));
                if ("orders".equals(kind)) {
                    labelIn(results, "同花顺 · 最近大单", 12, MUTED, false);
                    for (JSONObject order : entries) {
                        String side = order.optString("nature");
                        labelIn(results, order.optString("ctime") + "   " + side, 14, side.contains("买") ? RED : GREEN, true);
                        labelIn(results, order.optString("avgprice") + " 元   " + order.optString("volume") +
                                "   " + money(order.optDouble("money")), 13, MUTED, false);
                    }
                } else {
                    String session = response.optString("time", date);
                    List<String> dates = strings(arr(response, "dates"));
                    if (!dates.isEmpty()) results.addView(action(session + "  ▾", false, () ->
                            new AlertDialog.Builder(MainActivity.this).setTitle("上榜日期")
                                    .setItems(dates.toArray(new String[0]), (d, i) -> fetch(kind, dates.get(i))).show()));
                    if (!entries.isEmpty()) labelIn(results, "净买入 " + money(response.optDouble("total")), 16, INK, true);
                    for (JSONObject entry : entries) {
                        for (String reason : strings(arr(entry, "UpReason"))) labelIn(results, reason, 14, INK, true);
                        seats("买入席位", arr(entry, "BuyList"));
                        seats("卖出席位", arr(entry, "SellList"));
                    }
                }
                if (entries.isEmpty()) labelIn(results, "暂无数据", 14, MUTED, false);
            });
        }

        void seats(String title, JSONArray entries) {
            if (entries.length() == 0) return;
            labelIn(results, title, 15, BLUE, true);
            for (JSONObject row : rows(entries)) {
                labelIn(results, row.optString("Name"), 14, INK, true);
                labelIn(results, "买入 " + money(row.optDouble("Buy")) + " · 卖出 " + money(row.optDouble("Sell")),
                        13, MUTED, false);
            }
        }

        String money(double value) {
            if (!Double.isFinite(value)) return "—";
            if (Math.abs(value) >= 1e8) return String.format(Locale.US, "%.2f 亿", value / 1e8);
            return String.format(Locale.US, "%.2f 万", value / 1e4);
        }
    }

    private void editStock(JSONObject stock) {
        LinearLayout fields = dialogContent();
        EditText note = entry("备注名称", stock.optString("note"), InputType.TYPE_CLASS_TEXT);
        fields.addView(note);
        String[] tag = {stock.optString("tag", NORMAL)};
        TextView tagSelect = action(tag[0] + "  ▾", false, () -> {});
        tagSelect.setOnClickListener(v -> chooseTag(tag[0], value -> { tag[0] = value; tagSelect.setText(value + "  ▾"); }));
        fields.addView(tagSelect);
        Switch enabled = new Switch(this);
        enabled.setText("启用盯盘");
        enabled.setChecked(stock.optBoolean("enabled"));
        fields.addView(enabled);
        new AlertDialog.Builder(this).setTitle("编辑 " + stock.optString("code").toUpperCase(Locale.ROOT))
                .setView(fields).setNegativeButton("取消", null)
                .setNeutralButton("删除", (d, w) -> confirm("删除自选", "移除这只股票？",
                        () -> model.removeStock(stock.optString("code"))))
                .setPositiveButton("保存", (d, w) -> {
                    set(stock, "note", note.getText().toString().trim());
                    set(stock, "tag", tag[0]);
                    set(stock, "enabled", enabled.isChecked());
                    model.changed();
                }).show();
    }

    private void addStockDialog() {
        LinearLayout fields = dialogContent();
        EditText input = entry("股票代码、名称或拼音", "", InputType.TYPE_CLASS_TEXT);
        input.setSingleLine(true);
        fields.addView(input);
        LinearLayout matches = column();
        matches.setPadding(0, dp(4), 0, dp(4));
        ScrollView results = new ScrollView(this);
        results.addView(matches);
        fields.addView(results, new LinearLayout.LayoutParams(-1, dp(220)));
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("添加股票").setView(fields)
                .setNegativeButton("取消", null).setPositiveButton("添加代码", null).create();
        Consumer<JSONObject> add = stock -> {
            if (model.addStock(stock)) {
                stockFilter = "全部";
                model.changed();
                dialog.dismiss();
                showPage(0);
                if (!model.running) model.poll(true);
            } else toast("这只股票已在自选中");
        };
        Runnable search = () -> {
            String query = input.getText().toString().trim();
            if (query.isEmpty() || !dialog.isShowing()) return;
            model.query("search", object("query", query), (result, error) -> {
                if (!dialog.isShowing() || !query.equals(input.getText().toString().trim())) return;
                matches.removeAllViews();
                if (error != null) labelIn(matches, "检索暂不可用，可直接添加股票代码", 14, MUTED, false);
                else {
                    JSONArray stocks = arr(result, "stocks");
                    if (stocks.length() == 0) labelIn(matches, "暂无匹配，可直接添加股票代码", 14, MUTED, false);
                    for (JSONObject stock : rows(stocks)) {
                        matches.addView(action(stock.optString("name") + "  " + stock.optString("code").toUpperCase(Locale.ROOT),
                                false, () -> add.accept(stock)), spacedRow());
                    }
                }
            });
        };
        onText(input, value -> {
            ui.removeCallbacks(search);
            matches.removeAllViews();
            ui.postDelayed(search, 250);
        });
        dialog.setOnDismissListener(d -> ui.removeCallbacks(search));
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v ->
                model.query("stock", object("code", input.getText().toString()), (result, error) -> {
                    if (!dialog.isShowing()) return;
                    if (error == null) add.accept(result);
                    else input.setError("请输入有效的六位股票代码");
                }));
    }

    private void changeEnabled(String key, boolean enabled) {
        Set<String> keys = new LinkedHashSet<>(strings(arr(model.config, "signals")));
        if (enabled) keys.add(key); else keys.remove(key);
        set(model.config, "signals", new JSONArray(keys));
        model.changed();
    }

    private void signalOptions(JSONObject signal) {
        String key = signal.optString("key");
        JSONObject aliases = obj(model.config, "aliases");
        boolean imported = signal.optBoolean("imported");
        new AlertDialog.Builder(this).setTitle(signal.optString("label")).setItems(imported ?
                new String[]{"编辑别名", "删除导入信号"} : new String[]{"编辑别名"}, (d, i) -> {
            if (i == 0) prompt("信号别名", "留空恢复原名", aliases.optString(key), InputType.TYPE_CLASS_TEXT,
                    value -> { set(aliases, key, value.isEmpty() ? null : value); model.changed(); return null; });
            else confirm("删除信号", "删除「" + signal.optString("label") + "」？", () -> removeSignal(key));
        }).show();
    }

    private void removeSignal(String key) {
        JSONArray imports = arr(model.config, "imports");
        String before = imports.toString();
        model.query("remove_signal", object("key", key, "imports", imports), (result, error) -> {
            if (error != null) { toast(error); return; }
            if (!before.equals(arr(model.config, "imports").toString())) {
                toast("导入列表已更新，请重试");
                return;
            }
            set(model.config, "imports", arr(result, "imports"));
            obj(model.config, "signal_tags").remove(key);
            obj(model.config, "aliases").remove(key);
            changeEnabled(key, false);
            model.reloadSignals();
        });
    }

    private void importBoard() {
        if (!model.ready) { toast("正在读取信号"); return; }
        JSONArray entries = arr(model.config, "imports");
        JSONObject preset = null;
        for (JSONObject entry : rows(entries)) if ("board".equals(entry.optString("preset"))) preset = entry;
        Set<String> enabled = new LinkedHashSet<>(strings(arr(model.config, "signals")));
        if (preset == null) {
            entries.put(object("preset", "board"));
            enabled.addAll(strings(model.boardKeys));
        } else {
            enabled.addAll(strings(arr(preset, "removed")));
            preset.remove("removed");
        }
        for (String key : strings(model.boardKeys)) set(obj(model.config, "signal_tags"), key, BOARD);
        set(model.config, "signals", new JSONArray(enabled));
        model.changed();
        model.reloadSignals();
        toast("抓板信号已设为「抓板」标签");
    }

    private void addTag() {
        prompt("新增标签", "标签名称", "", InputType.TYPE_CLASS_TEXT, value -> {
            if (value.isEmpty()) return "请输入标签名称";
            if (strings(arr(model.config, "tags")).contains(value)) return "标签已存在";
            arr(model.config, "tags").put(value);
            model.changed();
            showPage(3);
            return null;
        });
    }

    private void chooseTag(String current, Consumer<String> done) {
        List<String> tags = strings(arr(model.config, "tags"));
        new AlertDialog.Builder(this).setTitle("选择标签")
                .setSingleChoiceItems(tags.toArray(new String[0]), tags.indexOf(current), (dialog, index) -> {
                    dialog.dismiss();
                    done.accept(tags.get(index));
                }).setNegativeButton("取消", null).show();
    }

    private void setting(LinearLayout parent, String key, String title, String units, double min, double max, boolean decimal) {
        TextView value = action(title + "   " + model.config.optString(key) + " " + units, false, () -> {});
        value.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        value.setOnClickListener(v -> prompt(title + "（" + units + "）", min + "–" + max, model.config.optString(key),
                InputType.TYPE_CLASS_NUMBER | (decimal ? InputType.TYPE_NUMBER_FLAG_DECIMAL : 0), input -> {
                    try {
                        double number = Double.parseDouble(input);
                        if (!Double.isFinite(number) || number < min || number > max || (!decimal && number != (int) number))
                            return "请输入范围内的数值";
                        if (decimal) set(model.config, key, number);
                        else set(model.config, key, (int) number);
                        model.changed();
                        value.setText(title + "   " + model.config.optString(key) + " " + units);
                        return null;
                    } catch (NumberFormatException error) { return "请输入有效数值"; }
                }));
        parent.addView(value, spacedRow());
    }

    private void switchSetting(LinearLayout parent, String key, String title) {
        Switch control = new Switch(this);
        control.setText(title);
        control.setTextColor(INK);
        control.setTextSize(15);
        control.setMinHeight(dp(48));
        control.setChecked(model.config.optBoolean(key));
        control.setOnCheckedChangeListener((button, checked) -> {
            set(model.config, key, checked);
            model.save();
            if (!checked && key.equals("speech")) previewSpeech.close();
            if (checked && key.equals("notifications") && canAskNotifications())
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS);
        });
        parent.addView(control);
    }

    private boolean canAskNotifications() {
        return Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED;
    }

    private boolean requireStocks() {
        if (model.hasEnabledStocks()) return true;
        toast("请先添加并启用股票");
        return false;
    }

    private void openBatterySettings() {
        if (getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName())) {
            toast("A 股盯盘已允许在熄屏时继续运行");
            return;
        }
        try {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        } catch (ActivityNotFoundException ignored) {
            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName())));
        }
    }

    private void toggleMonitoring() {
        Intent service = new Intent(this, WatchService.class);
        if (model.running) stopService(service);
        else if (requireStocks()) {
            if (model.config.optBoolean("notifications") && canAskNotifications()) {
                startAfterPermission = true;
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS);
            } else startForegroundService(service);
        }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == NOTIFICATIONS && startAfterPermission) {
            startAfterPermission = false;
            startForegroundService(new Intent(this, WatchService.class));
        }
    }

    private void filePicker(int kind) {
        Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(open, kind);
    }

    @Override protected void onActivityResult(int request, int result, Intent intent) {
        super.onActivityResult(request, result, intent);
        if (result != RESULT_OK || intent == null || intent.getData() == null) return;
        Uri uri = intent.getData();
        model.commands.execute(() -> {
            try {
                String name = documentName(uri);
                String encoded = Base64.encodeToString(readDocument(uri), Base64.NO_WRAP);
                ui.post(() -> processImport(request, name, encoded));
            } catch (Exception error) {
                ui.post(() -> toast("无法读取所选文件 · " + error.getMessage()));
            }
        });
    }

    private String documentName(Uri uri) {
        try (Cursor cursor = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) return cursor.getString(0);
        }
        return "导入.txt";
    }

    private byte[] readDocument(Uri uri) throws IOException {
        try (InputStream input = getContentResolver().openInputStream(uri);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            if (input == null) throw new IOException("文件不可读");
            byte[] buffer = new byte[8192];
            for (int read; (read = input.read(buffer)) != -1;) {
                if (output.size() + read > 2_000_000) throw new IOException("文件超过 2 MB");
                output.write(buffer, 0, read);
            }
            return output.toByteArray();
        }
    }

    private void processImport(int request, String name, String encoded) {
        boolean watchlist = request == IMPORT_WATCHLIST;
        String extension = name.toLowerCase(Locale.ROOT);
        if (!extension.endsWith(".txt") && !(watchlist && extension.endsWith(".blk"))) {
            toast(watchlist ? "请选择通达信 BLK 或股票代码 TXT" : "请选择公式 TXT 文件");
            return;
        }
        JSONObject options = object("data", encoded, "name", name,
                "period", request == IMPORT_DAILY ? "daily" : "minute", "imports", arr(model.config, "imports"));
        model.query(watchlist ? "watchlist" : "formula", options, (result, error) -> {
            if (error != null) { toast(error); return; }
            if (watchlist) {
                int added = 0;
                for (JSONObject stock : rows(arr(result, "stocks"))) if (model.addStock(stock)) added++;
                model.changed();
                toast("新增 " + added + " 只股票 · 跳过 " + result.optInt("skipped") + " 行");
            } else {
                arr(model.config, "imports").put(obj(result, "entry"));
                Set<String> enabled = new LinkedHashSet<>(strings(arr(model.config, "signals")));
                enabled.addAll(strings(arr(result, "keys")));
                set(model.config, "signals", new JSONArray(enabled));
                model.changed();
                model.reloadSignals();
                List<String> warnings = strings(arr(result, "warnings"));
                if (warnings.isEmpty()) toast("公式已导入");
                else new AlertDialog.Builder(this).setTitle("公式已导入").setMessage(String.join("\n", warnings))
                        .setPositiveButton("确定", null).show();
            }
        });
    }

    private void filters(List<String> items, String active, Consumer<String> selected) {
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout choices = row();
        choices.setPadding(dp(16), dp(1), dp(16), dp(5));
        scroll.addView(choices);
        for (String item : items) {
            TextView chip = pill(item, item.equals(active));
            chip.setOnClickListener(v -> selected.accept(item));
            LinearLayout.LayoutParams bounds = new LinearLayout.LayoutParams(-2, -2);
            bounds.setMarginEnd(dp(8));
            choices.addView(chip, bounds);
        }
        body.addView(scroll);
    }

    private TextView pill(String text, boolean active) {
        TextView chip = label(text, 13, active ? BLUE : MUTED, active);
        chip.setGravity(Gravity.CENTER);
        chip.setPadding(dp(14), 0, dp(14), 0);
        chip.setMinHeight(dp(44));
        chip.setBackground(ripple(active ? PALE : WHITE, 19));
        return chip;
    }

    private LinearLayout toolbar() {
        LinearLayout bar = row();
        bar.setPadding(dp(16), dp(5), dp(16), dp(6));
        body.addView(bar);
        return bar;
    }

    private LinearLayout card() {
        LinearLayout card = column();
        card.setBackground(round(WHITE, 16, BORDER));
        card.setPadding(dp(14), dp(12), dp(14), dp(12));
        return card;
    }

    private LinearLayout.LayoutParams cardBounds() {
        LinearLayout.LayoutParams bounds = new LinearLayout.LayoutParams(-1, -2);
        bounds.setMargins(0, 0, 0, dp(10));
        return bounds;
    }

    private View listTile(LinearLayout card) {
        LinearLayout tile = column();
        tile.setPadding(dp(16), dp(4), dp(16), dp(4));
        tile.addView(card);
        return tile;
    }

    private LinearLayout dialogContent() {
        LinearLayout content = column();
        content.setPadding(dp(20), dp(12), dp(20), dp(8));
        return content;
    }

    private TextView action(String value, boolean primary, Runnable callback) {
        TextView button = label(value, 14, primary ? WHITE : BLUE, true);
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(dp(48));
        button.setPadding(dp(12), dp(4), dp(12), dp(4));
        button.setBackground(ripple(primary ? BLUE : PALE, 12));
        button.setOnClickListener(v -> callback.run());
        button.setFocusable(true);
        return button;
    }

    private void confirm(String title, String message, Runnable yes) {
        new AlertDialog.Builder(this).setTitle(title).setMessage(message)
                .setNegativeButton("取消", null).setPositiveButton("确认", (d, w) -> yes.run()).show();
    }

    interface Validate { String apply(String value); }

    private void prompt(String title, String hint, String initial, int type, Validate validate) {
        LinearLayout content = dialogContent();
        EditText entry = entry(hint, initial, type);
        content.addView(entry);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle(title).setView(content)
                .setNegativeButton("取消", null).setPositiveButton("保存", null).show();
        Button okay = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
        okay.setOnClickListener(v -> {
            String error = validate.apply(entry.getText().toString().trim());
            if (error == null) dialog.dismiss(); else entry.setError(error);
        });
    }

    private EditText entry(String hint, String value, int type) {
        EditText edit = new EditText(this);
        edit.setHint(hint);
        edit.setText(value);
        edit.setInputType(type);
        edit.setTextSize(16);
        edit.setMinHeight(dp(48));
        return edit;
    }

    private static void onText(EditText entry, Consumer<String> changed) {
        entry.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) { changed.accept(s.toString()); }
            @Override public void afterTextChanged(Editable editable) {}
        });
    }

    private void toast(String message) { Toast.makeText(this, message, Toast.LENGTH_SHORT).show(); }
    private int dp(float value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private LinearLayout column() { LinearLayout box = new LinearLayout(this); box.setOrientation(LinearLayout.VERTICAL); return box; }
    private LinearLayout row() { LinearLayout box = new LinearLayout(this); box.setGravity(Gravity.CENTER_VERTICAL); return box; }
    private LinearLayout.LayoutParams weighted() { return new LinearLayout.LayoutParams(0, -2, 1); }
    private LinearLayout.LayoutParams spaced() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-2, -2);
        params.setMarginStart(dp(8));
        return params;
    }

    private LinearLayout.LayoutParams spacedRow() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.setMargins(0, dp(4), 0, dp(4));
        return params;
    }

    private TextView labelIn(LinearLayout parent, String text, int size, int color, boolean bold) {
        TextView label = label(text, size, color, bold);
        parent.addView(label);
        return label;
    }

    private TextView label(String text, int size, int color, boolean bold) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextSize(size);
        label.setTextColor(color);
        if (bold) label.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return label;
    }

    private GradientDrawable round(int color, int radius, int border) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        if (border != 0) shape.setStroke(dp(1), border);
        return shape;
    }

    private RippleDrawable ripple(int color, int radius) {
        return new RippleDrawable(ColorStateList.valueOf(0x331f5eeb), round(color, radius, 0), null);
    }

    private static String number(JSONObject quote, String key, String format) {
        double value = quote.optDouble(key);
        return Double.isFinite(value) ? String.format(Locale.US, format, value) : "—";
    }

    private final class Trend extends View {
        private final double[] points;
        private final double previous;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();

        Trend(JSONArray data, double previous) {
            super(MainActivity.this);
            points = new double[data.length()];
            for (int i = 0; i < data.length(); i++) points[i] = data.optDouble(i);
            this.previous = previous;
            setContentDescription("分时走势");
        }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            double lo = Double.POSITIVE_INFINITY, hi = Double.NEGATIVE_INFINITY;
            for (double point : points) if (Double.isFinite(point)) { lo = Math.min(lo, point); hi = Math.max(hi, point); }
            if (!Double.isFinite(lo)) return;
            double span = Math.max(.002, hi - lo);
            float padding = dp(5), width = getWidth() - padding * 2, height = getHeight() - padding * 2;
            if (previous >= lo && previous <= hi) {
                float y = padding + height * (float) ((hi - previous) / span);
                paint.setColor(BORDER);
                paint.setStrokeWidth(dp(1));
                canvas.drawLine(padding, y, getWidth() - padding, y, paint);
            }
            path.reset();
            boolean open = false;
            for (int i = 0; i < points.length; i++) {
                if (!Double.isFinite(points[i])) { open = false; continue; }
                float x = padding + width * i / (points.length - 1);
                float y = padding + height * (float) ((hi - points[i]) / span);
                if (open) path.lineTo(x, y); else path.moveTo(x, y);
                open = true;
            }
            paint.setColor(BLUE);
            paint.setStrokeWidth(dp(2));
            paint.setStyle(Paint.Style.STROKE);
            canvas.drawPath(path, paint);
            paint.setStyle(Paint.Style.FILL);
        }
    }
}
