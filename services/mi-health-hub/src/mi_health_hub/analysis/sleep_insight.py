"""睡眠解读：参考区间、评分、规律性与规则引擎。

数据来自 `sleep_session` / `sleep_stage`。评分与规则完全本地计算，不调用 AI；
AI 只是在规则结论之上再补一段叙述（见 api/app.py 的 /api/sleep/insight）。

参考区间取自常见消费级手环的判定口径（深度睡眠 15-20%、REM 20-25%、
浅睡 55-75%、睡眠效率 85-100%），与用户参考截图一致。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Iterable

CN_TZ = timezone(timedelta(hours=8))

# ---------------------------------------------------------------- 参考区间
# (下限, 上限)，单位百分比。超出即判为偏高 / 偏低。
STAGE_REFERENCE: dict[str, tuple[float, float]] = {
    "deep": (15.0, 20.0),
    "rem": (20.0, 25.0),
    "light": (55.0, 75.0),
}
EFFICIENCY_REFERENCE = (85.0, 100.0)
NORMAL_WAKE_COUNT = (0, 2)

STAGE_CN = {"deep": "深睡", "light": "浅睡", "rem": "快速眼动", "awake": "清醒"}


@dataclass(frozen=True)
class Band:
    """一个指标的判定结果。"""

    key: str
    label: str
    value: float | None
    unit: str
    low: float
    high: float
    verdict: str  # ok / high / low / missing

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "value": self.value,
            "unit": self.unit,
            "low": self.low,
            "high": self.high,
            "verdict": self.verdict,
        }


def _band(key: str, label: str, value: float | None, unit: str,
          ref: tuple[float, float]) -> Band:
    low, high = ref
    if value is None:
        verdict = "missing"
    elif value > high:
        verdict = "high"
    elif value < low:
        verdict = "low"
    else:
        verdict = "ok"
    return Band(key, label, value, unit, low, high, verdict)


def _pct(part: float | None, whole: float | None) -> float | None:
    if not part or not whole or whole <= 0:
        return None
    return round(part / whole * 100, 1)


# ---------------------------------------------------------------- 质量评分
def sleep_score(row: dict[str, Any]) -> dict[str, Any]:
    """0-100 的睡眠评分，以及各分项。数据缺失的分项不计入权重。

    权重：时长 30 / 效率 25 / 分段 25 / 生命体征 20。
    没有分期的记录（has_stage=0）只按时长与效率折算，并在结果里标注。
    """
    parts: list[tuple[str, float, float]] = []  # (名称, 得分 0-100, 权重)

    total = row.get("total_min")
    if total is not None:
        # 7h(420min) 满分；每差 30 分钟扣 10 分，两侧同样处理。
        delta = abs(float(total) - 420.0)
        parts.append(("时长", max(0.0, 100.0 - delta / 3.0), 30.0))

    eff = row.get("efficiency")
    if eff is not None:
        e = float(eff) * (100.0 if float(eff) <= 1.0 else 1.0)
        # 95% 满分，往下线性衰减。
        parts.append(("效率", max(0.0, min(100.0, (e - 60.0) / 35.0 * 100.0)), 25.0))

    if row.get("has_stage"):
        stage_score = 0.0
        stage_weight = 0.0
        for key, ref in STAGE_REFERENCE.items():
            value = _pct(row.get(f"{key}_min"), total)
            if value is None:
                continue
            low, high = ref
            if low <= value <= high:
                s = 100.0
            else:
                gap = (low - value) if value < low else (value - high)
                s = max(0.0, 100.0 - gap * 8.0)  # 每偏离 1 个百分点扣 8 分
            stage_score += s
            stage_weight += 1
        if stage_weight:
            stage_score /= stage_weight * 100.0
            parts.append(("分期", stage_score * 100.0, 25.0))

    vitals_score, vitals_weight = 0.0, 0.0
    min_spo2 = row.get("min_spo2")
    if min_spo2 is not None:
        v = float(min_spo2)
        s = 100.0 if v >= 95 else max(0.0, 100.0 - (95.0 - v) * 12.0)
        vitals_score += s; vitals_weight += 1
    avg_hr = row.get("avg_hr")
    if avg_hr is not None:
        # 睡眠平均心率 40-70 视为理想。
        v = float(avg_hr)
        s = 100.0 if 40 <= v <= 70 else max(0.0, 100.0 - abs(v - (40 if v < 40 else 70)) * 3.0)
        vitals_score += s; vitals_weight += 1
    if vitals_weight:
        parts.append(("生命体征", vitals_score / vitals_weight, 20.0))

    if not parts:
        return {"score": None, "parts": [], "note": "可用数据不足，暂不评分"}

    weight_sum = sum(w for _, _, w in parts)
    score = sum(s * w for _, s, w in parts) / weight_sum
    return {
        "score": round(score),
        "parts": [{"name": n, "score": round(s), "weight": w} for n, s, w in parts],
        "note": "" if row.get("has_stage") else "云端未提供睡眠分期，评分只按时长与效率折算",
    }


def score_verdict(score: int | None) -> str:
    if score is None:
        return "暂不评分"
    if score >= 85:
        return "睡眠质量优秀"
    if score >= 75:
        return "睡眠质量良好"
    if score >= 60:
        return "睡眠质量一般"
    return "睡眠质量偏差"


# ---------------------------------------------------------------- 入睡规律性
def bedtime_regularity(repo: Any, end_day: date_cls, days: int = 7) -> dict[str, Any]:
    """近 N 天的入睡时刻离散程度。

    入睡时刻统一折算到「以 18:00 为 0 点」的分钟数再比较，
    这样 23:30 与 00:20 在数轴上相邻，不会被当成相差 23 小时。
    """
    start = end_day - timedelta(days=days - 1)
    rows = repo.conn.execute(
        "SELECT date, start_ts FROM sleep_session "
        "WHERE date BETWEEN ? AND ? AND quality_flag = 'ok' AND is_nap = 0 "
        "ORDER BY date",
        (start.isoformat(), end_day.isoformat()),
    ).fetchall()

    points: list[dict[str, Any]] = []
    for row in rows:
        ts = row["start_ts"]
        if ts is None:
            continue
        local = datetime.fromtimestamp(int(ts), CN_TZ)
        # 以当日 18:00 为基准，23:30 → 330 分，00:20 → 380 分。
        minutes = local.hour * 60 + local.minute - 18 * 60
        if minutes < 0:
            minutes += 24 * 60
        points.append({"date": row["date"], "minutes": minutes,
                       "clock": f"{local.hour:02d}:{local.minute:02d}"})

    if not points:
        return {"available": False, "days": [], "average_minutes": None,
                "average_clock": None, "spread_minutes": None, "verdict": "missing"}

    values = [p["minutes"] for p in points]
    avg = sum(values) / len(values)
    latest = points[-1]["minutes"]
    delta = latest - avg

    def back_to_clock(m: float) -> str:
        total = (18 * 60 + int(round(m))) % (24 * 60)
        return f"{total // 60:02d}:{total % 60:02d}"

    spread = max(values) - min(values)
    if spread <= 30:
        verdict = "ok"
    elif spread <= 60:
        verdict = "warn"
    else:
        verdict = "bad"

    return {
        "available": True,
        "days": points,
        "average_minutes": round(avg, 1),
        "average_clock": back_to_clock(avg),
        "spread_minutes": spread,
        "latest_delta_minutes": round(delta, 1),
        "verdict": verdict,
    }


# ---------------------------------------------------------------- 规则引擎
# 每条规则：(触发条件, 标题, 说明, 建议)。文案参照用户提供的参考截图口径。
def _rule_deep(b: Band, total: float | None) -> dict[str, str] | None:
    if b.verdict == "low":
        return {
            "key": "deep_low",
            "title": "深睡比例偏低",
            "detail": "深度睡眠减少可能会让浅睡眠时间增加，影响身体和大脑的恢复与修复过程。",
            "advice": "过度兴奋、焦虑、精神紧张、抑郁等情绪都可能导致浅睡增加、深睡不足。一般随着这些情绪反应的缓解，睡眠质量可以得到改善。",
            "severity": "warn",
        }
    if b.verdict == "high":
        return {
            "key": "deep_high",
            "title": "深睡比例偏高",
            "detail": f"深睡占比 {b.value}%，高于参考上限 {b.high}%。",
            "advice": "深睡偏高通常不是问题，但若伴随白天困倦、睡眠时间过长，建议留意作息是否紊乱。",
            "severity": "note",
        }
    return None


def _rule_rem(b: Band) -> dict[str, str] | None:
    if b.verdict == "high":
        return {
            "key": "rem_high",
            "title": "快速眼动比例偏高",
            "detail": "REM 睡眠异常可能导致睡眠行为障碍，这些障碍会在睡眠期间产生异常的行为，可能会导致不良后果。",
            "advice": "越到后半夜的睡眠周期中快速眼动睡眠时间越长。如果觉得自己多梦，建议调整作息时间，早睡早起。",
            "severity": "warn",
        }
    if b.verdict == "low":
        return {
            "key": "rem_low",
            "title": "快速眼动比例偏低",
            "detail": f"REM 占比 {b.value}%，低于参考下限 {b.low}%。",
            "advice": "REM 偏少常见于总睡眠时间不足或饮酒后入睡。保证 7 小时以上睡眠、睡前避免酒精。",
            "severity": "note",
        }
    return None


def _rule_light(b: Band) -> dict[str, str] | None:
    if b.verdict == "low":
        return {
            "key": "light_low",
            "title": "浅睡比例偏低",
            "detail": f"浅睡占比 {b.value}%，低于参考下限 {b.low}%。",
            "advice": "如果深睡与快速眼动占比同时偏高，浅睡被压缩属正常分配，无需特别处理。",
            "severity": "note",
        }
    if b.verdict == "high":
        return {
            "key": "light_high",
            "title": "浅睡比例偏高",
            "detail": "浅睡占比过高通常意味着睡眠较浅、易被唤醒。",
            "advice": "检查卧室噪音与光线，睡前一小时减少屏幕使用，保持固定作息。",
            "severity": "warn",
        }
    return None


def _rule_efficiency(b: Band) -> dict[str, str] | None:
    if b.verdict == "low":
        return {
            "key": "efficiency_low",
            "title": "睡眠效率偏低",
            "detail": f"睡眠效率 {b.value}%，低于合理下限 {b.low}%。卧床时间中醒着的时间偏多。",
            "advice": "减少卧床清醒时间：躺下 20 分钟睡不着就起身做点放松的事，有困意再回床。",
            "severity": "warn",
        }
    return None


def build_insight(session: dict[str, Any], stages_pct: dict[str, float | None],
                  efficiency: float | None, regularity: dict[str, Any]) -> dict[str, Any]:
    """把一次睡眠会话翻译成「综合评价 + 逐项解读」。

    `stages_pct` 是 deep/light/rem/awake 占总睡眠的百分比。
    """
    total = session.get("total_min")
    bands: list[Band] = []
    for key in ("deep", "light", "rem"):
        bands.append(_band(key, STAGE_CN[key], stages_pct.get(key), "%",
                           STAGE_REFERENCE[key]))
    bands.append(_band("efficiency", "睡眠效率", efficiency, "%", EFFICIENCY_REFERENCE))

    items: list[dict[str, str]] = []
    for b in bands:
        if b.key == "deep":
            r = _rule_deep(b, total)
        elif b.key == "rem":
            r = _rule_rem(b)
        elif b.key == "light":
            r = _rule_light(b)
        else:
            r = _rule_efficiency(b)
        if r:
            items.append(r)

    wake_cnt = session.get("awake_cnt")
    if wake_cnt is not None and int(wake_cnt) > NORMAL_WAKE_COUNT[1]:
        items.append({
            "key": "awake_high",
            "title": "夜醒次数偏多",
            "detail": f"夜间觉醒 {int(wake_cnt)} 次，多于参考的 {NORMAL_WAKE_COUNT[0]}-{NORMAL_WAKE_COUNT[1]} 次。",
            "advice": "频繁夜醒常见于环境干扰或睡前饮水过多。保持卧室安静、温度 18-22℃。",
            "severity": "warn",
        })

    if regularity.get("available") and regularity.get("verdict") == "bad":
        items.append({
            "key": "bedtime_irregular",
            "title": "入睡时间不规律",
            "detail": f"近 {len(regularity.get('days') or [])} 天入睡时刻跨度 {int(regularity.get('spread_minutes') or 0)} 分钟。",
            "advice": "固定作息是改善睡眠最有效的手段之一。建议每天同一时间上床，周末也不要差太多。",
            "severity": "warn",
        })

    score = sleep_score(session)
    head = score_verdict(score["score"])

    if not items:
        summary = f"昨晚{head}，各阶段比例都在参考区间内，没有需要特别留意的地方。"
    else:
        bad = [i["title"] for i in items if i["severity"] == "warn"]
        notes = [i["title"] for i in items if i["severity"] == "note"]
        pieces = [f"昨晚{head}。"]
        if bad:
            pieces.append(f"需要留意：{'、'.join(bad)}。")
        if notes:
            pieces.append(f"另有 {'、'.join(notes)}，仅供参考。")
        summary = "".join(pieces)

    return {
        "score": score,
        "verdict": head,
        "summary": summary,
        "bands": [b.as_dict() for b in bands],
        "items": items,
        "regularity": regularity,
    }
