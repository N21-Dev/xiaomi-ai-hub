package app.odth.hub;

import android.graphics.Typeface;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.security.SecureRandom;
import java.util.Calendar;
import java.util.ArrayList;

/**
 * 核心页面：AI 对话。占据最突出的视觉位置，其余页签弱化。
 * 空状态给问候 + 建议词，输入区做成悬浮卡片，发送是圆形主色按钮。
 */
final class ChatScreen implements Screen {

    private static final int MAX_WIDTH_DP = 780;

    private final MainActivity host;
    private final Api api;
    private final LinearLayout root;
    private final ScrollView scroll;
    private final LinearLayout messages;
    private final LinearLayout hero;
    private EditText input;
    private final LinearLayout sendButton;
    private String conversationId = freshId();
    private boolean busy;
    /** 每轮自增；回调对不上就丢弃，取消与快速连发都靠它兜住。 */
    private int turnSeq;
    private final ArrayList<String> transcript = new ArrayList<>();

    ChatScreen(MainActivity host, Api api) {
        this.host = host;
        this.api = api;

        root = Ui.column(host);
        root.setBackgroundColor(Ui.BG);

        scroll = new ScrollView(host);
        scroll.setFillViewport(true);
        messages = Ui.column(host);
        int gutter = Ui.dp(host, Theme.gutter(host));
        messages.setPadding(gutter, Ui.dp(host, 20), gutter, Ui.dp(host, 24));

        // 空状态：问候 + 建议词，视觉重心在这里
        hero = Ui.column(host);
        LinearLayout mark = Ui.column(host);
        mark.setGravity(Gravity.CENTER);
        mark.setBackground(Ui.round(Ui.ACCENT_SOFT, 16, host));
        mark.addView(new GlyphView(host, GlyphView.CHAT, Ui.ACCENT),
                new LinearLayout.LayoutParams(Ui.dp(host, 28), Ui.dp(host, 28)));
        hero.addView(mark, new LinearLayout.LayoutParams(Ui.dp(host, 56), Ui.dp(host, 56)));
        hero.addView(Ui.space(host, 24));
        TextView greeting = Ui.text(host, greeting(), 28, Ui.TEXT);
        greeting.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        hero.addView(greeting);
        TextView sub = Ui.text(host, "今天想聊点什么？", 16, Ui.TEXT_2);
        sub.setPadding(0, Ui.dp(host, 10), 0, Ui.dp(host, 28));
        hero.addView(sub);

        LinearLayout chips = Ui.column(host);
        String[] labels = {"设备概况", "室内环境", "最近睡眠", "自由提问"};
        String[] icons = {GlyphView.HOME, GlyphView.SENSOR, GlyphView.HEALTH, GlyphView.CHAT};
        for (int row = 0; row < 2; row++) {
            LinearLayout line = Ui.row(host);
            line.setPadding(0, 0, 0, Ui.dp(host, 10));
            for (int column = 0; column < 2; column++) {
                final int index = row * 2 + column;
                final String[] prompts = {"家里有哪些设备在线？", "室内空气怎么样？", "最近的睡眠记录怎么样？", "你能帮我做什么？"};
                LinearLayout chip = Ui.column(host);
                chip.setPadding(Ui.dp(host, 16), Ui.dp(host, 18), Ui.dp(host, 16), Ui.dp(host, 18));
                chip.setBackground(Ui.stroke(Ui.SURFACE, Ui.OUTLINE, 12, host));
                chip.addView(new GlyphView(host, icons[index], Ui.ACCENT),
                        new LinearLayout.LayoutParams(Ui.dp(host, 22), Ui.dp(host, 22)));
                TextView label = Ui.text(host, labels[index], 14, Ui.TEXT);
                label.setPadding(0, Ui.dp(host, 12), 0, 0);
                chip.addView(label);
                chip.setFocusable(true);
                chip.setContentDescription(labels[index] + "，填写问题");
                Ui.pressable(chip);
                chip.setOnClickListener(view -> {
                    input.setText(prompts[index]);
                    input.setSelection(input.length());
                    input.requestFocus();
                });
                LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0,
                        ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                if (column == 0) params.rightMargin = Ui.dp(host, 10);
                line.addView(chip, params);
            }
            chips.addView(line);
        }
        hero.addView(chips);
        messages.addView(hero);

        scroll.addView(Ui.centered(host, messages, MAX_WIDTH_DP));

        // 输入区：白色浮起卡片，输入框 + 圆形发送
        LinearLayout bar = Ui.row(host);
        bar.setBackgroundColor(Ui.BG);
        bar.setPadding(gutter, Ui.dp(host, 12), gutter, Ui.dp(host, 12));

        LinearLayout field = Ui.row(host);
        field.setBackground(Ui.stroke(Ui.SURFACE, Ui.OUTLINE, 22, host));
        field.setPadding(Ui.dp(host, 16), Ui.dp(host, 4), Ui.dp(host, 6), Ui.dp(host, 4));

        input = new EditText(host);
        input.setHint("向家庭助手提问");
        input.setContentDescription("消息输入框");
        input.setHintTextColor(Ui.TEXT_3);
        input.setTextColor(Ui.TEXT);
        input.setTextSize(16);
        input.setMaxLines(4);
        input.setBackground(null);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        input.setPadding(0, Ui.dp(host, 10), 0, Ui.dp(host, 10));
        field.addView(input, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        sendButton = Ui.column(host);
        sendButton.setGravity(Gravity.CENTER);
        sendButton.setBackground(Ui.round(Ui.ACCENT, 999, host));
        sendButton.setClickable(true);
        sendButton.setContentDescription("发送");
        GlyphView sendIcon = new GlyphView(host, GlyphView.SEND, Ui.ACCENT_TEXT);
        sendButton.addView(sendIcon, new LinearLayout.LayoutParams(
                Ui.dp(host, 19), Ui.dp(host, 19)));
        Ui.pressable(sendButton);
        sendButton.setOnClickListener(view -> submit());
        field.addView(sendButton, new LinearLayout.LayoutParams(Ui.dp(host, 48), Ui.dp(host, 48)));

        bar.addView(field, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        // 宽屏时输入条与消息区同宽同位置，避免一边满宽一边收窄
        root.addView(Ui.centered(host, bar, MAX_WIDTH_DP));
    }

    @Override
    public View view() {
        return root;
    }

    @Override
    public void refresh() {
        if (messages.getChildCount() <= 1) {
            hero.setVisibility(View.VISIBLE);
            Ui.enter(hero, 40);
        }
    }

    void clear() {
        while (messages.getChildCount() > 1) messages.removeViewAt(1);
        hero.setVisibility(View.VISIBLE);
        conversationId = freshId();
        transcript.clear();
        setBusy(false);
        Ui.enter(hero, 0);
    }

    Bundle save() {
        Bundle state = new Bundle();
        state.putString("conversation", conversationId);
        state.putString("draft", input.getText().toString());
        int remaining = 24000;
        ArrayList<String> kept = new ArrayList<>();
        for (int i = transcript.size() - 1; i >= 0 && transcript.get(i).length() <= remaining; i--) {
            kept.add(0, transcript.get(i)); remaining -= transcript.get(i).length();
        }
        state.putStringArrayList("messages", kept);
        return state;
    }

    void restore(Bundle state) {
        if (state == null) return;
        clear();
        conversationId = state.getString("conversation", freshId());
        ArrayList<String> items = state.getStringArrayList("messages");
        if (items != null) for (String item : items) {
            try {
                JSONObject message = new JSONObject(item);
                bubble(message.optString("role"), message.optString("text"), false);
            } catch (Exception ignored) { }
        }
        hero.setVisibility(transcript.isEmpty() ? View.VISIBLE : View.GONE);
        input.setText(state.getString("draft", ""));
        scrollToEnd();
    }

    private void submit() {
        String text = input.getText().toString().trim();
        if (text.isEmpty() || busy) return;
        input.setText("");
        hero.setVisibility(View.GONE);
        bubble("user", text, true);
        final String conversation = conversationId;
        setBusy(true);

        final int seq = ++turnSeq;
        final LinearLayout typing = typingBubble();
        typing.setContentDescription("正在等待回复，点按可取消");
        typing.setOnClickListener(view -> cancelTurn(seq, typing));
        messages.addView(typing);
        scrollToEnd();

        new Thread(() -> {
            Api.Reply reply = api.chat(text, true, conversation);
            host.runOnUiThread(() -> {
                // 已取消或已被新的一轮取代，这一包结果直接丢弃
                if (seq != turnSeq) return;
                if (host.isFinishing() || host.isDestroyed() || !conversation.equals(conversationId)) return;
                messages.removeView(typing);
                setBusy(false);
                if (reply.ok()) {
                    JSONObject payload = reply.json();
                    String answer = payload == null ? "" : payload.optString("answer");
                    bubble("assistant", answer.isEmpty() ? "（没有返回内容）" : answer, true);
                    host.afterAssistantTurn();
                } else if (reply.status == 401) {
                    bubble("assistant", "面板需要登录。到「我的」里登录后就能对话。", true);
                } else {
                    bubble("assistant", "请求失败：" + reply.message(), true);
                }
            });
        }).start();
    }

    /** 取消当前这一轮：作废回调、收起气泡、并通知服务端停掉工具循环。 */
    private void cancelTurn(int seq, View typing) {
        if (seq != turnSeq) return;
        turnSeq++;
        messages.removeView(typing);
        setBusy(false);
        note("已取消这次请求");
        new Thread(() -> api.stopTurn()).start();
    }

    /** 居中的小字提示，用来标"已取消"这类非对话内容。 */
    private void note(String text) {
        TextView view = Ui.meta(host, text);
        view.setGravity(Gravity.CENTER);
        view.setPadding(0, Ui.dp(host, 6), 0, Ui.dp(host, 6));
        messages.addView(view);
        scrollToEnd();
    }

    private void setBusy(boolean value) {
        busy = value;
        sendButton.setEnabled(!value);
        sendButton.animate().alpha(value ? 0.45f : 1f).scaleX(value ? 0.92f : 1f)
                .scaleY(value ? 0.92f : 1f).setDuration(140).start();
    }

    private void bubble(String role, String text, boolean scrollToEnd) {
        boolean mine = "user".equals(role);
        LinearLayout row = Ui.row(host);
        row.setGravity(mine ? Gravity.END : Gravity.START);
        row.setPadding(0, Ui.dp(host, 5), 0, Ui.dp(host, 5));
        try {
            JSONObject entry = new JSONObject(); entry.put("role", role); entry.put("text", text);
            transcript.add(entry.toString());
        } catch (Exception ignored) { }

        TextView bubble = Ui.text(host, text, 15, mine ? Ui.ACCENT_TEXT : Ui.TEXT);
        bubble.setLineSpacing(Ui.dp(host, 4), 1f);
        // 助手回复按 Markdown 渲染；用户自己打的字原样显示，免得一个 * 就被吃掉
        if (!mine) {
            bubble.setText(Markdown.render(text, Ui.TEXT, Ui.TEXT_2, Ui.ACCENT));
        }
        bubble.setBackground(mine
                ? Ui.round(Ui.ACCENT, 18, host)
                : Ui.stroke(Ui.SURFACE, Ui.OUTLINE, 18, host));
        int padH = Ui.dp(host, 15);
        int padV = Ui.dp(host, 11);
        bubble.setPadding(padH, padV, padH, padV);
        int available = Math.min(Theme.contentAreaDp(host), MAX_WIDTH_DP - 2 * Theme.gutter(host));
        bubble.setMaxWidth(Ui.dp(host, Math.max(180, available * 0.9f)));

        row.addView(bubble);
        messages.addView(row);

        // 气泡入场：轻微缩放 + 淡入
        Ui.enter(row, 0);

        if (scrollToEnd) scrollToEnd();
    }

    /** 等待回复时的“正在输入”三点，纯 View 画，不占布局动画开销。 */
    private LinearLayout typingBubble() {
        LinearLayout row = Ui.row(host);
        row.setGravity(Gravity.START);
        row.setPadding(0, Ui.dp(host, 5), 0, Ui.dp(host, 5));

        LinearLayout bubble = Ui.row(host);
        bubble.setBackground(Ui.stroke(Ui.SURFACE, Ui.OUTLINE, 18, host));
        bubble.setPadding(Ui.dp(host, 16), Ui.dp(host, 14), Ui.dp(host, 16), Ui.dp(host, 14));
        for (int i = 0; i < 3; i++) {
            View dot = new View(host);
            dot.setBackground(Ui.round(Ui.TEXT_3, 999, host));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    Ui.dp(host, 6), Ui.dp(host, 6));
            if (i > 0) params.leftMargin = Ui.dp(host, 5);
            bubble.addView(dot, params);
            dot.setAlpha(0.35f);
            dot.animate().alpha(1f).setDuration(520).setStartDelay(i * 130L)
                    .setInterpolator(new android.view.animation.AccelerateDecelerateInterpolator())
                    .withEndAction(() -> dot.animate().alpha(0.35f).setDuration(520).start())
                    .start();
        }
        row.addView(bubble);

        TextView hint = Ui.meta(host, "点按取消");
        hint.setPadding(Ui.dp(host, 18), Ui.dp(host, 4), 0, 0);
        row.addView(hint);
        return row;
    }

    private void scrollToEnd() {
        scroll.post(() -> scroll.fullScroll(View.FOCUS_DOWN));
    }

    private static String greeting() {
        int hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY);
        if (hour < 6) return "还没睡？";
        if (hour < 11) return "早上好";
        if (hour < 14) return "中午好";
        if (hour < 18) return "下午好";
        return "晚上好";
    }

    private static String freshId() {
        byte[] bytes = new byte[12];
        new SecureRandom().nextBytes(bytes);
        StringBuilder out = new StringBuilder("android-");
        for (byte value : bytes) out.append(String.format("%02x", value));
        return out.toString();
    }
}
