#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三层速览页面：道氏(日线) + 缠论(30min笔中枢) + 斐波那契 + 动作。
由 chan 看板 daily workflow 在 update.py 之后调用，生成 site/three-layer.html。
数据源：腾讯 ifzq 日线/30min。
"""
import json
import os
import sys
import time
import traceback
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
# 相对强弱仍按数据算（rank 在重排之前先算好），不硬改强弱顺序。
DISPLAY_ORDER = ["sh000001", "sz399006", "sh000688", "sh000300"]

FIB_RATIOS = (0.382, 0.5, 0.618, 0.809)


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


def m30_info(df):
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
    prev_dn = dns[-2] if len(dns) >= 2 else None

    def bi_area(b):
        if not b:
            return None, None, 0, 0
        a = idx_of(df, b["s"]["date"])
        z = idx_of(df, b["e"]["date"])
        if a is None or z is None:
            return None, None, 0, 0
        seg = hist[a:z + 1]
        vals = [float(x) for x in seg if x < 0]
        # 2026-12-16：与主引擎同口径——DIF 取段内最小值，不是笔端点的值；
        # 面积按段长归一，且同号柱 <3 根不参与比较（避免 0 面积/1 根绿柱被读成背驰）。
        return sum(vals), float(min(dif[a:z + 1])), len(vals), z - a + 1

    area, dif_end, acnt, alen = bi_area(last_dn)
    parea, pdif, pcnt, plen = bi_area(prev_dn)
    new_extreme = bool(last_dn and prev_dn
                       and last_dn["e"]["price"] < prev_dn["e"]["price"])
    area_valid = acnt >= 3 and pcnt >= 3

    if area is None or parea is None:
        momentum = "未知"
    elif not new_extreme or not area_valid:
        momentum = "无底背驰"
    else:
        area_shrink = (alen > 0 and plen > 0
                       and abs(area) / alen < abs(parea) / plen * 0.85)
        dif_shrink = dif_end is not None and pdif is not None and dif_end > pdif
        if area_shrink and dif_shrink:
            momentum = "动能减弱"
        elif (not area_shrink) and (not dif_shrink):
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
        "area": area,
        "dif_end": dif_end,
        "momentum": momentum,
    }


def swing_fib(df):
    w = df.tail(160).reset_index(drop=True)
    imin = int(w["low"].idxmin())
    after = w.loc[imin:]
    imax = int(after["high"].idxmax())
    lo = float(w.loc[imin, "low"])
    hi = float(w.loc[imax, "high"])
    if hi <= lo * 1.005:  # 摆动太小，放宽窗口
        w = df.tail(320).reset_index(drop=True)
        imin = int(w["low"].idxmin())
        after = w.loc[imin:]
        imax = int(after["high"].idxmax())
        lo = float(w.loc[imin, "low"])
        hi = float(w.loc[imax, "high"])
    return {
        "low": lo,
        "high": hi,
        "levels": {r: round(hi - (hi - lo) * r, 2) for r in FIB_RATIOS},
    }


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
    df = bars_df(dbars)
    df30 = bars_df(b30)
    last = df.iloc[-1]
    c = df["close"].values
    ma = {n: float(pd.Series(c).rolling(n).mean().iloc[-1]) for n in (5, 10, 20, 60)}
    chg5 = (c[-1] / c[-6] - 1) * 100 if len(c) > 6 else 0.0
    volr = float(df["volume"].iloc[-1] / df["volume"].iloc[-6:-1].mean()) if len(df) > 6 else 1.0

    dp = daily_phase(df)
    mi = m30_info(df30)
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
                "start": str(dlow["start"])[:10], "end": str(dlow["end"])[:10]}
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
    f382, f5, f618 = fib["levels"][0.382], fib["levels"][0.5], fib["levels"][0.618]

    # 关键位与动作
    current_bi = ""
    if mi["last_open"] and mi["open_dir"]:
        _d = "上" if mi["open_dir"] == "up" else "下"
        current_bi = f'{_d} {mi["last_open"]["s"]["price"]:.2f}→{price:.2f}'
    elif mi["last_dn"]:
        current_bi = f'{mi["last_dn"]["dir"]} {mi["last_dn"]["s"]["price"]:.2f}→{mi["last_dn"]["e"]["price"]:.2f}'

    fib_items = sorted(fib["levels"].items())  # ratio ascending -> price descending

    def next_below(x):
        # 2026-12-08：旧版只有一个位时返回重复值，页面出现「3924/3924」「2232/2232」。
        vals = sorted({round(v, 2) for _, v in fib_items if v < x}, reverse=True)
        if len(vals) >= 2:
            return vals[0], vals[1]
        if len(vals) == 1:
            return vals[0], None
        return None, None

    def fib_txt(n1, n2):
        if n1 is None:
            return "—"
        return f"{n1:.0f}/{n2:.0f}" if n2 is not None else f"{n1:.0f}"

    if pos == "下沿下方":
        key = last_low
        n1, n2 = next_below(last_low)
        if down:
            # 2026-12-08：判断「现价在内」必须用 price，不能用 last_low——上证现价 3600.62
            # 在上方，只有最近低点 3578 探进过中枢，旧写法会误报"现价已进下方中枢"。
            in_zone = down["zd"] <= price <= down["zg"]
            low_in = down["zd"] <= last_low <= down["zg"]
            if in_zone:
                action = (f"{zd:.2f} 下方不追；现价已在下方中枢 {down['zd']:.2f}~{down['zg']:.2f} 内，"
                          f"跌破 {last_low:.2f} 看下沿 {down['zd']:.2f}")
                key_label = f"下方中枢 {down['zd']:.0f}~{down['zg']:.0f}（现价在内）"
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
                      f"{down['zd']:.2f}~{down['zg']:.2f}；站上 {f382:.1f} 才算修复")
            key_label = f"中枢上沿，跌破进 {down['zd']:.0f}~{down['zg']:.0f}"
        else:
            action = f"{zg:.2f} 上方算强；跌破 {zg:.2f} 看 {fib_txt(n1, n2)}；站上 {f382:.1f} 才算修复"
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
        "current_bi": current_bi,
        "area": round(mi["area"], 1) if mi["area"] is not None else None,
        "dif": round(mi["dif_end"], 3) if mi["dif_end"] is not None else None,
        "momentum": mi["momentum"],
        "swing_low": round(fib["low"], 2),
        "swing_high": round(fib["high"], 2),
        "fib": {f"{k:.3f}": v for k, v in fib["levels"].items()},
        "last_low": round(last_low, 2),
        "last_high": round(last_high, 2),
        "action": action,
        "key": round(key, 2),
        "key_label": key_label,
        "data_date": str(last["date"]),
    }


def rank(indices):
    def key(it):
        phase = 0 if it["phase"] == "高低点抬高" else 1 if it["phase"] == "高低点背离" else 2
        pos = 0 if it["zs_pos"] == "上沿上方" else 1 if it["zs_pos"] == "中枢内" else 2
        momentum = 0 if it["momentum"] == "动能减弱" else 1 if it["momentum"] == "无底背驰" else 2
        return (phase, pos, momentum)
    return sorted(indices, key=key)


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
        f"相对强弱：{names[0]} 最强、{names[-1]} 最弱。"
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
        fib = " / ".join(f'{k}={v:.1f}' for k, v in it["fib"].items())
        d = it.get("down") or {}
        down_txt = ("<br>下中枢 %.2f-%.2f" % (d["zd"], d["zg"])) if d else "<br>下中枢 —"
        rows += f"""
<tr>
  <td class="name">{it["name"]}<small>{it["code"]} · {it["close"]:.2f} · 5日 {it["chg5"]:+.2f}%</small></td>
  <td><span class="{cls_phase(it["phase"])}"><b>{it["phase"]}</b></span><br>
      <span class="dim">高 {arrows(it["up_highs"])}<br>低 {arrows(it["down_lows"])}<br>MA20 {((it["close"]/it["ma20"]-1)*100):+.2f}% / MA60 {((it["close"]/it["ma60"]-1)*100):+.2f}%</span></td>
  <td><span class="{cls_pos(it["zs_pos"])}"><b>{it["zs_pos"]}</b></span><br>
      <span class="dim">中枢 {it["zs_zd"]:.2f}-{it["zs_zg"]:.2f}{down_txt}<br>当前 {it["current_bi"]}<br>上一笔下<br>{it["last_bi"]}<br>面积 {it["area"] if it["area"] is not None else "-"} · DIF {it["dif"] if it["dif"] is not None else "-"}<br><span class="{cls_mom(it["momentum"])}">{it["momentum"]}</span></span></td>
  <td><span class="dim">{it["swing_low"]:.0f}→{it["swing_high"]:.0f}</span><br>
      <span class="dim">{fib}</span></td>
  <td><b>{it["action"]}</b></td>
</tr>"""

    mcards = ""
    for it in data["indices"]:
        fib = " / ".join(f'{k}={v:.1f}' for k, v in it["fib"].items())
        d = it.get("down") or {}
        down_txt = ("下中枢 %.2f-%.2f" % (d["zd"], d["zg"])) if d else "下中枢 —"
        mcards += f"""
<div class="m-card">
  <div class="m-head"><b>{it["name"]}</b><span>{it["code"]} · {it["close"]:.2f} · 5日 {it["chg5"]:+.2f}%</span></div>
  <div class="m-tags"><span class="{cls_phase(it["phase"])}">{it["phase"]}</span><span class="{cls_pos(it["zs_pos"])}">{it["zs_pos"]}</span><span class="{cls_mom(it["momentum"])}">{it["momentum"]}</span></div>
  <div class="m-action">{it["action"]}</div>
  <details>
    <summary>明细（道氏 / 缠论 / 斐波那契）</summary>
    <div class="m-row"><span>道氏</span><div>高 {arrows(it["up_highs"])}<br>低 {arrows(it["down_lows"])}<br>MA20 {((it["close"]/it["ma20"]-1)*100):+.2f}% / MA60 {((it["close"]/it["ma60"]-1)*100):+.2f}%</div></div>
    <div class="m-row"><span>缠论</span><div>中枢 {it["zs_zd"]:.2f}-{it["zs_zg"]:.2f}<br>{down_txt}<br>当前 {it["current_bi"]}<br>上一笔下 {it["last_bi"]}<br>面积 {it["area"] if it["area"] is not None else "-"} · DIF {it["dif"] if it["dif"] is not None else "-"}</div></div>
    <div class="m-row"><span>斐波那契</span><div>{it["swing_low"]:.0f}→{it["swing_high"]:.0f}<br>{fib}</div></div>
  </details>
</div>"""

    badge_cls = "today" if data["is_today"] else "stale"
    badge_text = "今日数据" if data["is_today"] else f'数据日期 {data["data_date"]}（今日未收盘/非交易日）'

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
      <div class="meta">数据日期 <b>{data["data_date"]}</b> · 生成 {data["generated_at"]} · 相对强弱 {(" > ".join(data["rank"]))}</div>
    </div>
    <div class="hdr-right">
      <div class="badge {badge_cls}">{badge_text}</div>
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
  <section class="method"><b>方法</b> 道氏：日线高低点序列（高点/低点是否抬高）；缠论：30min 笔中枢 + 最后下笔 MACD 面积/DIF，<b>下中枢</b>=按时间最近、完全在现价下方的 30min 中枢（跌破问「看哪个中枢」就答这一条）；斐波那契：30min 本轮摆动回撤位；波浪计数不清晰时不作信号。</section>

  <footer>数据源：新浪财经日线/30min（腾讯兜底，与主看板同源同窗口）· 引擎：chan_core（包含处理→分型→笔→笔中枢→MACD）· 每交易日 15:35/15:45 自动更新（chan 看板）· 仅供参考，不构成投资建议。</footer>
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


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    def L(msg):
        print(f"[{datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}")

    now = datetime.now(TZ)
    mdate = U.market_date()
    if (mdate == now.strftime("%Y-%m-%d") and now.strftime("%H%M") < "1505"
            and os.environ.get("CHAN_ALLOW_INTRADAY") != "1"):
        L("未收盘，跳过三层页")
        return

    try:
        idxs = []
        for sym, name in INDICES:
            L(f"fetch {sym} {name}")
            idxs.append(compute(sym, name))
        dates = sorted({it["data_date"] for it in idxs})
        if len(dates) != 1 or (mdate and dates[0] != mdate):
            L(f"四指数日期不一致或落后：{dates} / mdate {mdate}，跳过三层页")
            return
        data = build({"indices": idxs})
        if mdate and data["data_date"] < mdate:
            L(f"日线数据 {data['data_date']} 落后 {mdate}，跳过三层页")
            return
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
        # 新页面失败不影响主看板发布；日志里留完整原因
        L(f"THREE_LAYER_FAIL {type(e).__name__}: {e}\n{traceback.format_exc()}")


if __name__ == "__main__":
    main()
