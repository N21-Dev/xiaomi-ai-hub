package app.odth.hub;

import android.app.AlertDialog;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** 我的：服务器、账号、模型、关于。宽屏排成两列。 */
final class SettingsScreen implements Screen {

    private final MainActivity host;
    private final Prefs prefs;
    private final Api api;
    private final ScrollView scroll;
    private final LinearLayout list;

    private LinearLayout modelCard;
    private boolean modelLoading;

    // 应用内更新
    private TextView updateButton;
    private TextView updateStatusView;
    private Updater.Latest latest;
    private String updateStatus = "";
    private boolean checking;
    private boolean downloading;
    private int updateProgress;

    SettingsScreen(MainActivity host, Prefs prefs, Api api) {
        this.host = host;
        this.prefs = prefs;
        this.api = api;

        scroll = new ScrollView(host);
        scroll.setBackgroundColor(Ui.BG);
        list = Ui.column(host);
        int gutter = Ui.dp(host, Theme.gutter(host));
        list.setPadding(gutter, Ui.dp(host, 4), gutter, Ui.dp(host, 24));
        scroll.addView(Ui.centered(host, list, 1080));
    }

    @Override
    public View view() {
        return scroll;
    }

    @Override
    public void refresh() {
        list.removeAllViews();
        modelCard = null;
        modelLoading = false;
        updateButton = null;
        updateStatusView = null;

        ServerConfig server = host.server();
        boolean wide = Theme.wide(host);
        int gutter = Ui.dp(host, 12);

        List<View> cards = new ArrayList<>();
        cards.add(serverCard(server));
        cards.add(accountCard());
        modelCard = modelPlaceholder();
        cards.add(modelCard);
        cards.add(appearanceCard());
        cards.add(aboutCard());

        if (wide) {
            // 两列瀑布：左 服务器+账号，右 模型+关于
            LinearLayout columns = Ui.row(host);
            columns.setGravity(Gravity.TOP);
            LinearLayout left = Ui.column(host);
            LinearLayout right = Ui.column(host);
            left.addView(cards.get(0));
            left.addView(cards.get(1));
            right.addView(cards.get(2));
            right.addView(cards.get(3));
            right.addView(cards.get(4));
            LinearLayout.LayoutParams leftParams = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            leftParams.rightMargin = gutter;
            columns.addView(left, leftParams);
            columns.addView(right, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            list.addView(columns);
            Ui.enter(columns, 0);
        } else {
            for (int i = 0; i < cards.size(); i++) {
                list.addView(cards.get(i));
                Ui.stagger(cards.get(i), i);
            }
        }

        loadModel();
    }

    // ------------------------------------------------------------ 卡片

    private View serverCard(ServerConfig server) {
        LinearLayout card = Ui.column(host);
        card.addView(Ui.section(host, "连接"));
        card.addView(Ui.settingRow(host, GlyphView.ROUTER, "服务器", server.panelBase(),
                () -> host.showSetup(server)));
        return card;
    }

    private View accountCard() {
        LinearLayout card = Ui.column(host);

        boolean loggedIn = api.hasSession();
        card.addView(Ui.space(host, 2));
        card.addView(Ui.settingRow(host, GlyphView.ME, "面板账号",
                loggedIn ? "已登录 · 管理登录状态" : "未登录 · 点击登录", () -> {
                    if (!api.hasSession()) {host.promptLogin(); return;}
                    Ui.dialog(host).setTitle("退出登录？").setNegativeButton("取消", null)
                            .setPositiveButton("退出", (dialog, which) -> new Thread(() -> {
                                api.logout();
                                host.runOnUiThread(() -> {
                                    if (host.isFinishing() || host.isDestroyed()) return;
                                    host.onSessionChanged(); refresh();
                                });
                            }).start()).show();
                }));
        return card;
    }

    private LinearLayout modelPlaceholder() {
        LinearLayout card = Ui.column(host);
        card.addView(Ui.section(host, "助手"));
        card.addView(Ui.settingRow(host, GlyphView.CHAT, "当前模型", "读取中…", null));
        return card;
    }

    private View appearanceCard() {
        LinearLayout card = Ui.column(host);
        card.addView(Ui.section(host, "偏好"));
        String[] labels = {"跟随系统", "浅色", "深色"};
        int current = prefs.themeMode();
        card.addView(Ui.settingRow(host, GlyphView.APPEARANCE, "外观", labels[current], () ->
                Ui.dialog(host).setTitle("外观").setSingleChoiceItems(labels, current, (dialog, picked) -> {
                    dialog.dismiss(); prefs.setThemeMode(picked); host.applyTheme();
                }).setNegativeButton("取消", null).show()));
        return card;
    }

    private View aboutCard() {
        LinearLayout card = Ui.column(host);
        card.addView(Ui.section(host, "应用"));
        card.addView(Ui.settingRow(host, GlyphView.DEVICE, "家庭中枢",
                "版本 " + Updater.versionName(host), null));

        updateStatusView = Ui.meta(host, updateStatus);
        updateStatusView.setPadding(0, Ui.dp(host, 6), 0, Ui.dp(host, 10));
        card.addView(updateStatusView);

        updateButton = Ui.textButton(host, "检查更新", Ui.ACCENT);
        updateButton.setOnClickListener(view -> onUpdateClick());
        card.addView(updateButton);

        applyUpdateState();
        return card;
    }

    // ------------------------------------------------------------ 更新

    private void onUpdateClick() {
        if (checking || downloading) return;
        if (latest != null) {
            startUpdate();
            return;
        }
        checkRelease();
    }

    private void checkRelease() {
        checking = true;
        updateStatus = "";
        applyUpdateState();
        new Thread(() -> {
            Updater.Latest found = null;
            String failure = null;
            try {
                found = Updater.check(host.server());
            } catch (Exception error) {
                failure = error.getMessage();
            }
            final Updater.Latest release = found;
            final String error = failure;
            host.runOnUiThread(() -> {
                checking = false;
                if (error != null) {
                    latest = null;
                    updateStatus = "检查失败：" + error;
                } else if (release == null) {
                    latest = null;
                    updateStatus = "服务器上还没有发布安装包";
                } else if (release.versionCode <= Updater.versionCode(host)) {
                    latest = null;
                    updateStatus = "已是最新版本（v" + release.versionName + "）";
                } else {
                    latest = release;
                    updateStatus = "新版本 v" + release.versionName
                            + (release.notes.isEmpty() ? "" : " · " + release.notes);
                }
                applyUpdateState();
            });
        }).start();
    }

    private void startUpdate() {
        if (latest == null) return;
        if (!Updater.canInstall(host)) {
            updateStatus = "请在系统设置里允许本应用安装未知应用，返回后再点一次";
            applyUpdateState();
            Updater.requestInstallPermission(host);
            return;
        }
        downloading = true;
        updateProgress = 0;
        applyUpdateState();
        new Thread(() -> {
            try {
                final java.io.File apk = Updater.download(host, host.server(), latest,
                        percent -> host.runOnUiThread(() -> {
                            updateProgress = percent;
                            applyUpdateState();
                        }));
                host.runOnUiThread(() -> {
                    downloading = false;
                    updateStatus = "下载完成，正在打开系统安装器";
                    applyUpdateState();
                    Updater.install(host, apk);
                });
            } catch (Exception error) {
                host.runOnUiThread(() -> {
                    downloading = false;
                    updateStatus = "更新失败：" + error.getMessage();
                    applyUpdateState();
                });
            }
        }).start();
    }

    private void applyUpdateState() {
        if (updateButton == null || updateStatusView == null) return;
        String label;
        boolean enabled = true;
        if (downloading) {
            label = "下载中 " + updateProgress + "%";
            enabled = false;
        } else if (checking) {
            label = "检查中…";
            enabled = false;
        } else if (latest != null) {
            label = "一键更新到 v" + latest.versionName;
        } else {
            label = "检查更新";
        }
        updateButton.setText(label);
        updateButton.setEnabled(enabled);
        updateButton.setAlpha(enabled ? 1f : 0.5f);
        updateStatusView.setText(updateStatus);
        updateStatusView.setVisibility(updateStatus.isEmpty()
                ? View.GONE : View.VISIBLE);
        updateStatusView.setTextColor(latest != null && !downloading ? Ui.ACCENT : Ui.TEXT_3);
    }

    // ------------------------------------------------------------ 模型

    private void loadModel() {
        if (modelLoading || modelCard == null) return;
        modelLoading = true;
        new Thread(() -> {
            Api.Reply reply = api.models();
            host.runOnUiThread(() -> {
                modelLoading = false;
                renderModel(reply);
            });
        }).start();
    }

    private void renderModel(Api.Reply reply) {
        if (host.isFinishing() || modelCard == null) return;
        int index = list.indexOfChild(modelCard);
        boolean nested = index < 0;
        LinearLayout card = Ui.column(host);
        card.addView(Ui.section(host, "助手"));

        if (!reply.ok()) {
            card.addView(Ui.settingRow(host, GlyphView.CHAT, "当前模型",
                    reply.status == 401 ? "登录后可查看" : "读取失败：" + reply.message(),
                    reply.status == 401 ? host::promptLogin : this::loadModel));
            replaceModelCard(card);
            return;
        }

        JSONObject payload = reply.json();
        JSONObject active = payload == null ? null : payload.optJSONObject("active");
        String providerId = active == null ? "" : active.optString("provider_id");
        String model = active == null ? "" : active.optString("model");

        card.addView(Ui.settingRow(host, GlyphView.CHAT, "当前模型",
                model.isEmpty() ? "未设置" : model, () -> chooseModel(payload)));

        JSONArray fallback = Api.array(payload, "fallback");
        if (fallback.length() > 0) {
            StringBuilder chain = new StringBuilder();
            for (int i = 0; i < fallback.length(); i++) {
                JSONObject item = fallback.optJSONObject(i);
                if (item == null) continue;
                if (chain.length() > 0) chain.append("  →  ");
                chain.append(item.optString("model"));
            }
            TextView line = Ui.meta(host, "备用：" + chain);
            line.setPadding(0, Ui.dp(host, 8), 0, 0);
            card.addView(line);
        }

        replaceModelCard(card);
    }

    private void replaceModelCard(LinearLayout card) {
        LinearLayout parent = (LinearLayout) modelCard.getParent();
        if (parent == null) return;
        int position = parent.indexOfChild(modelCard);
        parent.removeViewAt(position);
        parent.addView(card, position);
        modelCard = card;
    }

    private void chooseModel(JSONObject registry) {
        JSONArray providers = Api.array(registry, "providers");
        List<String> labels = new ArrayList<>();
        List<String[]> targets = new ArrayList<>();
        for (int i = 0; i < providers.length(); i++) {
            JSONObject provider = providers.optJSONObject(i);
            if (provider == null || !provider.optBoolean("enabled", true)) continue;
            JSONArray models = Api.array(provider, "models");
            for (int j = 0; j < models.length(); j++) {
                Object entry = models.opt(j);
                String name = entry instanceof JSONObject
                        ? ((JSONObject) entry).optString("name") : String.valueOf(entry);
                if (name.isEmpty()) continue;
                labels.add(provider.optString("name", provider.optString("id")) + " · " + name);
                targets.add(new String[]{provider.optString("id"), name});
            }
        }
        if (labels.isEmpty()) {
            Toast.makeText(host, "没有可切换的模型", Toast.LENGTH_SHORT).show();
            return;
        }
        int revision = registry.optInt("revision", 0);
        Ui.dialog(host)
                .setTitle("选择模型（" + labels.size() + "）")
                .setItems(labels.toArray(new String[0]), (dialog, which) -> {
                    String[] target = targets.get(which);
                    switchTo(target[0], target[1], revision);
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void switchTo(String providerId, String model, int revision) {
        new Thread(() -> {
            Api.Reply reply = api.activate(providerId, model, revision);
            host.runOnUiThread(() -> {
                if (reply.ok()) {
                    Toast.makeText(host, "已切换到 " + model, Toast.LENGTH_SHORT).show();
                    loadModel();
                } else {
                    Toast.makeText(host, "切换失败：" + reply.message(), Toast.LENGTH_LONG).show();
                }
            });
        }).start();
    }
}
