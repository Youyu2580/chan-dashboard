#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三层速览页面：道氏(日线) + 缠论(30min笔中枢) + 斐波那契 + 动作。
由 chan 看板 daily workflow 在 update.py 之后调用，生成 site/three-layer.html。
数据源：腾讯 ifzq 日线/30min。
"""
import json
import os
import re
import sys
import time
import traceback
from html import escape as html_escape
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
OUT = BASE / "site"
CHAN = BASE
sys.path.insert(0, str(CHAN))
from chan_core import merge_inclusion, find_fx, build_bi, build_zs, macd, area_hist  # noqa: E402
import update as U  # noqa: E402  2026-12-08：与 index.html 共用取数，保证两页 30min 中枢同源

import urllib.request
import ssl

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

TZ = timezone(timedelta(hours=8))

INDICES = [
    ("sh000001", "上证指数"),
    ("sh000300", "沪深300"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
]

# 2026-12-17：网页展示行序固定为 上证 → 创业板 → 科创50 → 沪深300；
# 强弱排序（2026-12-27 起 = 5日涨跌由强到弱）在重排之前先算好。
DISPLAY_ORDER = ["sh000001", "sz399006", "sh000688", "sh000300"]

FIB_RATIOS = (0.382, 0.5, 0.618, 0.809)
FIB_WINDOWS = (160, 320)   # 近 20 日；不够再放宽到近 40 日
FIB_MIN_BARS = 8           # 至少跨 8 根 30min K（约 1 个交易日）
FIB_MIN_PCT = 1.0          # 摆幅至少 1%


def fetch(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=40, context=CTX).read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 + i * 2)
    raise last


def get_daily(sym, n=180):
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,{n},qfq"
    d = json.loads(fetch(url))["data"][sym]
    rows = d.get("day") or d.get("qfqday")
    return pd.DataFrame([{
        "date": r[0], "open": float(r[1]), "close": float(r[2]),
        "high": float(r[3]), "low": float(r[4]), "volume": float(r[5]),
    } for r in rows])


def get_m30(sym, n=500):
    url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={sym},m30,,,{n}"
    rows = json.loads(fetch(url))["data"][sym]["m30"]
    return pd.DataFrame([{
        "date": r[0], "open": float(r[1]), "close": float(r[2]),
        "high": float(r[3]), "low": float(r[4]), "volume": float(r[5]),
    } for r in rows])


def chan(df):
    m = merge_inclusion(df)
    fx = find_fx(m)
    # 2026-12-16：和主引擎同口径，把分型端点落到真正极值那根 K 线，
    # 否则面积/日期起点会取到合并 K 线的第一根，与主看板的 30min 面积对不上。
    bars = [{"date": r["date"], "h": float(r["high"]), "l": float(r["low"])}
            for _, r in df.iterrows()]
    fx = U.attach_extreme(bars, m, fx)
    bis = build_bi(fx)
    closed = [b for b in bis if not b.get("_open")]
    zs = build_zs(bis)
    dif, dea, hist = macd(df["close"].values)
    return m, fx, bis, closed, zs, dif, dea, hist


def idx_of(df, d):
    hit = df.index[df["date"] == d].tolist()
    return hit[0] if hit else None


def arrows(vals, fmt="{:.2f}"):
    return "→".join(fmt.format(v) for v in vals)


def daily_phase(df):
    m, fx, bis, closed, zs, dif, dea, hist = chan(df)
    ups = [b for b in closed if b["dir"] == "up"]
    dns = [b for b in closed if b["dir"] == "down"]
    last_open = bis[-1] if bis and bis[-1].get("_open") else None
    open_dir = None
    if last_open:
        _last = float(df["close"].iloc[-1])
        if last_open["s"]["price"] < _last:
            open_dir = "up"
        elif last_open["s"]["price"] > _last:
            open_dir = "down"

    if open_dir == "up":
        a = idx_of(df, last_open["s"]["date"])
        latest_up_high = float(df.loc[a:, "high"].max()) if a is not None else None
        prev_up = ups[-1]["e"]["price"] if ups else None
        latest_dn_low = dns[-1]["e"]["price"] if dns else None
        prev_dn = dns[-2]["e"]["price"] if len(dns) >= 2 else None
    elif open_dir == "down":
        a = idx_of(df, last_open["s"]["date"])
        latest_dn_low = float(df.loc[a:, "low"].min()) if a is not None else None
        prev_dn = dns[-1]["e"]["price"] if dns else None
        latest_up_high = ups[-1]["e"]["price"] if ups else None
        prev_up = ups[-2]["e"]["price"] if len(ups) >= 2 else None
    else:
        latest_up_high = ups[-1]["e"]["price"] if ups else None
        prev_up = ups[-2]["e"]["price"] if len(ups) >= 2 else None
        latest_dn_low = dns[-1]["e"]["price"] if dns else None
        prev_dn = dns[-2]["e"]["price"] if len(dns) >= 2 else None

    hh = latest_up_high is not None and prev_up is not None and latest_up_high > prev_up
    hl = latest_dn_low is not None and prev_dn is not None and latest_dn_low > prev_dn
    if hh and hl:
        phase = "高低点抬高"
    elif (not hh) and (not hl):
        phase = "双下移"
    else:
        phase = "高低点背离"

    up_highs = [b["e"]["price"] for b in ups[-3:]]
    if open_dir == "up" and latest_up_high is not None:
        up_highs.append(latest_up_high)
    down_lows = [b["e"]["price"] for b in dns[-3:]]
    if open_dir == "down" and latest_dn_low is not None:
        down_lows.append(latest_dn_low)

    return {
        "phase": phase,
        "up_highs": up_highs[-4:],
        "down_lows": down_lows[-4:],
        "zs": zs,
    }


def m30_info(df, bars=None):
    m, fx, bis, closed, zs, dif, dea, hist = chan(df)
    last_open = bis[-1] if bis and bis[-1].get("_open") else None
    open_dir = None
    if last_open:
        _last = float(df["close"].iloc[-1])
        if last_open["s"]["price"] < _last:
            open_dir = "up"
        elif last_open["s"]["price"] > _last:
            open_dir = "down"
    dns = [b for b in closed if b["dir"] == "down"]
    last_dn = dns[-1] if dns else None

    # 2026-12-27：动能必须用主引擎的 legs()（末端笔延伸到新低、可合成未闭合段），
    # 不能只拿最后一个已闭合下笔。创业板 12-25 当前下笔 2259.64→2189.33 已创新低，
    # 旧版却拿 2383.01→2222.10 比较，把动能减弱写成了动能增强。
    if bars is None:
        bars = [{"date": r["date"], "o": r["open"], "c": r["close"],
                 "h": r["high"], "l": r["low"], "v": r["volume"]}
                for _, r in df.iterrows()]
    lv = U.analyze(bars, "", mode="range")
    ls = U.leg_state(lv, "down") if lv.get("bis") else None
    segs = U.legs(lv, "down") if lv.get("bis") else []
    mom_bi, mom_prev_bi = "", ""
    if len(segs) >= 2:
        a, b = segs[-2], segs[-1]
        mom_prev_bi = f'{a["sp"]:.2f}→{a["ext"]:.2f}'
        mom_bi = f'{b["sp"]:.2f}→{b["ext"]:.2f}'

    if not ls or not ls.get("new_extreme"):
        momentum = "无底背驰" if ls else "未知"
    elif not ls["area_valid"]:
        # 同号柱 <3 根时面积不可比。旧版把它和“比过了但没有背驰”一起写成
        # “无底背驰”，把样本不足说成了否定结论。
        momentum = "样本不足"
    elif ls["area_shrink"] and ls["dif_shrink"]:
        momentum = "动能减弱"
    elif (not ls["area_shrink"]) and (not ls["dif_shrink"]):
        momentum = "动能增强"
    else:
        momentum = "动能混合"

    return {
        "zs": zs[-1] if zs else None,
        "zs_all": zs,
        "last_open": last_open,
        "open_dir": open_dir,
        "price": float(df["close"].iloc[-1]),
        "last_dn": last_dn,
        "mom_bi": mom_bi,
        "mom_prev_bi": mom_prev_bi,
        "area": ls["area_last"] if ls else None,
        "area_prev": ls["area_prev"] if ls else None,
        "area_n": ls["area_last_n"] if ls else 0,
        "area_prev_n": ls["area_prev_n"] if ls else 0,
        "area_valid": bool(ls["area_valid"]) if ls else False,
        "new_extreme": bool(ls["new_extreme"]) if ls else False,
        "mom_ongoing": bool(ls["ongoing"]) if ls else False,
        "dif_end": ls["dif_last"] if ls else None,
        "dif_prev": ls["dif_prev"] if ls else None,
        "momentum": momentum,
    }


def swing_fib(df):
    """最近一段有效的 30min 低→高摆动；没有合格摆动则返回 None。

    2026-12-27：旧版只看 160 根的 argmin→argmax，摆幅 >0.5% 就停；
    创业板 12-25 抓到同一根 K 线的低/高（2189.33→2203.46），科创50 只隔 2 根。
    现在要求至少 8 根 K、摆幅 ≥1%，不够再放宽到 320 根；仍不合格就不硬造 fib 位。
    """
    for n in FIB_WINDOWS:
        w = df.tail(n).reset_index(drop=True)
        imin = int(w["low"].idxmin())
        after = w.loc[imin:]
        imax = int(after["high"].idxmax())
        lo = float(w.loc[imin, "low"])
        hi = float(w.loc[imax, "high"])
        bars = imax - imin + 1
        if lo <= 0 or bars < FIB_MIN_BARS or (hi / lo - 1) * 100 < FIB_MIN_PCT:
            continue
        return {
            "low": lo,
            "high": hi,
            "bars": bars,
            "window": n,
            "start": str(w.loc[imin, "date"])[:16],
            "end": str(w.loc[imax, "date"])[:16],
            "levels": {r: round(hi - (hi - lo) * r, 2) for r in FIB_RATIOS},
        }
    return None


def bars_df(bars):
    return pd.DataFrame([{"date": b["date"], "open": b["o"], "close": b["c"],
                          "high": b["h"], "low": b["l"], "volume": b.get("v", 0)} for b in bars])


def compute(sym, name):
    # 2026-12-08：原来这里用腾讯 320 根 30min，index.html 用新浪 1800 根，起点不同
    # →笔的贪心滚动相位不同→创业板 11-17~11-30 的中枢两边不一致
    # （2263.74~2329.91 vs 2222.77~2248.30）。两页必须同源同窗口。
    dbars = U.get_daily(sym)
    b30 = U.get_30m(sym)
    if len(dbars) < 200 or len(b30) < 200:
        raise RuntimeError("data too short %s daily=%d m30=%d" % (sym, len(dbars), len(b30)))
    # 2026-12-27：原来只比较各指数日线日期，30min 数据落后或最后一根没走完也照发。
    # 这里要求 30min 最后日期=日线日期，且最后一根是 15:00 收盘 K。
    m30_last = str(b30[-1]["date"])
    if m30_last[:10] != str(dbars[-1]["date"])[:10]:
        raise RuntimeError("30min date %s != daily %s (%s)" % (m30_last[:10], str(dbars[-1]["date"])[:10], sym))
    if m30_last[11:16] != "15:00":
        raise RuntimeError("30min not closed at 15:00: %s (%s)" % (m30_last, sym))
    df = bars_df(dbars)
    df30 = bars_df(b30)
    last = df.iloc[-1]
    c = df["close"].values
    ma = {n: float(pd.Series(c).rolling(n).mean().iloc[-1]) for n in (5, 10, 20, 60)}
    chg5 = (c[-1] / c[-6] - 1) * 100 if len(c) > 6 else 0.0
    volr = float(df["volume"].iloc[-1] / df["volume"].iloc[-6:-1].mean()) if len(df) > 6 else 1.0

    dp = daily_phase(df)
    mi = m30_info(df30, b30)
    fib = swing_fib(df30)
    price = float(c[-1])
    # 2026-12-16：首屏结论需要日线中枢位置，别再写死“日线中枢内”。
    # 日线中枢必须用主引擎 analyze(mode=endpoint, max_bi=9)，不能沿用 chan_core
    # 的 range 口径——上证的日线上沿会从 3701.59 变成 3679.27。
    lv_d = U.analyze(dbars, sym, mode="endpoint", max_bi=9)
    dz = lv_d["zs"][-1] if lv_d["zs"] else None
    if dz and price > dz["zg"]:
        daily_pos = "上方"
    elif dz and price < dz["zd"]:
        daily_pos = "下方"
    else:
        daily_pos = "内"

    z = mi["zs"]
    if z:
        zd, zg = float(z["zd"]), float(z["zg"])
        if price > zg:
            pos = "上沿上方"
        elif price < zd:
            pos = "下沿下方"
        else:
            pos = "中枢内"
    else:
        zd = zg = price
        pos = "无中枢"

    # 2026-12-08：现价下方最近的 30min 中枢。决策列必须回答「跌破 X 看哪个中枢」，
    # 只给斐波那契位不够——中枢才是缠论的结构参照。按时间倒序取第一个，
    # 不能按上沿高低取（科创50 半年前老中枢 1302.77 比近期 1277.34 高，但已失效）。
    zsv = mi.get("zs_all") or []
    below = [x for x in reversed(zsv) if float(x["zg"]) < price
             and (round(float(x["zd"]), 2), round(float(x["zg"]), 2)) != (round(zd, 2), round(zg, 2))]
    dlow = below[0] if below else None
    if dlow is None:
        # 2026-12-27：跌破当前中枢后可能已跌进更早的中枢内部（上证 12-23/24：
        # 3565.59~3585.22）。旧条件只找 zg<price 的，匹配不到就显示“—”。
        # 与主看板 _zone_containing 同口径：按时间倒序找包含现价的中枢。
        for x in reversed(zsv):
            if ((round(float(x["zd"]), 2), round(float(x["zg"]), 2))
                    != (round(zd, 2), round(zg, 2))
                    and float(x["zd"]) <= price <= float(x["zg"])):
                dlow = x
                break
    down = None
    if dlow:
        down = {"zd": round(float(dlow["zd"]), 2), "zg": round(float(dlow["zg"]), 2),
                "start": str(dlow["start"])[:10], "end": str(dlow["end"])[:10],
                "in": bool(float(dlow["zd"]) <= price <= float(dlow["zg"]))}
        i0 = zsv.index(dlow)
        prevs = [x for x in reversed(zsv[:i0]) if float(x["zg"]) < float(dlow["zd"])]
        if prevs:
            n2 = prevs[0]
            down["next"] = "30min 中枢 %.2f~%.2f" % (n2["zd"], n2["zg"])

    # 2026-12-09：本波低点取最近 5 个交易日（40 根 30min）。tail(8) 只覆盖当日，
    # 12-07 的 3578.00 会被漏掉、页面只报 12-08 的 3583.17——用户按 3583 核对会少看 5 点，
    # 且「跌破 3583」与「跌破 3578」是两个完全不同的位置。
    last_low = float(df30["low"].tail(40).min())
    last_high = float(df30["high"].tail(8).max())
    fib_levels = fib["levels"] if fib else {}
    f382 = fib_levels.get(0.382)

    # 关键位与动作
    current_bi = ""
    if mi["last_open"] and mi["open_dir"]:
        _d = "上" if mi["open_dir"] == "up" else "下"
        current_bi = f'{_d} {mi["last_open"]["s"]["price"]:.2f}→{price:.2f}'
    elif mi["last_dn"]:
        current_bi = f'{mi["last_dn"]["dir"]} {mi["last_dn"]["s"]["price"]:.2f}→{mi["last_dn"]["e"]["price"]:.2f}'

    fib_items = sorted(fib_levels.items())  # ratio ascending -> price descending

    def next_below(x):
        # 2026-12-08：旧版只有一个位时返回重复值，页面出现「3924/3924」「2232/2232」。
        vals = {round(v, 2) for _, v in fib_items if v < x}
        # 2026-12-27：原来的四个 fib 位只到 0.809，跌破后常写“看 —”；
        # 摆动低点（1.0 位）本身就是最后一条 fib 支撑，放进 next_below 的候选。
        if fib and fib["low"] < x:
            vals.add(round(fib["low"], 2))
        vals = sorted(vals, reverse=True)
        if len(vals) >= 2:
            return vals[0], vals[1]
        if len(vals) == 1:
            return vals[0], None
        return None, None

    def fib_txt(n1, n2):
        if n1 is None:
            return "—"
        return f"{n1:.2f}/{n2:.2f}" if n2 is not None else f"{n1:.2f}"

    repair_txt = f"；站上 {f382:.2f} 才算修复" if f382 is not None else ""

    if pos == "下沿下方":
        key = last_low
        n1, n2 = next_below(last_low)
        if down:
            # 2026-12-08：判断「现价在内」必须用 price，不能用 last_low——上证现价 3600.62
            # 在上方，只有最近低点 3578 探进过中枢，旧写法会误报"现价已进下方中枢"。
            in_zone = down["zd"] <= price <= down["zg"]
            low_in = down["zd"] <= last_low <= down["zg"]
            if in_zone:
                action = (f"{zd:.2f} 下方不追；现价已回更早中枢 {down['zd']:.2f}~{down['zg']:.2f} 内，"
                          f"跌破 {last_low:.2f} 看下沿 {down['zd']:.2f}")
                key_label = f"下中枢 {down['zd']:.0f}~{down['zg']:.0f}（现价在内）"
            elif low_in:
                action = (f"{zd:.2f} 下方不追；本波低点 {last_low:.2f} 已探进下方中枢 "
                          f"{down['zd']:.2f}~{down['zg']:.2f}，跌破 {last_low:.2f} 看下沿 {down['zd']:.2f}")
                key_label = f"下方中枢 {down['zd']:.0f}~{down['zg']:.0f}（低点已探入）"
            else:
                action = (f"{zd:.2f} 下方不追；跌破 {last_low:.2f} 先看下方中枢 "
                          f"{down['zd']:.2f}~{down['zg']:.2f}（上沿 {down['zg']:.2f}、下沿 {down['zd']:.2f}）")
                key_label = f"跌破看下方中枢 {down['zd']:.0f}~{down['zg']:.0f}"
        elif abs(price - zd) / zd < 0.005:
            action = f"{last_low:.2f} 是生死线；收回 {zd:.2f} 可低吸，跌破看 {fib_txt(n1, n2)}"
            key_label = "生死线；收回中枢下沿可低吸"
        else:
            action = f"{zd:.2f} 下方不追；跌破 {last_low:.2f} 看 {fib_txt(n1, n2)}"
            key_label = f"跌破看 {fib_txt(n1, n2)}"
    elif pos == "上沿上方":
        key = zg
        n1, n2 = next_below(zg)
        if down:
            action = (f"{zg:.2f} 上方算强；跌破 {zg:.2f} 进下方中枢 "
                      f"{down['zd']:.2f}~{down['zg']:.2f}{repair_txt}")
            key_label = f"中枢上沿，跌破进 {down['zd']:.0f}~{down['zg']:.0f}"
        else:
            action = f"{zg:.2f} 上方算强；跌破 {zg:.2f} 看 {fib_txt(n1, n2)}{repair_txt}"
            key_label = f"中枢上沿，跌破看 {fib_txt(n1, n2)}"
    else:
        if abs(last_low - zd) / zd < 0.01:
            key = last_low
            key_label = "本波低点（贴中枢下沿）"
        else:
            key = zd
            key_label = "中枢下沿"
        if down:
            action = (f"中枢 {zd:.2f}-{zg:.2f} 内，等突破/跌破；跌破 {zd:.2f} 看下方中枢 "
                      f"{down['zd']:.2f}~{down['zg']:.2f}")
        else:
            action = f"中枢 {zd:.2f}-{zg:.2f} 内，等突破/跌破"

    # 2026-12-09：动作与关键位全部是 30min 口径（中枢/下笔/斐波那契摆动都是 30min），
    # 统一加级别前缀，避免读者把动作当成日线级别的结论。
    action = "30min · " + action
    key_label = "30min · " + key_label

    return {
        "name": name,
        "code": sym,
        "close": round(price, 2),
        "chg5": round(chg5, 2),
        "volr": round(volr, 2),
        "ma20": round(ma[20], 2),
        "ma60": round(ma[60], 2),
        "phase": dp["phase"],
        "daily_pos": daily_pos,
        "daily_zs": ({"zd": round(float(dz["zd"]), 2), "zg": round(float(dz["zg"]), 2)}
                     if dz else None),
        "up_highs": [round(x, 2) for x in dp["up_highs"]],
        "down_lows": [round(x, 2) for x in dp["down_lows"]],
        "zs_zd": round(zd, 2),
        "zs_zg": round(zg, 2),
        "zs_pos": pos,
        "down": down,
        "last_bi": (f'{mi["last_dn"]["s"]["price"]:.2f}→{mi["last_dn"]["e"]["price"]:.2f}'
                    if mi["last_dn"] else ""),
        "mom_bi": mi["mom_bi"],
        "mom_prev_bi": mi["mom_prev_bi"],
        "mom_ongoing": mi["mom_ongoing"],
        "current_bi": current_bi,
        "area": round(mi["area"], 1) if mi["area"] is not None else None,
        "area_prev": mi["area_prev"],
        "area_n": mi["area_n"],
        "area_prev_n": mi["area_prev_n"],
        "area_valid": mi["area_valid"],
        "new_extreme": mi["new_extreme"],
        "dif": round(mi["dif_end"], 3) if mi["dif_end"] is not None else None,
        "dif_prev": mi["dif_prev"],
        "momentum": mi["momentum"],
        "swing_low": round(fib["low"], 2) if fib else None,
        "swing_high": round(fib["high"], 2) if fib else None,
        "swing_bars": fib["bars"] if fib else 0,
        "swing_start": fib["start"] if fib else "",
        "swing_end": fib["end"] if fib else "",
        "fib": {f"{k:.3f}": v for k, v in fib["levels"].items()} if fib else {},
        "last_low": round(last_low, 2),
        "last_high": round(last_high, 2),
        "action": action,
        "key": round(key, 2),
        "key_label": key_label,
        "data_date": str(last["date"]),
        "m30_last": m30_last[:16],
    }


def rank(indices):
    """强弱=五日涨跌由强到弱。

    2026-12-27：旧版按 (道氏相位, 30min 位置, 动能) 的字典序排“相对强弱”，
    结果 12-25 把 5 日 -8.13%、离 MA20 -7.88% 的科创50 称最强，把 5 日 -1.71%
    的上证称最弱——与 5 日涨跌/MA20 距离完全倒序。结构相位不能冒充相对强弱。
    """
    return sorted(indices, key=lambda it: it["chg5"], reverse=True)


def build(data):
    data_date = data["indices"][0]["data_date"]
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    is_today = data_date == today
    data["data_date"] = data_date
    data["is_today"] = is_today
    data["generated_at"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")

    rk = rank(data["indices"])
    names = [x["name"] for x in rk]
    data["rank"] = names
    rank_txt = " > ".join(f"{x['name']} {x['chg5']:+.2f}%" for x in rk)
    # 2026-12-17：展示顺序固定；先用原始输入算 rank，再重排，避免平手时强弱顺序跟着变。
    order = {code: i for i, code in enumerate(DISPLAY_ORDER)}
    data["indices"].sort(key=lambda it: order.get(it["code"], 99))
    # 2026-12-16：首屏结论/环境全部由当日数据生成，不再写死。
    # 旧文案把“日线中枢内震荡”套给四个指数，创业板已在日线中枢下方时就是错的。
    pos_cn = {"上方": "中枢上方", "下方": "中枢下方", "内": "中枢内"}
    if all(it.get("daily_pos") == "内" for it in data["indices"]):
        dline = "日线四指数都在中枢内（不是趋势）"
    else:
        dline = "日线：" + "、".join(
            f"{it['name']}{pos_cn.get(it.get('daily_pos'), '')}" for it in data["indices"])
    mline = "30min：" + "、".join(
        f"{it['name']}{it.get('zs_pos')}" for it in data["indices"])
    if any(it.get("zs_pos") == "中枢内" for it in data["indices"]):
        mline += "；等中枢上沿收盘确认"
    below60 = [it["name"] for it in data["indices"] if it["close"] < it["ma60"]]
    defend = "防守、不追" if len(below60) == len(data["indices"]) else "按支撑/压力执行"
    data["conclusion"] = (
        f"级别分开看。{dline}；{mline}。"
        f"5日涨跌（强→弱）：{rank_txt}。"
        f"{defend}，下一交易日只盯四个数（30min 口径）。"
    )
    data["key_levels"] = [{
        "name": it["name"], "code": it["code"], "key": it["key"], "label": it["key_label"]
    } for it in data["indices"]]

    vols = [it["volr"] for it in data["indices"]]
    vol_txt = (f"量能未放大（volr {min(vols):.2f}-{max(vols):.2f}）"
               if max(vols) < 1.0 else f"量能：volr {min(vols):.2f}-{max(vols):.2f}")
    if len(below60) == len(data["indices"]):
        ma_txt = "四指数都在 MA60 下方"
    elif below60:
        above = [it["name"] for it in data["indices"] if it["close"] >= it["ma60"]]
        ma_txt = "站上 MA60：" + "、".join(above)
    else:
        ma_txt = "四指数都在 MA60 上方"
    raises = [it["name"] for it in data["indices"] if it["phase"] == "高低点抬高"]
    if len(raises) == 1:
        raise_txt = f"{raises[0]} 是唯一日线高低点抬高的"
    elif raises:
        raise_txt = "日线高低点抬高：" + "、".join(raises)
    else:
        raise_txt = "日线没有高低点抬高的"
    data["env"] = f"{vol_txt}；{ma_txt}；{raise_txt}。"
    return data


def cls_phase(p):
    return "strong" if p == "高低点抬高" else "weak" if p == "双下移" else "mixed"


def cls_pos(p):
    return "strong" if p == "上沿上方" else "weak" if p == "下沿下方" else "mixed"


def cls_mom(m):
    return "strong" if m == "动能减弱" else "weak" if m == "动能增强" else "mixed"


CSS = """
:root{--bg:#0b0f14;--card:#121821;--line:#1f2a37;--text:#e6edf3;--muted:#8b98a5;--red:#f5222d;--green:#00a870;--amber:#d89614}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:24px 18px 40px}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
h1{font-size:20px;margin:0;font-weight:650}
.sub{font-size:12px;color:var(--muted);font-weight:400;margin-left:6px}
.meta{font-size:12px;color:var(--muted);margin-top:4px}
.badge{font-size:12px;padding:4px 10px;border-radius:999px;border:1px solid var(--line);white-space:nowrap}
.badge.today{color:var(--red);border-color:rgba(245,34,45,.4);background:rgba(245,34,45,.08)}
.badge.stale{color:var(--amber);border-color:rgba(216,150,20,.4);background:rgba(216,150,20,.08)}
.hdr-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.refresh{font-size:12px;color:var(--text);text-decoration:none;border:1px solid var(--line);padding:4px 10px;border-radius:999px}
.refresh:hover{border-color:var(--red);color:var(--red)}
.conclusion{background:linear-gradient(135deg,#141b26,#10161f);border:1px solid var(--line);border-left:3px solid var(--red);border-radius:10px;padding:14px 16px;margin:16px 0;font-size:15px}
.keys{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:12px 0 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .n{font-size:12px;color:var(--muted)}
.card .v{font-size:24px;font-weight:650;margin:2px 0;font-variant-numeric:tabular-nums}
.card .l{font-size:11px;color:var(--muted)}
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}
table{width:100%;border-collapse:collapse;min-width:940px}
th{font-size:11px;color:var(--muted);font-weight:500;text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
td{font-size:12.5px;padding:12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}
.name{font-weight:650;font-size:13px;white-space:nowrap}
.name small{display:block;color:var(--muted);font-weight:400;font-size:11px}
.dim{color:var(--muted);font-size:11.5px}
.strong{color:var(--red)} .weak{color:var(--green)} .mixed{color:var(--amber)}
.tag{display:inline-block;font-size:10.5px;padding:1px 6px;border-radius:4px;border:1px solid var(--line);color:var(--muted);margin-left:4px}
.env,.method{font-size:12px;color:var(--muted);margin-top:12px;line-height:1.75}
.env b,.method b{color:var(--text)}
footer{font-size:11px;color:var(--muted);margin-top:18px;border-top:1px solid var(--line);padding-top:12px}
.mobile-cards{display:none}
.m-card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.m-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;font-size:15px}
.m-head span{font-size:12px;color:var(--muted)}
.m-tags{display:flex;gap:8px;flex-wrap:wrap;font-size:11px;margin:6px 0}
.m-action{font-size:13.5px;line-height:1.6;margin:6px 0 2px}
.m-card details{margin-top:8px;border-top:1px solid var(--line);padding-top:8px}
.m-card summary{font-size:12px;color:var(--muted);cursor:pointer}
.m-row{display:grid;grid-template-columns:62px 1fr;gap:8px;font-size:12px;line-height:1.65;padding:5px 0;border-top:1px dashed rgba(255,255,255,.05)}
.m-row>span{color:var(--muted)}
@media(max-width:860px){.keys{grid-template-columns:repeat(2,1fr)}h1{font-size:18px}}
@media(max-width:820px){
  .tablewrap{display:none}
  .mobile-cards{display:grid;gap:10px}
  .wrap{padding:18px 12px 32px}
  h1{font-size:19px}
  .conclusion{font-size:14px;padding:12px 14px}
  .card .v{font-size:22px}
}
@media(max-width:380px){.keys{grid-template-columns:1fr}}
"""


def render(data):
    cards = ""
    for it in data["key_levels"]:
        cards += (
            f'<div class="card"><div class="n">{it["name"]}</div>'
            f'<div class="v">{it["key"]:.2f}</div><div class="l">{it["label"]}</div></div>'
        )

    rows = ""
    for it in data["indices"]:
        fib = " / ".join(f'{k}={v:.2f}' for k, v in it["fib"].items()) if it["fib"] else "—"
        d = it.get("down") or {}
        down_txt = ("<br>下中枢 %.2f-%.2f%s" %
                    (d["zd"], d["zg"], "（现价在内）" if d.get("in") else "")) if d else "<br>下中枢 —（1800根内无）"
        swing_txt = (f'{it["swing_low"]:.2f}→{it["swing_high"]:.2f} · {it["swing_bars"]}根'
                     if it.get("swing_low") is not None else "无有效 30min 摆动")
        area_t = "-" if it["area"] is None else f'{it["area"]:.1f}'
        dif_t = "-" if it["dif"] is None else f'{it["dif"]:.2f}'
        area_prev_t = "-" if it.get("area_prev") is None else f'{it["area_prev"]:.1f}'
        dif_prev_t = "-" if it.get("dif_prev") is None else f'{it["dif_prev"]:.2f}'
        mom_extra = "（进行中）" if it.get("mom_ongoing") else ""
        rows += f"""
<tr>
  <td class="name">{it["name"]}<small>{it["code"]} · {it["close"]:.2f} · 5日 {it["chg5"]:+.2f}%</small></td>
  <td><span class="{cls_phase(it["phase"])}"><b>{it["phase"]}</b></span><br>
      <span class="dim">高 {arrows(it["up_highs"])}<br>低 {arrows(it["down_lows"])}<br>MA20 {((it["close"]/it["ma20"]-1)*100):+.2f}% / MA60 {((it["close"]/it["ma60"]-1)*100):+.2f}%</span></td>
  <td><span class="{cls_pos(it["zs_pos"])}"><b>{it["zs_pos"]}</b></span><br>
      <span class="dim">中枢 {it["zs_zd"]:.2f}-{it["zs_zg"]:.2f}{down_txt}<br>当前 {it["current_bi"]}<br>动能对比 {it.get("mom_bi", "")} · 前 {it.get("mom_prev_bi", "")}<br>面积 {area_t}（{it.get("area_n", 0)}柱）· DIF {dif_t}<br>前笔 面积 {area_prev_t}（{it.get("area_prev_n", 0)}柱）· DIF {dif_prev_t}<br><span class="{cls_mom(it["momentum"])}">{it["momentum"]}</span>{mom_extra}</span></td>
  <td><span class="dim">{swing_txt}</span><br>
      <span class="dim">{fib}</span></td>
  <td><b>{it["action"]}</b></td>
</tr>"""

    mcards = ""
    for it in data["indices"]:
        fib = " / ".join(f'{k}={v:.2f}' for k, v in it["fib"].items()) if it["fib"] else "—"
        d = it.get("down") or {}
        down_txt = ("下中枢 %.2f-%.2f%s" %
                    (d["zd"], d["zg"], "（现价在内）" if d.get("in") else "")) if d else "下中枢 —（1800根内无）"
        swing_txt = (f'{it["swing_low"]:.2f}→{it["swing_high"]:.2f} · {it["swing_bars"]}根'
                     if it.get("swing_low") is not None else "无有效 30min 摆动")
        area_t = "-" if it["area"] is None else f'{it["area"]:.1f}'
        dif_t = "-" if it["dif"] is None else f'{it["dif"]:.2f}'
        area_prev_t = "-" if it.get("area_prev") is None else f'{it["area_prev"]:.1f}'
        dif_prev_t = "-" if it.get("dif_prev") is None else f'{it["dif_prev"]:.2f}'
        mom_extra = "（进行中）" if it.get("mom_ongoing") else ""
        mcards += f"""
<div class="m-card">
  <div class="m-head"><b>{it["name"]}</b><span>{it["code"]} · {it["close"]:.2f} · 5日 {it["chg5"]:+.2f}%</span></div>
  <div class="m-tags"><span class="{cls_phase(it["phase"])}">{it["phase"]}</span><span class="{cls_pos(it["zs_pos"])}">{it["zs_pos"]}</span><span class="{cls_mom(it["momentum"])}">{it["momentum"]}</span></div>
  <div class="m-action">{it["action"]}</div>
  <details>
    <summary>明细（道氏 / 缠论 / 斐波那契）</summary>
    <div class="m-row"><span>道氏</span><div>高 {arrows(it["up_highs"])}<br>低 {arrows(it["down_lows"])}<br>MA20 {((it["close"]/it["ma20"]-1)*100):+.2f}% / MA60 {((it["close"]/it["ma60"]-1)*100):+.2f}%</div></div>
    <div class="m-row"><span>缠论</span><div>中枢 {it["zs_zd"]:.2f}-{it["zs_zg"]:.2f}<br>{down_txt}<br>当前 {it["current_bi"]}<br>动能对比 {it.get("mom_bi", "")} · 前 {it.get("mom_prev_bi", "")}<br>面积 {area_t}（{it.get("area_n", 0)}柱）· DIF {dif_t}<br>前笔 面积 {area_prev_t}（{it.get("area_prev_n", 0)}柱）· DIF {dif_prev_t}<br><span class="{cls_mom(it["momentum"])}">{it["momentum"]}</span>{mom_extra}</div></div>
    <div class="m-row"><span>斐波那契</span><div>{swing_txt}<br>{fib}</div></div>
  </details>
</div>"""

    # 2026-12-27：不再用生成日算“今日数据”徽标——静态页在周末会继续写“今日数据”。
    badge_text = f'数据截至 {data["data_date"]} 收盘'

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>三层速览｜大盘与双创</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>三层速览 <span class="sub">大盘与双创</span></h1>
      <div class="meta">数据日期 <b>{data["data_date"]}</b> · 生成 {data["generated_at"]} · 5日涨跌 {(" > ".join(data["rank"]))}</div>
    </div>
    <div class="hdr-right">
      <a class="refresh" href="index.html">← 主看板（决策行）</a>
      <div class="badge">{badge_text}</div>
    </div>
  </header>

  <section class="conclusion">{data["conclusion"]}</section>

  <section class="keys">{cards}</section>

  <section class="tablewrap">
    <table>
      <thead><tr><th>指数</th><th>道氏（日线）</th><th>缠论（30min 中枢）</th><th>斐波那契（30min 摆动）</th><th>下一交易日动作（30min 口径）</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
  </section>

  <section class="mobile-cards">{mcards}</section>

  <section class="env"><b>环境</b> {data["env"]}</section>
  <section class="method"><b>方法</b> 道氏：日线高低点序列（高点/低点是否抬高）。缠论：30min 笔中枢 + 当前同向下笔（末端延伸到新低）的 MACD 对比——面积按笔长归一、同号柱 &lt;3 根标「样本不足」，不是没背驰；<b>下中枢</b>=按时间最近、上沿低于现价的已走完 30min 中枢；现价已回更早中枢内时也取该中枢并标（现价在内）。只查已取的 1800 根 30min（约 11 个月），找不到就写 —。斐波那契：最近一段低→高、至少 8 根 30min K 且摆幅 ≥1% 的摆动（近 160 根不够再放宽到 320 根），没有合格摆动就不硬造 fib 位。可执行触发/失效/仓位以主看板的「决策行」为准。</section>

  <footer>数据源：新浪财经日线/30min（腾讯兜底，与主看板同源同窗口）· 引擎：chan_core（包含处理→分型→笔→笔中枢→MACD）+ 主看板 legs 动能口径 · 每交易日收盘后自动更新 · 仅供参考，不构成投资建议。</footer>
</div>
</body>
</html>"""


def inject_link():
    idx = OUT / "index.html"
    if not idx.exists():
        print("index.html not found; skip link")
        return
    html = idx.read_text(encoding="utf-8")
    if 'href="three-layer.html"' in html:
        return
    anchor = "<h1>指数缠论看板</h1>"
    link = ('<a href="three-layer.html" style="margin-left:12px;font-size:13px;'
            'color:#58a6ff;text-decoration:none;border:1px solid #30363d;'
            'padding:3px 8px;border-radius:999px;vertical-align:middle">三层速览 →</a>')
    target = anchor if anchor in html else "<body>"
    if target in html:
        html = html.replace(target, target + link, 1)
        idx.write_text(html, encoding="utf-8")
        print("link injected")
    else:
        print("link anchor not found; skip")


def mark_stale(msg):
    """更新失败时在旧页顶部打可见横幅，避免静默把旧数据当新数据。"""
    p = OUT / "three-layer.html"
    if not p.exists():
        return
    h = p.read_text(encoding="utf-8")
    h = re.sub(r'<div id="tl-stale"[^>]*>.*?</div>\s*', '', h, flags=re.S)
    m = re.search(r'数据日期 <b>([^<]+)</b>', h)
    ds = m.group(1) if m else "未知"
    banner = (
        '<div id="tl-stale" style="margin:12px 0;padding:10px 14px;border:1px solid #d89614;'
        'background:rgba(216,150,20,.12);border-radius:8px;font-size:13px;line-height:1.7">'
        f'⚠ 本次三层速览未更新，下面仍是 <b>{html_escape(ds)}</b> 的旧数据，请以主看板为准。'
        f'<span style="color:#8b98a5">{html_escape(msg)}</span></div>'
    )
    anchor = '<div class="wrap">'
    if anchor in h:
        p.write_text(h.replace(anchor, anchor + "\n" + banner, 1), encoding="utf-8")


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    def L(msg):
        print(f"[{datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}")

    try:
        now = datetime.now(TZ)
        mdate = U.market_date()
        if not mdate:
            # 旧版在 mdate=None 时直接放过日期校验（fail-open），可把昨天的页当今天发。
            raise RuntimeError("market_date() 为空，无法确认交易日，拒绝发布")
        if (mdate == now.strftime("%Y-%m-%d") and now.strftime("%H%M") < "1505"
                and os.environ.get("CHAN_ALLOW_INTRADAY") != "1"):
            L("未收盘，跳过三层页")
            return
        idxs = []
        for sym, name in INDICES:
            L(f"fetch {sym} {name}")
            idxs.append(compute(sym, name))
        dates = sorted({it["data_date"] for it in idxs})
        if len(dates) != 1 or dates[0] != mdate:
            raise RuntimeError(f"四指数日期不一致或落后：{dates} / mdate {mdate}")
        data = build({"indices": idxs})
        tmp = OUT / "three_layer.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, OUT / "three_layer.json")
        html = render(data)
        tmp_html = OUT / "three-layer.html.tmp"
        tmp_html.write_text(html, encoding="utf-8")
        os.replace(tmp_html, OUT / "three-layer.html")
        L(f"OK data_date={data['data_date']} today={data['is_today']}")
        inject_link()
    except Exception as e:  # noqa: BLE001
        # 新页面失败不阻塞主看板发布；但必须把旧页打上可见的 stale 横幅，不能静默续挂。
        L(f"THREE_LAYER_FAIL {type(e).__name__}: {e}\n{traceback.format_exc()}")
        print("::error title=three-layer failed::" + str(e)[:200].replace("\n", " "))
        try:
            mark_stale(f"{type(e).__name__}: {str(e)[:120]}")
        except Exception:  # noqa: BLE001
            L("MARK_STALE_FAIL " + traceback.format_exc())


if __name__ == "__main__":
    main()
