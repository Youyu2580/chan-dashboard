#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指数缠论看板（上证指数 / 创业板指 / 科创50）
每天收盘后抓日线 + 30 分钟，按"包含处理 → 分型 → 笔 → 笔中枢"机械划分，
给出：位置 / 三买三卖（只认第一次回试）/ 同向笔力度对比（背驰近似）/ 关键位 / 条件表，
并把《教你炒股票》第 16、20 课的退出规则内置成风控块，另附走查回测。
依赖：标准库 + pillow（仅画图）。
"""
import json
import os
import sys
import urllib.request
from statistics import median
from datetime import datetime, timezone, timedelta

try:                      # 决策带（2026-12-01 改版）：动作标签 + A/B 互斥路径
    import verdict as _vmod
except Exception as _e:   # 缺文件时退回旧版决策带，页面照常发布
    _vmod = None
    print("verdict 模块不可用，回退旧版决策带：%s" % _e, file=sys.stderr)

BASE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(BASE, "site")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": "https://finance.sina.com.cn/"}

INDICES = [("sh000001", "上证指数"), ("sz399006", "创业板指"), ("sh000688", "科创50")]
FAST = os.environ.get("CHAN_FAST") == "1"


# ---------------- 数据 ----------------
def _get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_sina(symbol, scale, datalen):
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
           "?symbol=%s&scale=%d&ma=no&datalen=%d" % (symbol, scale, datalen))
    txt = _get(url)
    for k in ("day", "open", "high", "low", "close", "volume"):
        txt = txt.replace("%s:" % k, '"%s":' % k)
    data = json.loads(txt)
    return [{"date": d["day"], "o": float(d["open"]), "h": float(d["high"]),
             "l": float(d["low"]), "c": float(d["close"]),
             "v": float(d.get("volume") or 0)} for d in data]


def fetch_tencent_min(symbol, period, count):
    url = "https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=%s,%s,,%d" % (symbol, period, count)
    raw = json.loads(_get(url))
    arr = (raw.get("data", {}).get(symbol) or {}).get(period) or []
    out = []
    for r in arr:
        t = str(r[0])
        if len(t) < 12:
            continue
        out.append({"date": "%s-%s-%s %s:%s:00" % (t[0:4], t[4:6], t[6:8], t[8:10], t[10:12]),
                    "o": float(r[1]), "c": float(r[2]), "h": float(r[3]), "l": float(r[4]),
                    "v": float(r[5]) if len(r) > 5 else 0.0})
    return out


def fetch_tencent_day(symbol, count):
    url = ("https://ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq" % (symbol, count))
    raw = json.loads(_get(url))
    d = raw["data"][symbol]
    arr = d.get("day") or d.get("qfqday")
    return [{"date": r[0], "o": float(r[1]), "c": float(r[2]), "h": float(r[3]), "l": float(r[4]),
             "v": float(r[5]) if len(r) > 5 else 0.0} for r in arr]


def get_daily(symbol):
    for fn, args in ((fetch_sina, (symbol, 240, 3000)), (fetch_tencent_day, (symbol, 1200))):
        try:
            bars = fn(*args)
            if len(bars) > 200:
                return bars
        except Exception as e:
            print("fetch fail:", symbol, fn.__name__, type(e).__name__, str(e)[:100], file=sys.stderr)
    return []


def get_30m(symbol):
    for fn, args in ((fetch_sina, (symbol, 30, 1800)), (fetch_tencent_min, (symbol, "m30", 1200))):
        try:
            bars = fn(*args)
            if len(bars) > 200:
                return bars
        except Exception as e:
            print("fetch fail 30m:", symbol, fn.__name__, type(e).__name__, str(e)[:100], file=sys.stderr)
    return []


def get_5m(symbol):
    for fn, args in ((fetch_sina, (symbol, 5, 2000)), (fetch_tencent_min, (symbol, "m5", 1200))):
        try:
            bars = fn(*args)
            if len(bars) > 200:
                return bars
        except Exception as e:
            print("fetch fail 5m:", symbol, fn.__name__, type(e).__name__, str(e)[:100], file=sys.stderr)
    return []


def market_date():
    """最近一个交易日的日期（新浪快照）；盘中也返回当天，用于盘中发布闸门。"""
    try:
        req = urllib.request.Request("https://hq.sinajs.cn/list=sh000001", headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            txt = r.read().decode("gbk", "replace")
        f = txt.split('"')[1].split(",")
        if len(f) > 30 and f[30]:
            return f[30]
    except Exception:
        pass
    try:
        req = urllib.request.Request("https://qt.gtimg.cn/q=sh000001", headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            f = r.read().decode("gbk", "replace").split('"')[1].split("~")
        t = f[30][:8]
        return "%s-%s-%s" % (t[:4], t[4:6], t[6:8])
    except Exception:
        return None


def to_monthly(daily):
    groups, order = {}, []
    for b in daily:
        ym = b["date"][:7]
        if ym not in groups:
            groups[ym] = {"date": ym, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]}
            order.append(ym)
        else:
            g = groups[ym]
            g["h"] = max(g["h"], b["h"])
            g["l"] = min(g["l"], b["l"])
            g["c"] = b["c"]
    return [groups[k] for k in order]


# ---------------- 缠论引擎 ----------------
def merge_inclusion(bars):
    merged = []
    for i, b in enumerate(bars):
        nb = {"h": b["h"], "l": b["l"], "date": b["date"], "src": [i]}
        if not merged:
            merged.append(nb)
            continue
        last = merged[-1]
        inc = (nb["h"] >= last["h"] and nb["l"] <= last["l"]) or (nb["h"] <= last["h"] and nb["l"] >= last["l"])
        if not inc:
            merged.append(nb)
            continue
        up = (last["h"] > merged[-2]["h"]) if len(merged) >= 2 else (nb["h"] > last["h"])
        if up:
            last["h"], last["l"] = max(last["h"], nb["h"]), max(last["l"], nb["l"])
        else:
            last["h"], last["l"] = min(last["h"], nb["h"]), min(last["l"], nb["l"])
        last["src"] += nb["src"]
    return merged


def find_fx(merged):
    out = []
    for i in range(1, len(merged) - 1):
        a, b, c = merged[i - 1], merged[i], merged[i + 1]
        if b["h"] > a["h"] and b["h"] > c["h"] and b["l"] > a["l"] and b["l"] > c["l"]:
            out.append({"mi": i, "type": "top", "price": b["h"]})
        elif b["h"] < a["h"] and b["h"] < c["h"] and b["l"] < a["l"] and b["l"] < c["l"]:
            out.append({"mi": i, "type": "bottom", "price": b["l"]})
    return out


def attach_extreme(bars, merged, fx):
    for f in fx:
        src = merged[f["mi"]]["src"]
        if f["type"] == "top":
            k = max(src, key=lambda i: bars[i]["h"])
            f["price"] = bars[k]["h"]
        else:
            k = min(src, key=lambda i: bars[i]["l"])
            f["price"] = bars[k]["l"]
        f["oi"], f["date"] = k, bars[k]["date"]
    return fx


def build_bi(fx, min_gap=4):
    bis, last = [], None
    for f in fx:
        if last is None:
            last = f
            continue
        if f["type"] == last["type"]:
            better = f["price"] > last["price"] if f["type"] == "top" else f["price"] < last["price"]
            if better:
                if bis:
                    b = bis[-1]
                    b["e"] = f
                    b["high"] = max(b["s"]["price"], f["price"])
                    b["low"] = min(b["s"]["price"], f["price"])
                last = f
            continue
        if f["mi"] - last["mi"] >= min_gap:
            bis.append({"s": last, "e": f, "dir": "up" if f["type"] == "top" else "down",
                        "high": max(last["price"], f["price"]), "low": min(last["price"], f["price"])})
            last = f
    return bis


def build_zs(bis, mode="range", max_bi=None):
    """笔中枢：连续三笔的价格重叠区 [max(low), min(high)]。

    延伸判据两种（2026-11-24 分级别启用）：
    - mode="range"：后续笔的**整笔区间**与 [zd, zg] 有交集即延伸。
      这是《第20课》"任意 [dn,gn] 与 [ZD,ZG] 有重叠"的字面口径，
      用在 30min / 5min——笔相对中枢够短，笔≈次级别走势类型的近似成立。
    - mode="endpoint"：后续笔的**端点**回到 [zd, zg] 才延伸（保留一次越界回归）。
      用在日线 / 月线：级别越高一笔越长，整笔区间会"贯穿"中枢造成无限延伸
      （实测月线上证会把上沿从 3419 撑到 3709，直接把大级别闸门卡死）。
    max_bi 是防跑飞的安全上限，0/None 表示不截断。
    """
    zs, i = [], 0
    while i + 2 < len(bis):
        three = bis[i:i + 3]
        zd = max(b["low"] for b in three)
        zg = min(b["high"] for b in three)
        if zd >= zg:
            i += 1
            continue
        j = i + 2
        while j + 1 < len(bis):
            if max_bi and (j + 1 - i + 1) > max_bi:
                break
            nb = bis[j + 1]
            if mode == "endpoint":
                if zd <= nb["e"]["price"] <= zg:
                    j += 1
                    continue
                if (j + 2 < len(bis) and (not max_bi or (j + 2 - i + 1) <= max_bi)
                        and zd <= bis[j + 2]["e"]["price"] <= zg):
                    j += 2
                    continue
                break
            if nb["high"] >= zd and nb["low"] <= zg:
                j += 1
                continue
            break
        zs.append({"zd": zd, "zg": zg, "start": bis[i]["s"]["date"], "end": bis[j]["e"]["date"],
                   "start_oi": bis[i]["s"]["oi"], "end_oi": bis[j]["e"]["oi"], "nbi": j - i + 1})
        i = j + 1
    return zs


# ---------------- 结构补充（2026-11-24 新增） ----------------
def gaps(bars, min_pts=1.0, keep=6):
    """日线跳空缺口（前收 vs 今开），只返回**未回补**的部分，最近的在前。"""
    out = []
    for i in range(1, len(bars)):
        pc, op = bars[i - 1]["c"], bars[i]["o"]
        d = op - pc
        if abs(d) < min_pts:
            continue
        lo, hi = (pc, op) if d > 0 else (op, pc)
        after = bars[i:]
        mx = max(b["h"] for b in after)
        mn = min(b["l"] for b in after)
        if d > 0:
            # 向上跳空：缺口区 [pc, op]，靠下跌回补；已跌到的部分算补掉，剩 [pc, mn]
            if mn <= lo:
                continue
            hi = min(hi, mn)
        else:
            # 向下跳空：缺口区 [op, pc]，靠上涨回补；已涨到的部分算补掉，剩 [mx, pc]
            if mx >= hi:
                continue
            lo = max(lo, mx)
        if lo >= hi:
            continue
        out.append({"date": bars[i]["date"][:10], "lo": round(lo, 2), "hi": round(hi, 2),
                    "dir": "up" if d > 0 else "down", "pts": round(hi - lo, 2)})
    return out[-keep:][::-1]


def vol_state(bars, n=5):
    """量价配合四象限。指数是加权合成，不设「缩量=好」的单边门槛。"""
    if len(bars) < n + 2:
        return None
    v = [float(b.get("v") or 0) for b in bars]
    if v[-1] <= 0:
        return None
    base = sum(v[-1 - n:-1]) / n
    if base <= 0:
        return None
    ratio = v[-1] / base
    chg = (bars[-1]["c"] / bars[-2]["c"] - 1) * 100
    if chg >= 0 and ratio >= 1.15:
        q, txt, cls = "涨放量", "主动买盘进场，健康", "p-green"
    elif chg >= 0 and ratio < 0.85:
        q, txt, cls = "涨缩量", "无量反抽，持续性弱", "p-amber"
    elif chg < 0 and ratio < 0.85:
        q, txt, cls = "跌缩量", "卖压衰竭，不是坏事", "p-amber"
    elif chg < 0 and ratio >= 1.15:
        q, txt, cls = "跌放量", "出清与破位加速难分，看次日", "p-red"
    else:
        q, txt, cls = "量价平稳", "无明显量能信号", "p-grey"
    return {"ratio": round(ratio, 2), "chg": round(chg, 2), "quad": q, "note": txt, "cls": cls}


def freshness(bars, want=None):
    """数据新鲜度：最后一根日线是否就是最近一个交易日。

    2026-12-16：want 优先用新浪快照的最近交易日（节假日不会误判成滞后；
    盘中快照是当天、日线还是 T-1，会直接判滞后）；last>want 也属于异常，
    不能因为 b-a 为负、range(0) 就当成 lag=0。
    """
    last = bars[-1]["date"][:10]
    if not want:
        now = datetime.now(timezone(timedelta(hours=8)))
        d = now if now.hour >= 15 else now - timedelta(days=1)
        while d.weekday() >= 5:
            d = d - timedelta(days=1)
        want = d.strftime("%Y-%m-%d")
    lag = 0
    if last != want:
        try:
            a = datetime.strptime(last, "%Y-%m-%d")
            b = datetime.strptime(want, "%Y-%m-%d")
            if last > want:
                lag = 1
            else:
                lag = sum(1 for k in range(max(0, (b - a).days))
                          if (a + timedelta(days=k)).weekday() < 5)
        except Exception:
            lag = 1
    return {"last": last, "want": want, "lag": lag, "ok": lag == 0}


def zs_stability(bars, k=3, mode="endpoint", max_bi=9):
    """中枢稳定性自检：用 T-1..T-k 的数据重算最后中枢，看上下沿漂多少。"""
    if len(bars) < 400:
        return None
    base = analyze(bars, mode=mode, max_bi=max_bi)["zs"]
    if not base:
        return None
    z0 = base[-1]
    rows = []
    for back in range(1, k + 1):
        zs = analyze(bars[:-back], mode=mode, max_bi=max_bi)["zs"]
        if not zs:
            continue
        z = zs[-1]
        if z["start"][:10] != z0["start"][:10]:
            rows.append({"back": back, "new": True, "dzd": None, "dzg": None, "start": z["start"][:10]})
        else:
            rows.append({"back": back, "new": False, "dzd": round(z["zd"] - z0["zd"], 2),
                         "dzg": round(z["zg"] - z0["zg"], 2), "start": z["start"][:10]})
    drift = max([max(abs(r["dzd"] or 0), abs(r["dzg"] or 0)) for r in rows] or [0])
    # 2026-12-27：「最后一个中枢整体换段」时 dzd/dzg 是 None，旧版 drift 记 0、
    # unstable=False，而渲染又只在 unstable 或 bars_since_end==0 时显示——恰好在
    # 最该提醒“中枢已被替换”的时候把整块藏掉。有 new 行就必须显示。
    switched = any(r.get("new") for r in rows)
    return {"rows": rows, "drift": round(drift, 2), "unstable": drift > 5 or switched,
            "zd": round(z0["zd"], 2), "zg": round(z0["zg"], 2),
            "end": z0["end"][:10], "bars_since_end": max(0, len(bars) - 1 - z0["end_oi"])}


def level_ladder(level, m30, m5):
    """级别梯：日线 / 30min / 5min 各自最后一个中枢 + 现价相对位置。

    2026-12-01 加 prev：同级别**上一个**中枢（压力/支撑带）。
    为什么必须加：只给"当前中枢"时，价格突破之后页面只会说"中枢上方 x%"，
    说不出"已经贴到上面那个中枢的下沿、差 0.33 点"——而后者才是可执行的触发价。
    """
    close = level["bars"][-1]["c"]
    rows = []
    for nm, lv in (("日线", level), ("30min", m30), ("5min", m5)):
        if not lv or not lv.get("zs"):
            rows.append({"name": nm, "ok": False})
            continue
        z = lv["zs"][-1]
        if close > z["zg"]:
            pos, dist = "中枢上方", (z["zg"] / close - 1) * 100
        elif close < z["zd"]:
            pos, dist = "中枢下方", (z["zd"] / close - 1) * 100
        else:
            pos, dist = "中枢内", 0.0
        row = {"name": nm, "ok": True, "zd": round(z["zd"], 2), "zg": round(z["zg"], 2),
               "pos": pos, "dist": round(dist, 2), "nbi": z.get("nbi"),
               "start": z["start"][:10], "end": z["end"][:10]}
        if len(lv["zs"]) >= 2:
            # 2026-12-03：跳过宽度过窄的退化中枢（上证 5min 曾出现 3604.91~3604.92，
            # 宽度 0.01 点，纯噪声），否则会被当"支撑带"展示。
            prevs = [x for x in lv["zs"][:-1] if (x["zg"] - x["zd"]) >= close * 0.001]
            if prevs:
                p = prevs[-1]
                # 上一中枢相对现价：整体在上方＝压力带，整体在下方＝支撑带
                if p["zd"] > close:
                    prow, pdist = "压力带", (p["zd"] / close - 1) * 100
                elif p["zg"] < close:
                    prow, pdist = "支撑带", (p["zg"] / close - 1) * 100
                else:
                    prow, pdist = "含现价", 0.0
                row.update({"pzd": round(p["zd"], 2), "pzg": round(p["zg"], 2),
                            "pdist": round(pdist, 2), "ppos": prow})
        rows.append(row)
    return {"close": round(close, 2), "rows": rows}


def upgrade_state(m5, m30):
    """级别升级状态机：5min 向上笔 → 5min 向上段 → 回踩不破 → 30min 中枢。"""
    if not m5 or not m5.get("bars") or not m5.get("bis"):
        return None
    bars, bis = m5["bars"], m5["bis"]
    close = bars[-1]["c"]
    # 起点 = 最近一个"创新低"的向下笔的终点（不是全窗口最低，否则会拿半个月前的低点当现在的起点）
    # 2026-11-27：改用 legs() 的向下段（含末端延伸），并排除"未成笔"的合成段，
    # 与日线/30min 用同一套笔端口径。
    dsegs = [s for s in legs(m5, "down") if not s.get("syn")]
    if not dsegs:
        return None
    start = dsegs[-1]
    for i in range(len(dsegs) - 1, 0, -1):
        if dsegs[i]["ext"] < dsegs[i - 1]["ext"]:
            start = dsegs[i]
            break
    li = start["e"]
    lo, lo_date = start["ext"], bars[li]["date"]
    ups = [b for b in bis if b["dir"] == "up" and b["e"]["oi"] >= li]
    dns = [s for s in dsegs if s["e"] >= li]
    steps = []
    steps.append({"name": "5min 向上笔", "ok": len(ups) >= 1,
                  "note": ("起点 %.2f（%s）还没有向上笔" % (lo, lo_date[:16])) if not ups
                          else ("已走出，高点 %.2f" % ups[0]["e"]["price"])})
    need = ups[0]["e"]["price"] if ups else None
    # 2026-12-27：四关必须按序。旧版把 4 个条件分别记 ok 再相加，出现过
    # 「向上段未过、回踩不破却已过」→ done=2/3 的假进度；后面的关不过，前面白算。
    ok2 = bool(len(ups) >= 2 and ups[-1]["e"]["price"] > ups[0]["e"]["price"])
    steps.append({"name": "5min 向上段", "ok": ok2,
                  "note": (("已破 %.2f" if ok2 else "需再破 %.2f") % need) if need else "—"})
    ok3 = bool(ok2 and dns and dns[-1]["ext"] > lo)
    note3 = ("回踩 %.2f，起点 %.2f" % (dns[-1]["ext"], lo)) if dns else "尚未回踩"
    if not ok2 and dns and dns[-1]["ext"] > lo:
        note3 += "（前序 5min 向上段未过）"
    steps.append({"name": "回踩不破", "ok": ok3,
                  "note": note3})
    ok4, n4 = False, "30min 尚未出现新中枢"
    if m30 and m30.get("zs"):
        z = m30["zs"][-1]
        # 必须是"起点之后形成的、且价格站住下沿"的 30min 中枢，才算级别升级
        ok4 = ok3 and z["start"] >= lo_date and close >= z["zd"]
        n4 = "30min 中枢 %.2f~%.2f（%s 起）%s" % (
            z["zd"], z["zg"], z["start"][:10],
            "" if z["start"] >= lo_date else "，但早于本次起点")
        if not ok3 and z["start"] >= lo_date and close >= z["zd"]:
            n4 += "；前序关未过"
    steps.append({"name": "30min 中枢", "ok": ok4, "note": n4})
    return {"lo": round(lo, 2), "lo_date": lo_date, "steps": steps,
            "done": sum(1 for s in steps if s["ok"])}


def ema(vals, n):
    k, out, e = 2.0 / (n + 1), [], vals[0]
    for v in vals:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def macd(closes):
    e12, e26 = ema(closes, 12), ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    return dif, dea, [2 * (a - b) for a, b in zip(dif, dea)]


def hist_area(hist, a, b, sign):
    return sum(x for x in hist[a:b + 1] if (x > 0) == (sign > 0))


def analyze(bars, name="", mode="range", max_bi=None):
    merged = merge_inclusion(bars)
    fx = attach_extreme(bars, merged, find_fx(merged))
    bis = build_bi(fx)
    dif, dea, hist = macd([b["c"] for b in bars])
    return {"name": name, "bars": bars, "bis": bis, "zs": build_zs(bis, mode, max_bi),
            "dif": dif, "dea": dea, "hist": hist, "mode": mode, "max_bi": max_bi}


def legs(level, direction):
    bars, bis = level["bars"], level["bis"]
    segs = [{"s": b["s"]["oi"], "e": b["e"]["oi"], "sp": b["s"]["price"],
             "ext": b["e"]["price"], "ongoing": False}
            for b in bis if b["dir"] == direction]
    if not bis:
        return segs

    # 2026-11-27：末端笔试穿校验。
    # 最后一笔之后若又创新低/新高，说明这个"已成立"的笔端已被后续走势否定：
    # 笔端延到极值那根并标 ongoing。否则会出现"笔已走完（≈一买）"连着几天
    # 挂在不断创新低的走势上（11-24~26 上证 / 创业板实测）。
    #
    # 2026-12-27：必须先把最后一笔延伸完，再用它的新端点生成反向“合成段”。
    # 旧版按方向各自延伸：legs("down") 知道末笔已延到 2704 的新低，legs("up")
    # 却仍旧从 2700 的 3809.53 起算，能凭空造出一段向上的“新 extreme”，
    # 回放 2025-10-13 上证会误报「上方力度双缩，减仓」。
    last_bi = bis[-1]
    last_oi = last_bi["e"]["oi"]
    last_px = last_bi["e"]["price"]
    ext_oi, ext_px = last_oi, last_px
    idxs = list(range(last_oi + 1, len(bars)))
    if idxs:
        if last_bi["dir"] == "down":
            k = min(idxs, key=lambda i: bars[i]["l"])
            if bars[k]["l"] < last_px:
                ext_oi, ext_px = k, bars[k]["l"]
        else:
            k = max(idxs, key=lambda i: bars[i]["h"])
            if bars[k]["h"] > last_px:
                ext_oi, ext_px = k, bars[k]["h"]

    if last_bi["dir"] == direction:
        if ext_oi != last_oi:
            last = segs[-1]
            last["ext"], last["e"], last["ongoing"] = ext_px, ext_oi, True
    else:
        idxs = list(range(ext_oi + 1, len(bars)))
        if idxs:
            if direction == "down":
                k = min(idxs, key=lambda i: bars[i]["l"])
                ext = bars[k]["l"]
            else:
                k = max(idxs, key=lambda i: bars[i]["h"])
                ext = bars[k]["h"]
            segs.append({"s": ext_oi, "e": k, "sp": ext_px,
                         "ext": ext, "ongoing": True, "syn": True})
    return segs


def leg_state(level, direction):
    segs = legs(level, direction)
    if len(segs) < 2:
        return None
    a, b = segs[-2], segs[-1]
    sign = -1 if direction == "down" else 1
    aa = hist_area(level["hist"], a["s"], a["e"], sign)
    ab = hist_area(level["hist"], b["s"], b["e"], sign)
    na, nb = max(1, a["e"] - a["s"] + 1), max(1, b["e"] - b["s"] + 1)
    # 同号柱根数：区间内几乎没有绿柱/红柱时，"面积缩小"是假象（DIF 已深负金叉）。
    # 2026-12-03：创业板本段 11 根只有 1 根绿柱，旧版却写"绿柱面积缩小 99%"。
    ha = [x for x in level["hist"][a["s"]:a["e"] + 1] if (x > 0) == (sign > 0)]
    hb = [x for x in level["hist"][b["s"]:b["e"] + 1] if (x > 0) == (sign > 0)]
    da = min(level["dif"][a["s"]:a["e"] + 1]) if direction == "down" else max(level["dif"][a["s"]:a["e"] + 1])
    db = min(level["dif"][b["s"]:b["e"] + 1]) if direction == "down" else max(level["dif"][b["s"]:b["e"] + 1])
    new_ext = (b["ext"] < a["ext"]) if direction == "down" else (b["ext"] > a["ext"])
    # 2026-12-03：面积按段长归一化，且同号柱少于 3 根时比较不可用（不再判"缩"）。
    area_valid = len(ha) >= 3 and len(hb) >= 3
    area_shrink = area_valid and (abs(ab) / nb) < (abs(aa) / na) * 0.85
    # 2026-12-03：DIF 方向按语义修正。down 段低点抬高=衰减；up 段高点降低=衰减。
    # 旧版统一用 abs()，把 up 段"DIF 抬高（动能增强）"误判成"力度双缩"（科创50 连挂 4 天减仓）。
    dif_shrink = (db > da) if direction == "down" else (db < da)
    return {"area_prev": round(aa, 1), "area_last": round(ab, 1),
            "area_prev_n": len(ha), "area_last_n": len(hb), "area_valid": area_valid,
            "dif_prev": round(da, 2), "dif_last": round(db, 2),
            "ext_prev": round(a["ext"], 2), "ext_last": round(b["ext"], 2),
            "seg_sp": round(b["sp"], 2), "seg_bars": nb,
            "new_extreme": new_ext,
            "area_shrink": area_shrink,
            "dif_shrink": dif_shrink,
            "ongoing": b["ongoing"]}


def last_leg(level):
    """最后一笔（含末端延伸）：起点/终点/是否走完/终点后又走了几根 K 线。"""
    if not level["bis"]:
        return None
    b = level["bis"][-1]
    seg = legs(level, b["dir"])[-1]
    bars = level["bars"]
    return {"dir": b["dir"], "s": bars[seg["s"]]["date"], "sp": round(seg["sp"], 2),
            "e": bars[seg["e"]]["date"], "ep": round(seg["ext"], 2),
            "ongoing": seg["ongoing"], "since": max(0, len(bars) - 1 - seg["e"])}


# ---------------- 判定 ----------------
def find_exit_start(level, dz):
    """中枢最后一笔走完之后的那一笔的终点下标（用于三买/三卖与回试计数）。"""
    idx = None
    for k, b in enumerate(level["bis"]):
        if b["e"]["date"] == dz["end"]:
            idx = k
    if idx is not None and idx + 1 < len(level["bis"]):
        return level["bis"][idx + 1]["e"]["oi"], idx + 1
    return dz["end_oi"] + 1, (idx + 1 if idx is not None else len(level["bis"]))


def retests(level, dz, pos, bis_idx):
    """离开中枢后，第几次回试。返回 (次数, 第一次的价位)。"""
    after = level["bis"][bis_idx + 1:] if bis_idx + 1 < len(level["bis"]) else []
    if pos == "below":
        pts = [b["e"]["price"] for b in after if b["dir"] == "up" and b["e"]["price"] < dz["zd"]]
    elif pos == "above":
        pts = [b["e"]["price"] for b in after if b["dir"] == "down" and b["e"]["price"] > dz["zg"]]
    else:
        pts = []
    return len(pts), (round(pts[0], 2) if pts else None)


def judge(level, m30, monthly, m5=None, bp_old=None, want=None):
    bars = level["bars"]
    close, date = bars[-1]["c"], bars[-1]["date"]
    out = {"close": close, "date": date}

    dz = level["zs"][-1] if level["zs"] else None
    if dz:
        pos = "above" if close > dz["zg"] else ("below" if close < dz["zd"] else "inside")
    else:
        pos, dz = "inside", {"zd": close, "zg": close, "start": date, "end": date, "end_oi": len(bars) - 2}
    out["zs"], out["pos"] = dz, pos

    exit_start, bis_idx = find_exit_start(level, dz)
    out["exit_date"] = bars[exit_start]["date"] if exit_start < len(bars) else None
    n_retest, first_retest = retests(level, dz, pos, bis_idx)
    out["retest_n"], out["retest_first"] = n_retest, first_retest
    out["sell3"] = first_retest if (pos == "below" and n_retest >= 1) else None
    out["buy3"] = first_retest if (pos == "above" and n_retest >= 1) else None

    after = bars[exit_start:]
    out["hi_after"] = round(max((b["h"] for b in after), default=close), 2)
    out["lo_after"] = round(min((b["l"] for b in after), default=close), 2)

    out["d_down"] = leg_state(level, "down")
    out["d_up"] = leg_state(level, "up")
    out["last_leg"] = last_leg(level)
    out["m_down"] = leg_state(m30, "down") if m30 and m30["bis"] else None
    out["m30_zs"] = m30["zs"] if (m30 and m30["zs"]) else []

    mz = monthly["zs"][-1] if monthly["zs"] else None
    out["monthly_zs"] = mz
    # 闸门口径：站上月线中枢上沿才算大级别转强（不是"跌破下沿"）。
    # 2026-11-24 备注：把"破位"改成"未转强"——价格在月线中枢内部属于大级别震荡，不叫破位。
    out["monthly_ok"] = (mz is None) or (close > mz["zg"])
    out["monthly_pos"] = ("无中枢" if mz is None
                          else ("上方" if close > mz["zg"] else ("下方" if close < mz["zd"] else "内")))

    # 2026-12-08：斐波那契改「日线最后一笔向上笔」。原来用月线最后一笔，实测离现价太远：
    # 创业板月线 0.382 距现价 +42%、科创 0.786 距 −25.8%、上证 0.786 距 −8.3%，
    # 挂进「关键位」表当买卖参考没有意义。30min 摆动级留在三层速览页（短期用 30min，
    # 主看板用日线，两级各管一段）。现价跌破这笔起点=本波全回吐，fib 位失效（valid=False）。
    ups = [b for b in level["bis"] if b["dir"] == "up"]
    fib = None
    if ups:
        u = ups[-1]
        lo, hi = u["s"]["price"], u["e"]["price"]
        if hi > lo:
            fib = {"lo": round(lo, 2), "hi": round(hi, 2),
                   "s": u["s"]["date"][:10], "e": u["e"]["date"][:10],
                   "r382": round(hi - (hi - lo) * 0.382, 2), "r500": round(hi - (hi - lo) * 0.5, 2),
                   "r618": round(hi - (hi - lo) * 0.618, 2), "r786": round(hi - (hi - lo) * 0.786, 2),
                   "ret": round((hi - close) / (hi - lo) * 100, 1),
                   "valid": close > lo}
    out["fib"] = fib
    out["ma20"] = round(sum(b["c"] for b in bars[-20:]) / 20, 2)
    out["light"], out["title"] = light_of_levels(level, dz, pos, out["d_down"], mz,
                                                 out["monthly_ok"], out["monthly_pos"])
    out["line"] = narrative(out, level)
    out["risk"] = risk_notes(out, level)

    # ---- 2026-11-24 新增：缺口 / 量价 / 新鲜度 / 中枢稳定性 / 级别梯 / 升级状态机 ----
    out["gaps"] = gaps(bars)
    out["vol"] = vol_state(bars)
    out["fresh"] = freshness(bars, want)
    out["stab"] = None if FAST else zs_stability(bars, mode=level.get("mode", "range"), max_bi=level.get("max_bi"))
    out["ladder"] = level_ladder(level, m30, m5)
    out["upgrade"] = upgrade_state(m5, m30)
    out["buy_points"] = merge_buy_state(buy_state(m30, m5, close), bp_old)
    out["verdict"] = verdict_of(out)
    out["title_struct"] = out.get("title")
    out["title"] = out["verdict"]["title"]
    out["action"] = action_of(out)
    out["m5_zs"] = m5["zs"] if (m5 and m5["zs"]) else []
    return out


# ---------------- 三类买卖点状态机（2026-12-11） ----------------
# 动机：旧版 verdict 每天按「收盘贴着哪条 30min 中枢边」重算触发价，
# 价格走一步说法换一套（12-08 写站上 3642.83 加仓，12-10 又改站上 3674.82）。
# 现在把 30min 一买/二买/三买做成固定结构位：
#   一买 = 本级别下跌趋势底背驰（创新低 + 面积缩 + 向下离开中枢）
#   二买 = 一买后回拉低点，必高于一买
#   三买 = 收盘站上当前中枢上沿后，5min 回抽不跌破上沿
# 一买/二买一旦成立就写死，只有收盘跌破才失效；中枢每天只作当日支撑/压力。
def _bp_load():
    p = os.path.join(SITE, "buy_points.json")
    if not os.path.exists(p):
        print("buy_points.json 缺失，本轮不发布（不能把买点状态当空重算）", file=sys.stderr)
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:  # noqa: BLE001
        print("buy_points.json 读不了：%s: %s；本轮不发布" % (type(e).__name__, e), file=sys.stderr)
        return None
    if not isinstance(data, dict):
        print("buy_points.json 结构不对（不是 dict），本轮不发布", file=sys.stderr)
        return None
    return data


def _write_json_atomic(path, obj):
    """先写同目录临时文件再 os.replace，避免写到一半留下坏 JSON。"""
    tmp = "%s.tmp-%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def buy_state(m30, m5, close):
    """返回 30min 三类买卖点状态；没有可用 30min 结构时返回 None。"""
    if not m30 or not m30.get("bis") or not m30.get("zs"):
        return None
    bars, zs = m30["bars"], m30["zs"]
    z = zs[-1]

    # 一买：近 30 个交易日（240 根 30min）最低点，且之后收盘已反弹 ≥2%（确认跌势结束）。
    # 只认「跌完的底」，不认还在创新低的下跌中继——后者每天会把一买往下拖。
    win = bars[-240:]
    k = min(range(len(win)), key=lambda i: win[i]["l"])
    i0 = len(bars) - len(win) + k
    b1_price, b1_date = round(win[k]["l"], 2), win[k]["date"][:10]
    b1 = {"price": b1_price, "date": b1_date} if close >= b1_price * 1.02 else None

    # 二买：一买后第一个 30min 向下笔的低点（必高于一买，且收盘在该低点上方）。
    # 用笔端点而不是 bars 低点：日内几根 K 线的回踩（如 11-27 下午 3572.99）级别不够，不算二买。
    b2 = None
    if b1:
        cands = [b for b in m30["bis"] if b["dir"] == "down"
                 and b["e"]["oi"] > i0 and b["e"]["price"] > b1_price]
        if cands:
            bb = min(cands, key=lambda b: b["e"]["price"])
            if close >= bb["e"]["price"]:
                b2 = {"price": round(bb["e"]["price"], 2),
                      "date": bars[bb["e"]["oi"]]["date"][:10]}

    zs_cur = {"zd": round(z["zd"], 2), "zg": round(z["zg"], 2),
              "start": z["start"][:10], "end": z["end"][:10]}
    if not b1:
        return {"zs_cur": zs_cur, "b1": None, "b2": None,
                "b3": {"status": "waiting_break", "zd": zs_cur["zd"], "zg": zs_cur["zg"],
                       "price": None, "date": None},
                # 2026-12-27：早退也必须带 close。merge_buy_state 靠它判断旧一买
                # 是否被跌破；缺 close 会被当 0，旧 b1 被错误清掉（创业板 12-25）。
                "close": round(close, 2)}

    zg, zd = zs_cur["zg"], zs_cur["zd"]
    b3 = {"status": "waiting_break", "zg": zg, "zd": zd, "price": None, "date": None}
    if close > zg:
        retest = None
        if m5 and m5.get("bis") and m5.get("bars"):
            # 2026-12-16：从当前 30min 中枢的结束日往后找回抽，而不是只看“今天”。
            # 突破日之后的 5min 下笔如果次日才确认，旧逻辑会永久漏掉三买。
            since = z["end"][:10]
            mb = [s for s in legs(m5, "down") if not s.get("syn")
                  and m5["bars"][s["e"]]["date"][:10] >= since]
            if mb:
                retest = {"price": round(mb[-1]["ext"], 2),
                          "date": m5["bars"][mb[-1]["e"]]["date"][:10]}
        if retest and retest["price"] > zg:
            b3 = {"status": "done", "zg": zg, "zd": zd, **retest}
        else:
            b3 = {"status": "waiting_retest", "zg": zg, "zd": zd, "price": None, "date": None}

    return {"zs_cur": zs_cur,
            "b1": {k: v for k, v in b1.items() if k != "e"},
            "b2": b2, "b3": b3, "close": round(close, 2)}


def merge_buy_state(bp, old):
    """一买/二买写死：旧值没被收盘跌破就沿用，避免每天重算换价。"""
    if not bp:
        return None
    close = bp.get("close", 0)
    ob = old or {}
    o1, o2 = ob.get("b1"), ob.get("b2")
    if o1 and o1.get("price"):
        if close >= o1["price"]:
            bp["b1"] = o1
            if o2 and o2.get("price"):
                # 旧二买只在收盘跌破时作废；旧二买为空时不能把当天新算出的 b2
                # 抹成 None（旧版 else 无条件置 None，二买一旦失效就再也写不进来）。
                bp["b2"] = o2 if close >= o2["price"] else None
        # 收盘跌破一买：旧一买作废，用本次新算的结果
    # 三买旧值只在“同一个 30min 中枢”内沿用；中枢换了（zg/zd 变了）旧的三买
    # 不能挂在新中枢头上（重放过：11-30 的旧 b3.done 一直残留到 12-22）。
    ob3 = ob.get("b3") or {}
    cur = bp.get("zs_cur") or {}
    if (ob3.get("status") == "done" and close >= ob3.get("zg", 1e9)
            and ob3.get("zg") == cur.get("zg") and ob3.get("zd") == cur.get("zd")):
        bp["b3"] = ob3
    return bp


def _upper_zone(close, zs_list):
    """现价**上方最近**的中枢（下沿 > close）。没有则返回 None。

    为什么不能直接拿 zs[-2]：价格可能已经站到所有近期中枢之上（科创50 11-30 就是），
    这时 zs[-2] 在下方，把它当压力带会得出"已进压力带"这种反向结论。
    """
    cand = [z for z in zs_list if z["zd"] > close]
    if not cand:
        return None
    return min(cand, key=lambda z: z["zd"])


def _lower_zone(close, zs_list):
    """现价**下方最近**的中枢（上沿 < close），按时间倒序取第一个。没有则 None。

    2026-12-08 新增。动机：决策带只给了「站上 X 才看」，用户问「跌破哪个位置
    该看下面哪个中枢」却答不出来——B 路径甚至写「当前没有下方承接位」。
    下方中枢的上沿是第一道承接、下沿才是结构失效；两者必须一起给。

    注意不能按「上沿最高」取：科创50 现价 1328.37，半年前有个 1265.53~1302.77
    的老中枢上沿 1302.77 比近期 1256.53~1277.34 更高，但那个中枢早已失效。
    中枢必须按时间先后找最近的一个。
    """
    for z in reversed(zs_list):
        if z["zg"] < close:
            return z
    return None


def _zone_containing(close, zs_list):
    """现价正落在其中的最近 30min 中枢（按时间倒序）。

    2026-12-27：跌破当前中枢后，价格可能已经跌进更早的 30min 中枢。
    这时 zg 不再 < close，旧 _lower_zone 找不到它；不能再把刚跌破的
    当前中枢下沿当“下方承接”（3606.47 会变成“看 3606.47”的同价废话）。
    """
    for z in reversed(zs_list):
        if z["zd"] <= close <= z["zg"]:
            return z
    return None


def _below_level(j, below):
    """现价下方最近的结构位：30min 买卖点低点 / 日线中枢下沿。没有则 None。"""
    cands = []
    bp = j.get("buy_points") or {}
    for k in ("b1", "b2"):
        p = (bp.get(k) or {}).get("price")
        if p and p < below:
            cands.append(float(p))
    dz = (j.get("zs") or {}).get("zd")
    if dz and dz < below:
        cands.append(float(dz))
    return round(max(cands), 2) if cands else None


def verdict_of(j):
    """把结构素材压成一句决策：级别 + 结论 + 触发价 + 失效价 + 仓位。

    2026-12-01 新增。动机：旧版「标题（灯的结构描述）」与「动作卡」各自独立生成，
    会互相打架（11-30 实例：科创50 标题写「上方力度双缩，减仓」，动作卡写「轻仓试探」）。
    现在两者都从本函数出，方向由 dir 单点决定；main() 里还有一致性闸门兜底。

    旧版另有一个实质错误：把 5min 升级起点价当作「止损」（上证 3455.04 距 3674 是
    −5.97%，科创50 1156.57 距 1422 是 −18.66%，根本不能当交易止损）。这里改为取
    30min 当前中枢下沿作失效价，并单独给出 trigger（向上触发）与 add_zone（回踩加仓）。
    """
    close = j["close"]
    light = j.get("light")
    m30 = j.get("m30_zs") or []
    cur = m30[-1] if m30 else None
    up = j.get("upgrade") or {}
    lo = up.get("lo")
    done = up.get("done") or 0
    dd = j.get("d_down") or {}

    invalid = round(cur["zd"], 2) if cur else round((j.get("zs") or {}).get("zd", 0), 2)
    add = round(cur["zg"], 2) if cur else None
    upper = _upper_zone(close, m30)

    def mk(level, d, act, title, call, size, trigger=None, why="", inv=None, addz=None, down=None):
        return {"level": level, "dir": d, "act": act, "title": title, "call": call, "size": size,
                "trigger": trigger,
                "invalidate": invalid if inv is None else inv,
                "add_zone": add if addz is None else addz, "why": why,
                "buy": False, "down_zs": down}

    if light == "green":
        # 2026-12-03：绿档的 A 触发取"上方中枢下沿/当前 30min 上沿"中更近者（与关键位同源），
        # B 承接取 30min 中枢下沿（真正的回踩加仓位），失效取日线中枢上沿。
        if cur:
            dzg = (j.get("zs") or {}).get("zg") or cur["zd"]
            g_inv = round(min(cur["zd"] * 0.997, dzg), 2)
            g_trig = round(cur["zg"], 2)
            # 2026-12-04：上方中枢下沿必须 >= 当前 30min 上沿才算"上方"。
            # 旧逻辑取 min(当前上沿, 上方下沿)，会把旧中枢下沿（科创 1389.99）当成
            # 突破位，可它落在当前中枢（1375.51~1414.90）内部——站上它仍在中枢里。
            if upper and upper["zd"] >= g_trig:
                g_trig = round(upper["zd"], 2)
            v = mk("日线", "bull", "持有 / 回踩加", "中枢上方，持有",
                   "价格在日线中枢上方，结构未坏；30min 中枢 %.2f~%.2f" % (cur["zd"], cur["zg"]),
                   "持有；回踩 %.2f 不破可加，收盘破 %.2f 撤" % (cur["zd"], g_inv),
                   g_trig, "日线中枢上方", inv=g_inv, addz=round(cur["zd"], 2))
            # 2026-12-11：绿档也统一口径——中枢上沿只算「转强」，不追；加仓只认回踩下沿不破。
            v["say"] = ("日线中枢上方持有；30min 中枢 %.2f~%.2f，回踩下沿 %.2f 不破才加，"
                        "收盘破 %.2f 撤。" % (cur["zd"], cur["zg"], cur["zd"], g_inv))
            v["achip"] = ("A(30min) 站上 %.2f 只算转强，不追；回踩 %.2f 不破才加 1/3"
                          % (g_trig, cur["zd"]))
            v["bchip"] = "B 回踩 %.2f 不破可加，收盘破 %.2f 撤" % (cur["zd"], g_inv)
            return v
        return mk("日线", "bull", "持有 / 回踩加", "中枢上方，持有",
                  "价格在日线中枢上方，结构未坏", "持有；回踩中枢上沿可加", add, "日线中枢上方")
    if light == "red":
        reason = j.get("title") or "日线红"
        mz = j.get("monthly_zs") or {}
        monthly_break = (j.get("monthly_pos") == "下方")
        daily_zd = (j.get("zs") or {}).get("zd")
        low = _lower_zone(close, m30) if m30 else None

        # 2026-12-17：红灯不给买入触发，但必须给“什么价位才需要改主意”。
        # 只写“空仓”会让主面板表头的“触发·失效”落空（创业板 12-16 实例）。
        watch_bits = []
        if cur:
            if close < cur["zd"]:
                watch_bits.append("回 30min 下沿 %.2f 才看" % cur["zd"])
            elif close <= cur["zg"]:
                watch_bits.append("观察 30min 上沿 %.2f（收盘站上且5min回抽不破）" % cur["zg"])
            else:
                watch_bits.append("跌破 30min 上沿 %.2f 才转弱" % cur["zg"])
        if monthly_break and mz:
            watch_bits.append("转强 月线 %.2f（收盘）" % mz["zd"])
        elif daily_zd:
            watch_bits.append("转强 日线 %.2f（收盘）" % daily_zd)
        if cur and close > cur["zd"]:
            if low:
                watch_bits.append("破 30min %.2f 看 %.2f~%.2f" % (cur["zd"], low["zd"], low["zg"]))
            else:
                watch_bits.append("破 30min %.2f" % cur["zd"])
        elif low:
            watch_bits.append("下方 %.2f~%.2f" % (low["zd"], low["zg"]))
        watch = "｜".join(watch_bits)

        v = mk("日线", "bear", "空仓等", "空仓等，不接",
               reason + ("；" + watch if watch else ""), "空仓", None, reason)
        v["say"] = reason + "。"
        v["watch"] = watch
        if mz:
            mpos = j.get("monthly_pos") or ""
            pos_cn = {"上方": "价格在其上方", "下方": "价格在其下方",
                      "内": "价格在中枢内"}.get(mpos, mpos)
            v["note"] = ("月线中枢 %.2f~%.2f（%s）" % (mz["zd"], mz["zg"], pos_cn)
                         + ("；月线破位是大级别一票否决。" if monthly_break
                            else "；红灯来自日线，不是月线破位。"))
        else:
            v["note"] = "红灯来自日线。" if not monthly_break else "月线破位，大级别一票否决。"
        return v

    # 2026-12-11：30min 三类买卖点优先。买点写死、中枢只作当日支撑/压力，
    # 不再每天按「收盘贴着哪条边」重算触发价——旧版一天一个说法，用户无法执行。
    bp = j.get("buy_points")
    if light == "amber" and bp and (bp.get("zs_cur") or {}).get("zg"):
        z = bp["zs_cur"]
        zd, zg = z["zd"], z["zg"]
        b1, b2, b3 = bp.get("b1"), bp.get("b2"), bp.get("b3") or {}
        fixed = []
        if b1:
            fixed.append("30min 一买 %.2f（%s）已过" % (b1["price"], b1["date"]))
        if b2:
            fixed.append("30min 二买 %.2f（%s）已过" % (b2["price"], b2["date"]))
        if b3.get("status") == "done" and b3.get("price"):
            fixed.append("30min 三买 %.2f（%s）已确认" % (b3["price"], b3.get("date") or ""))
        fixed_s = "；".join(fixed) or "30min 一买尚未确认"
        inv = (round(b2["price"], 2) if (b2 and b2.get("price") and b2["price"] < close)
               else round(zd * 0.997, 2))
        zs_txt = "当日 30min 中枢 %.2f~%.2f" % (zd, zg)
        if close < zd:
            zs_all = j.get("m30_zs") or []
            low = _lower_zone(close, zs_all)
            held = None if low else _zone_containing(close, zs_all)
            if low:
                sup = round(low["zg"], 2)
                inv2 = round(low["zd"], 2)
                sup_txt = "下方承接 %.2f / 失效 %.2f" % (sup, inv2)
                btail = "先看下方 %.2f" % sup
            elif held:
                # 2026-12-27：已经跌进更早的中枢内部，下一道看该中枢下沿。
                # 旧版在这里把 low=None 兜底成 zd，造成「跌破 3606.47，看 3606.47」。
                # 这里下沿就是防守位（跌破就走坏），不能把失效位再退到 3455.04：
                # 那等于让原来“破 3565.59 走坏”的规则临阵放宽 110 点。
                sup = round(held["zd"], 2)
                below = _below_level(j, sup)
                act = "跌破 %.2f，已进下方 %.2f~%.2f 中枢" % (zd, held["zd"], held["zg"])
                ttl = "跌破当日中枢 %.2f，看 %.2f" % (zd, sup)
                size = "空仓等；%.2f 不破再谈，收盘破 %.2f 走坏" % (sup, sup)
                sup_txt = "已进入下方 30min 中枢 %.2f~%.2f，下沿 %.2f 跌破就走坏" % (
                    held["zd"], held["zg"], sup)
                call = "；".join([fixed_s, zs_txt + " 已跌破（%s）" % sup_txt])
                v = mk("30min", "idle", act, ttl, call, size, None,
                       "跌破当日中枢下沿", inv=sup, addz=None)
                v["add_zone"] = None   # 已在中枢内部，不设“回踩加仓位”；下沿只是防守位
                v["say"] = ("跌破当日中枢下沿 %.2f，已进入下方 30min 中枢 %.2f~%.2f；"
                            "下沿 %.2f 跌破就走坏。" % (zd, held["zd"], held["zg"], sup))
                v["watch"] = ("下方 30min 中枢 %.2f~%.2f（已进入）｜收盘破 %.2f 走坏%s"
                              % (held["zd"], held["zg"], sup,
                                 ("｜再破看 %.2f" % below) if below else ""))
                v["note"] = fixed_s + "；跌破中枢下沿后已进入下方中枢；下沿是防守位，不是新的买点。"
                return v
            else:
                # 下方真的没有 30min 中枢了：不猜底，也不拿刚跌破的下沿冒充支撑。
                act = "跌破 %.2f，下方无 30min 中枢承接" % zd
                ttl = "跌破当日中枢 %.2f，下方无 30min 中枢" % zd
                size = "空仓等底分型；站回 %.2f 再谈" % zd
                call = "；".join([fixed_s, zs_txt + " 已跌破；下方已无 30min 中枢承接，不猜底"])
                v = mk("30min", "idle", act, ttl, call, size, None,
                       "跌破当日中枢下沿", inv=None, addz=None)
                v["say"] = "跌破当日中枢下沿 %.2f；下方已无 30min 中枢承接，等底分型，不接飞刀。" % zd
                v["watch"] = "下方无 30min 中枢承接｜站回 %.2f 才看" % zd
                v["note"] = fixed_s + "；跌破中枢下沿后下方已无 30min 中枢，不猜底。"
                return v
            act = "跌破 %.2f，等回踩 %.2f 不破" % (zd, sup)
            ttl = "跌破当日中枢 %.2f，看 %.2f" % (zd, sup)
            size = "空仓等回踩 %.2f 不破再谈；收盘破 %.2f 走坏" % (sup, inv2)
            call = "；".join([fixed_s, zs_txt + " 已跌破（%s）" % sup_txt])
            v = mk("30min", "idle", act, ttl, call, size, round(sup, 2),
                   "跌破当日中枢下沿", inv=inv2, addz=round(sup, 2))
            v["say"] = "跌破当日中枢下沿 %.2f，等回踩承接 %.2f 不破再谈。" % (zd, sup)
            v["achip"] = "A(30min) 回踩承接：%.2f 不破再谈，收盘破 %.2f 走坏" % (sup, inv2)
            v["bchip"] = "B 当日中枢 %.2f~%.2f 已跌破：%s" % (zd, zg, btail)
            v["note"] = fixed_s + "；跌破中枢下沿，原中枢内盘整结构走坏。"
            return v
        if close <= zg:
            act = "盘整不参与，等站上 %.2f 回抽不破" % zg
            ttl = "当日中枢内，等三买"
            size = ("空仓等三买；已持二买仓的，收盘跌破 %.2f 才撤" % b2["price"]) if b2 else "空仓等三买"
            call = "；".join([fixed_s, zs_txt + "；现价 %.2f 在中枢内=盘整，第16课不参与" % close,
                             "三买条件：收盘站上 %.2f 且 5min 回抽不破 %.2f" % (zg, zg)])
            v = mk("30min", "idle", act, ttl, call, size, zg, "中枢内盘整", inv=inv, addz=zd)
            v["say"] = "现价 %.2f 在当日中枢 %.2f~%.2f 内=盘整；不追，等站上 %.2f 且 5min 回抽不破。" % (
                close, zd, zg, zg)
            v["achip"] = ("A(30min) 三买：收盘站上 %.2f 且 5min 回抽不破，才加 1/3；"
                          "新仓收盘跌破 %.2f 转弱" % (zg, zd))
            v["bchip"] = ("B 当日中枢 %.2f~%.2f：站上 %.2f 转强、跌破 %.2f 转弱"
                          % (zd, zg, zg, zd)
                          + ("；二买 %.2f 跌破则二买失效" % b2["price"] if b2 else ""))
            v["note"] = fixed_s + "；中枢内=盘整，不参与；等三买或等回踩下方中枢上沿。"
            return v
        if b3.get("status") == "done" and b3.get("price") and b3.get("zg") == zg:
            # 2026-12-27：buy_state 已判三买（5min 回抽不破上沿），但旧 verdict 从不读
            # b3.status，永远回“等回抽”、mk 的 buy 永远 False。三买已确认时要说人话。
            ret = round(b3["price"], 2)
            rd = b3.get("date") or ""
            act = "可买：三买已确认（回抽 %.2f 不破 %.2f）" % (ret, zg)
            ttl = "三买已确认：回抽 %.2f 不破 %.2f" % (ret, zg)
            size = "首笔 1/3 仓；收盘跌回 %.2f 三买失效" % zg
            call = "；".join([fixed_s, zs_txt + " 已站上；5min 回抽 %.2f（%s）不破上沿 %.2f，三买确认" % (
                ret, rd, zg)])
            v = mk("30min", "idle", act, ttl, call, size, zg, "三买确认", inv=inv, addz=zg)
            v["say"] = "三买已确认：5min 回抽 %.2f 不破 %.2f，首笔可买 1/3；收盘跌回 %.2f 下方三买失效。" % (
                ret, zg, zg)
            v["achip"] = "A(30min) 三买已确认：5min 回抽 %.2f 不破 %.2f，首笔可买 1/3" % (ret, zg)
            v["bchip"] = "B 三买失效条件：收盘跌回 %.2f 下方（原中枢上沿）" % zg
            v["note"] = fixed_s + "；5min 回抽不破上沿，三买已确认，首笔 1/3 仓。"
            v["buy"] = True
            return v
        act = "等 5min 回抽不破 %.2f 再加 1/3" % zg
        ttl = "站上 %.2f，等回抽确认三买" % zg
        size = "收盘站上 %.2f，5min 回抽不破 %.2f 才加 1/3" % (zg, zg)
        call = "；".join([fixed_s, zs_txt + "；现价 %.2f 已站上上沿，三买等回抽不破" % close])
        v = mk("30min", "idle", act, ttl, call, size, zg, "站上中枢上沿", inv=inv, addz=zg)
        v["say"] = "已站上 %.2f，等 5min 回抽不破 %.2f 再加。" % (zg, zg)
        v["achip"] = ("A(30min) 三买确认：5min 回抽不破 %.2f 加 1/3；"
                      "新仓收盘跌破 %.2f 转弱" % (zg, zd))
        v["bchip"] = "B 站上 %.2f 但回抽跌破 %.2f 就还不算三买，别追" % (zg, zg)
        v["note"] = fixed_s + "；已站上中枢上沿，等次级别回抽不破再加。"
        return v

    pieces = []
    if lo and done >= 3:
        pieces.append("30min 一买 %.2f 已成立" % lo)
    if dd and not dd.get("dif_shrink"):
        pieces.append("日线 DIF 仍创新低、日线一买未成立")

    if upper:
        # 2026-12-04：现价跌到 30min 当前中枢下沿之下时，旧逻辑把「上方中枢下沿」当触发、
        # 又把「当前中枢下沿」当失效，两者同值/反了，被方向闸门拦下、页面停更
        # （上证 3642.83=3642.83、创业板 2458.01<2459.68、科创 1361.19=1361.19）。
        # 此时中枢下沿是头顶压力、不是脚下支撑：触发=站回当前中枢下沿，
        # 失效=现价下方最近的结构位（日线中枢下沿/前一个 30min 中枢下沿/本段下跌低点）。
        if cur and close < cur["zd"]:
            trig = round(cur["zd"], 2)
            # 2026-12-08：下方中枢优先。旧版只挑日线中枢下沿/上一个中枢下沿，
            # 上证挑到 3574.27——可它落在下方 30min 中枢 3565.59~3585.22 内部，
            # 跌破它只是「进了中枢」，不是结构坏；真正的失效是中枢下沿 3565.59。
            # 同时把 B 路径承接位补成该中枢上沿（旧版写「当前没有下方承接位」，是事实错误）。
            low = _lower_zone(close, m30)
            down = None
            sup2 = None
            if low:
                down = {"zd": round(low["zd"], 2), "zg": round(low["zg"], 2),
                        "start": low["start"][:10], "end": low["end"][:10]}
                inv2 = down["zd"]
                sup2 = down["zg"]
                nxt = _lower_zone(down["zd"] - 0.01, m30)
                if nxt:
                    down["next"] = "30min 中枢 %.2f~%.2f" % (nxt["zd"], nxt["zg"])
            else:
                cand = []
                dz = (j.get("zs") or {}).get("zd")
                if dz and dz < close:
                    cand.append(round(dz, 2))
                for r in (j.get("ladder") or {}).get("rows") or []:
                    if r.get("name") == "30min" and r.get("pzd") and r["pzd"] < close:
                        cand.append(round(r["pzd"], 2))
                ep = (j.get("last_leg") or {}).get("ep")
                if ep and ep < close:
                    cand.append(round(ep, 2))
                inv2 = max(cand) if cand else None
            act = "不追，等站上 %.2f" % trig
            ttl = "30min 中枢下方，等站回 %.2f" % trig
            if down:
                # 跌破路径交给 verdict.py 的 B chip 渲染，这里不再重复（同页同一句话
                # 出现两次以上，用户会不知道该信哪一处）。
                size = "反弹仓 ≤ 趋势仓一半；收盘站上 %.2f 才加 1/3" % trig
                call2 = "下方最近 30min 中枢 %.2f~%.2f（上沿 %.2f 是承接、下沿 %.2f 是失效）" % (
                    down["zd"], down["zg"], sup2, down["zd"])
            else:
                size = "反弹仓 ≤ 趋势仓一半；收盘站上 %.2f 才加 1/3" % trig
                if inv2:
                    size += "；收盘破 %.2f 结构走坏" % inv2
                call2 = "下方无 30min 中枢，失效按最近结构位 %.2f" % (inv2 or 0)
            return mk("30min", "idle", act, ttl,
                      "；".join(pieces + ["现价在 30min 中枢（%.2f~%.2f）下方 %.2f%%，中枢下沿是上方压力"
                                          % (cur["zd"], cur["zg"], (cur["zd"] - close) / close * 100),
                                         call2]),
                      size, trig, "30min 中枢下方",
                      inv=inv2, addz=(sup2 if sup2 else trig), down=down)

        gap = upper["zd"] - close
        pct = gap / close * 100
        trig = round(upper["zd"], 2)
        band = "上方中枢（%.2f~%.2f）" % (upper["zd"], upper["zg"])
        if close >= upper["zd"]:
            return mk("30min", "bear", "不追（已进压力带）", "已进压力带，不追",
                      "；".join(pieces + ["已进入" + band]),
                      "反弹仓 ≤ 趋势仓一半；带内不加，站上 %.2f 才谈升级" % upper["zg"],
                      round(upper["zg"], 2), "价格已在压力带内")
        if pct <= 1.0:
            # 2026-12-03：动作按"加仓位在现价哪一侧"生成。旧版一律写"等回踩 add"，
            # 但贴压力时 add（30min 中枢上沿）在现价上方，不是回踩位。
            if add and add < close:
                act = "不追，等回踩 %.0f" % add
                ttl = "贴压力 %.2f，等回踩 %.0f" % (upper["zd"], add)
                size = "反弹仓 ≤ 趋势仓一半；回踩 %.2f 不破才加" % add
            else:
                act = "不追，等站上 %.2f" % trig
                ttl = "贴压力 %.2f，等站上" % upper["zd"]
                size = "反弹仓 ≤ 趋势仓一半；收盘站上 %.2f 才加 1/3" % trig
            return mk("30min", "bear", act, ttl,
                      "；".join(pieces + ["贴%s下沿 %.2f（差 %.2f 点 / %.2f%%）" % (band, upper["zd"], gap, pct)]),
                      size, trig, "距%s下沿 %.2f%%" % (band, pct))
        if add and add < close:
            act = "等回踩 %.0f" % add
            ttl = "距上方中枢 %.2f%%" % pct
            size = "反弹仓 ≤ 趋势仓一半；回踩 %.2f 不破才加" % add
        else:
            act = "等站上 %.2f" % trig
            ttl = "距上方中枢 %.2f%%（未到）" % pct
            size = "站上 %.2f 收盘才加 1/3；站不上就在中枢内不动" % trig
        # 2026-12-04：现价贴着当前 30min 中枢下沿（≤0.5%）时，动作行必须给近端风险。
        # 否则"等站上 2548"离现价 3.39%，用户看不到脚下 2459.68 才是明天要守的线。
        if invalid and close <= invalid * 1.005:
            act = "贴下沿：收盘破 %.2f 空仓等" % invalid
            ttl = "贴 30min 下沿 %.2f（差 %.2f%%）" % (invalid, (close / invalid - 1) * 100)
            size = "收盘破 %.2f 不接；站上 %.2f 才加 1/3" % (invalid, trig)
        return mk("30min", "idle", act, ttl,
                  "；".join(pieces + ["距%s下沿 %.2f 还有 %.2f%%" % (band, upper["zd"], pct)]),
                  size, trig, "距压力还有 %.2f%%" % pct)

    # 上方没有中枢 = 已站上所有近期中枢，中枢在向上移动
    return mk("30min", "idle", "回踩 %.2f 不破可持有" % (add or invalid),
              "已站上所有近期中枢",
              "；".join(pieces + ["上方无参照中枢，30min 中枢已在上移"]),
              "反弹仓 ≤ 趋势仓一半；回踩 %.2f 不破可持有，破 %.2f 撤" % (add or invalid, invalid),
              None, "上方无参照中枢")


def consistency(j):
    """方向闸门：灯 / 动作 / 触发失效价必须自洽。返回 None 表示一致。"""
    light = j.get("light")
    v = j.get("verdict") or {}
    d = v.get("dir")
    act = (j.get("action") or {}).get("k", "")
    if light == "red" and d != "bear":
        return "红灯却给了 %s 类动作（%s）" % (d, act)
    if light == "green" and d != "bull":
        return "绿灯却给了 %s 类动作（%s）" % (d, act)
    if light == "amber" and d == "bull":
        return "黄灯却给了买入类动作（%s）" % act
    if "止损" in act:
        return "动作里仍出现「止损」字样（%s），应改为失效价字段" % act
    t, i = v.get("trigger"), v.get("invalidate")
    if t and i and t <= i:
        return "触发价 %.2f 不高于失效价 %.2f，区间反了" % (t, i)
    if v.get("add_zone") and i and v["add_zone"] <= i:
        return "加仓位 %.2f 低于失效价 %.2f" % (v["add_zone"], i)
    if v.get("buy") and not str(v.get("act") or "").startswith(("可买", "加仓")):
        return "buy 标记与动作不一致（%s）" % (v.get("act") or "")
    return None


def action_of(j):
    """兼容入口：动作卡改为从 verdict 派生，避免与标题二次生成后打架。"""
    v = j.get("verdict") or {}
    return {"k": v.get("act") or "—", "why": v.get("why") or ""}


def light_of_levels(level, dz, pos, dd, mz, monthly_ok, monthly_pos="内"):
    # 大级别只在"跌破月线中枢下沿"时一票否决（真破位）。
    # 价格停在月线中枢内部＝大级别震荡，交给日线结构判灯，只在"月线（大级别）"那行说明。
    # 2026-11-24 修订：旧版用"跌破上沿"当破位，与"中枢内震荡"混淆；若让"内部"也覆盖信号灯，
    # 信号会长期卡在黄灯（实测上证 80% 的交易日落在月线中枢内）。
    if mz is not None and monthly_pos == "下方":
        return "red", "月线破位，宁可空仓"
    if pos == "below":
        if dd and dd["new_extreme"] and dd["dif_shrink"] and dd["area_shrink"] and not dd["ongoing"]:
            return "amber", "力度双缩且笔已走完（≈一买）"
        if dd and dd["new_extreme"] and dd["dif_shrink"]:
            return "amber", "下跌在减速，等底分型"
        if dd and dd["new_extreme"] and dd["area_shrink"]:
            # DIF 还在创新低时，单看绿柱面积缩小不足以叫"减速"，措辞降一档
            return "amber", "面积缩小但 DIF 仍走低（减速待确认）"
        if dd and not dd["new_extreme"]:
            # 2026-12-17：没有创新低 ≠ 下跌未减速。DIF 抬高（创业板 12-16 -155.7→-60.3）
            # 只是“更高低点”，底背驰还没有比较对象；红灯原因应写“未确认”，别写“未减速”。
            return "red", "日线中枢下方，未创新低，底背驰未确认"
        if dd:
            return "red", "下跌未减速，空仓等"
        return "red", "日线中枢下方，底背驰未确认"
    if pos == "inside":
        return "amber", "中枢震荡，等方向"
    du = leg_state(level, "up")
    if du and du["new_extreme"] and (du["dif_shrink"] or du["area_shrink"]):
        return "amber", "上方力度双缩，减仓"
    return "green", "中枢上方，持有"


def light_of_bars(bars):
    lv = analyze(bars, mode="endpoint", max_bi=9)
    if not lv["zs"]:
        return None
    dz = lv["zs"][-1]
    close = bars[-1]["c"]
    pos = "above" if close > dz["zg"] else ("below" if close < dz["zd"] else "inside")
    mo = analyze(to_monthly(bars), mode="endpoint", max_bi=9)
    mz = mo["zs"][-1] if mo["zs"] else None
    ok = (mz is None) or (close > mz["zg"])
    mpos = ("无中枢" if mz is None
            else ("上方" if close > mz["zg"] else ("下方" if close < mz["zd"] else "内")))
    return light_of_levels(lv, dz, pos, leg_state(lv, "down"), mz, ok, mpos)[0]


def narrative(j, level):
    dz, pos = j["zs"], j["pos"]
    where = {"above": "上方", "below": "下方", "inside": "内"}[pos]
    s = "日线在 %.0f~%.0f 中枢%s" % (dz["zd"], dz["zg"], where)
    if j.get("sell3"):
        s += "；离开后反弹第一次只到 %.2f（三卖）" % j["sell3"]
        if j["retest_n"] > 1:
            s += "，现已第 %d 次回试" % j["retest_n"]
    if j.get("buy3"):
        s += "；离开后回踩第一次到 %.2f（三买）" % j["buy3"]
        if j["retest_n"] > 1:
            s += "，现已第 %d 次回试" % j["retest_n"]
    s += "。"
    dd = j["d_down"]
    if dd:
        # 2026-12-03：起点用本段起点（seg_sp），不再拿上一段低点当"本轮起点"。
        # 旧文案"本轮下跌 3574→3455"会让读者以为本段从 3574 开跌；科创50 更写成 1132→1157（上升）。
        sp = dd.get("seg_sp", dd["ext_prev"])
        if dd["new_extreme"]:
            s += "本段下跌 %.0f→%.0f（前低 %.0f）：" % (sp, dd["ext_last"], dd["ext_prev"])
            if dd["dif_shrink"] and dd["area_shrink"]:
                s += "价新低、DIF 抬高（%.1f→%.1f）、绿柱面积缩小" % (dd["dif_prev"], dd["dif_last"])
            elif dd["dif_shrink"]:
                s += "价新低、DIF 抬高（%.1f→%.1f），面积未缩（背驰待确认）" % (dd["dif_prev"], dd["dif_last"])
            elif dd["area_shrink"]:
                s += "价新低、绿柱面积缩小但 DIF 仍走低（%.1f→%.1f，减速待确认）" % (dd["dif_prev"], dd["dif_last"])
            else:
                s += "价新低、DIF 与面积都没缩（%.1f→%.1f，比前段更猛）" % (dd["dif_prev"], dd["dif_last"])
        else:
            s += "本段下跌 %.0f→%.0f，未破前低 %.0f：" % (sp, dd["ext_last"], dd["ext_prev"])
            s += "DIF 抬高（%.1f→%.1f）" % (dd["dif_prev"], dd["dif_last"]) if dd["dif_shrink"] else "DIF 也走低（%.1f→%.1f）" % (dd["dif_prev"], dd["dif_last"])
        s += "；这一笔还没走完。" if dd["ongoing"] else "；这一笔已走完。"
    if j["m30_zs"]:
        z = j["m30_zs"][-1]
        s += "30 分钟最后中枢 %.0f~%.0f。" % (z["zd"], z["zg"])
    return s


def risk_notes(j, level):
    """把第16课、第20课的退出规则变成可触发的提示。"""
    notes = []
    dz, pos = j["zs"], j["pos"]
    if j.get("buy3"):
        # 三买后是否已走出第二个同级别中枢（成趋势）
        zs_after = [z for z in level["zs"] if z["start_oi"] > dz["end_oi"]]
        if len(zs_after) == 0:
            notes.append(("第20课", "三买之后还没有走出第二个同级别中枢（未成趋势）——一旦反弹走成盘整，按规则在盘整高点出掉。"))
    if pos == "inside" and j.get("retest_n", 0) == 0:
        notes.append(("第16课", "价格回到中枢内＝盘整。若你在前一笔买点入场，按规则应当退出（盘整不参与，且盘整后有一半概率继续下跌）。"))
    if j["d_down"] and j["d_down"]["ongoing"] and not j["d_down"]["dif_shrink"]:
        notes.append(("第16课", "跌势未尽的风险尚未排除：这一段下跌 DIF 还在走低，不满足'跌势已尽'的前提。"))
    dd = j["d_down"] or {}
    if dd and dd.get("new_extreme") and dd.get("dif_shrink") and dd["ongoing"]:
        notes.append(("第16课", "力度已衰减但笔未走完（缺底分型）。此时按一买入场＝在\'跌势未尽\'处接刀，原文明确属于要躲的两大风险之一，应当等确认。"))
    if j.get("sell3") and j["retest_n"] > 1:
        notes.append(("第20课", "已经是第 %d 次回试。原文只认第一次，后续回抽不再构成三卖，不要按\'三卖\'加空。" % j["retest_n"]))
    if not notes:
        notes.append(("无", "当前没有触发原文的退出条件；信号是\'等待/空仓\'，不构成买入依据。"))
    return notes


# ---------------- 回测（走查） ----------------
def backtest(bars, step=3, min_hist=260):
    buckets = {k: {"n": 0, "r5": [], "r10": [], "r20": [], "win5": 0, "dd20": []}
               for k in ("red", "amber", "green")}
    trans = {k: {"n": 0, "r5": [], "r10": [], "r20": [], "win5": 0, "dd20": []}
             for k in ("red", "amber", "green")}
    n = len(bars)
    prev = None
    for t in range(min_hist, n - 20, step):
        try:
            light = light_of_bars(bars[:t + 1])
        except Exception:
            continue
        if not light:
            continue
        c0 = bars[t]["c"]
        r5 = bars[t + 5]["c"] / c0 - 1
        r10 = bars[t + 10]["c"] / c0 - 1
        r20 = bars[t + 20]["c"] / c0 - 1
        dd = min(x["l"] for x in bars[t + 1:t + 21]) / c0 - 1
        for target in ([buckets[light]] + ([trans[light]] if (prev and light != prev) else [])):
            target["n"] += 1
            target["r5"].append(r5)
            target["r10"].append(r10)
            target["r20"].append(r20)
            target["win5"] += 1 if r5 > 0 else 0
            target["dd20"].append(dd)
        prev = light

    def pack(src):
        out = {}
        for k, v in src.items():
            if not v["n"]:
                continue
            out[k] = {"n": v["n"], "r5": round(median(v["r5"]) * 100, 2),
                      "r10": round(median(v["r10"]) * 100, 2), "r20": round(median(v["r20"]) * 100, 2),
                      "win5": round(v["win5"] / v["n"] * 100, 0),
                      "dd20": round(median(v["dd20"]) * 100, 2)}
        return out

    return {"state": pack(buckets), "trans": pack(trans),
            "from": bars[min_hist]["date"], "to": bars[n - 21]["date"]}


# ---------------- 画图 ----------------
def draw_chart(level, path, levels=None, n=250):
    from PIL import Image, ImageDraw, ImageFont

    bars = level["bars"][-n:]
    lo_i = len(level["bars"]) - len(bars)
    W, H = 1080, 760
    img = Image.new("RGB", (W, H), (252, 252, 250))
    d = ImageDraw.Draw(img)

    def font(size):
        for p in (r"C:\Windows\Fonts\msyh.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, size, index=0)
                except Exception:
                    continue
        return ImageFont.load_default()

    f_s, f_m = font(19), font(22)
    L, R, T, B = 55, W - 85, 40, 470
    MT, MB = 520, 720
    pmin, pmax = min(b["l"] for b in bars), max(b["h"] for b in bars)
    for p_, _lab, _col in (levels or []):
        if p_:
            pmin, pmax = min(pmin, p_), max(pmax, p_)
    pad = (pmax - pmin) * 0.06
    pmin, pmax = pmin - pad, pmax + pad

    def x_of(i):
        return L + (R - L) * i / max(len(bars) - 1, 1)

    def y_of(p):
        return B - (B - T) * (p - pmin) / (pmax - pmin)

    for k in range(5):
        p = pmin + (pmax - pmin) * k / 4
        y = y_of(p)
        d.line([(L, y), (R, y)], fill=(230, 230, 226))
        d.text((R + 6, y - 8), "%.0f" % p, font=f_s, fill=(120, 120, 120))
    step = max(1, len(bars) // 6)
    for i in range(0, len(bars), step):
        d.text((x_of(i) - 22, B + 6), bars[i]["date"][2:], font=f_s, fill=(120, 120, 120))

    shown = [z for z in level["zs"] if z["end_oi"] >= lo_i]
    for k, z in enumerate(shown):
        x1 = x_of(max(0, z["start_oi"] - lo_i))
        x2 = x_of(min(len(bars) - 1, z["end_oi"] - lo_i))
        newest = (k == len(shown) - 1)
        d.rectangle([x1, y_of(z["zg"]), x2, y_of(z["zd"])],
                    outline=(216, 126, 16) if newest else (233, 206, 176), width=2 if newest else 1)

    for i, b in enumerate(bars):
        x = x_of(i)
        col = (198, 40, 40) if b["c"] >= b["o"] else (20, 128, 66)
        d.line([(x, y_of(b["h"])), (x, y_of(b["l"]))], fill=col, width=1)
        y1, y2 = y_of(max(b["o"], b["c"])), y_of(min(b["o"], b["c"]))
        d.rectangle([x - 2, y1, x + 2, max(y2, y1 + 1)], fill=col)

    pts = []
    for b in level["bis"]:
        if b["e"]["oi"] < lo_i:
            continue
        if not pts:
            pts.append((x_of(b["s"]["oi"] - lo_i), y_of(b["s"]["price"])))
        pts.append((x_of(b["e"]["oi"] - lo_i), y_of(b["e"]["price"])))
    if len(pts) > 1:
        d.line(pts, fill=(38, 86, 186), width=2)
        for (px, py) in pts:
            d.ellipse([px - 3, py - 3, px + 3, py + 3], fill=(38, 86, 186))

    lx, ly = L, T - 6
    for p_, lab, col in (levels or []):
        if p_ is None or not (pmin < p_ < pmax):
            continue
        y = y_of(p_)
        for xx in range(L, R, 18):
            d.line([(xx, y), (xx + 9, y)], fill=col, width=2)
        try:
            w = d.textlength(lab, font=f_s)
        except Exception:
            w = 9 * len(lab)
        if lx + w > R:
            lx, ly = L, ly + 26
        d.text((lx, ly), lab, font=f_s, fill=col)
        lx += w + 20

    hist = level["hist"][lo_i:]
    span = max(max(abs(x) for x in hist), 1) * 1.2
    zero = (MT + MB) / 2

    def yh(v):
        return zero - (MB - MT) / 2 * v / span

    d.line([(L, zero), (R, zero)], fill=(140, 140, 140))
    for i in range(len(hist)):
        d.line([(x_of(i), zero), (x_of(i), yh(hist[i]))],
               fill=(198, 40, 40) if hist[i] >= 0 else (20, 128, 66))
    d.line([(x_of(i), yh(level["dif"][lo_i + i])) for i in range(len(bars))], fill=(35, 35, 35), width=2)
    d.line([(x_of(i), yh(level["dea"][lo_i + i])) for i in range(len(bars))], fill=(160, 150, 40), width=2)
    img.save(path, optimize=True)


# ---------------- 页面 ----------------
CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;background:#f4f5f7;color:#1c1c1e;
     -webkit-text-size-adjust:100%;padding:12px 12px 34px;max-width:580px;margin:0 auto;line-height:1.6}
h1{font-size:18px;font-weight:600}
.sub{font-size:12.5px;color:#8a8a8e;margin-top:3px}
.tabs{display:flex;gap:8px;margin-top:12px}
.tab{flex:1;border:0;background:#fff;border-radius:12px;padding:9px 4px;font-size:13.5px;color:#5a5a5e;
     box-shadow:0 1px 3px rgba(0,0,0,.05);display:flex;flex-direction:column;align-items:center;gap:3px}
.tab.on{background:#1c1c1e;color:#fff}
.tab .px{font-size:12px;opacity:.75;font-variant-numeric:tabular-nums}
.tab .dot{width:7px;height:7px;border-radius:50%;display:inline-block;margin-right:4px}
.d-red{background:#e05b4a}.d-amber{background:#e0a13a}.d-green{background:#37a06b}
.panel{display:none}
.panel.on{display:block}
.card{background:#fff;border-radius:14px;padding:14px 15px;margin-top:12px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.verdict{border-radius:16px;padding:16px;margin-top:12px;color:#fff}
.verdict.red{background:linear-gradient(135deg,#c0392b,#e05b4a)}
.verdict.amber{background:linear-gradient(135deg,#c77c14,#e0a13a)}
.verdict.green{background:linear-gradient(135deg,#1f7a4d,#37a06b)}
.verdict .tag{font-size:12px;opacity:.85;letter-spacing:3px}
.verdict .big{font-size:21px;font-weight:700;margin-top:6px;line-height:1.4}
.verdict .line{font-size:13px;opacity:.95;margin-top:8px}
.verdict .act{margin-top:10px;background:rgba(255,255,255,.2);border-radius:10px;padding:8px 11px;display:flex;flex-direction:column;gap:2px}
.verdict .act b{font-size:15.5px}
.verdict .act .why{font-size:12px;opacity:.88}
.alert{background:#fff7e6;border:1px solid #f0d9a8;color:#7a4f00;border-radius:12px;padding:10px 12px;margin-top:12px;font-size:13px;line-height:1.55}
.alert b{color:#8a5a00}
.kv{display:flex;justify-content:space-between;gap:10px;font-size:14px;padding:8px 0;border-bottom:1px dashed #ececef}
.kv:last-child{border-bottom:0}
.kv .k{color:#76767a;white-space:nowrap}
.kv .v{font-weight:600;text-align:right}
h2{font-size:14px;font-weight:600;margin-bottom:8px;color:#3a3a3c}
.pill{display:inline-block;font-size:11.5px;padding:1px 8px;border-radius:9px}
.p-red{background:#fdeaea;color:#c0392b}.p-amber{background:#fdf2e2;color:#b3720c}
.p-green{background:#e8f5ee;color:#1f7a4d}.p-grey{background:#f0f0f2;color:#6f6f74}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 4px;border-bottom:1px solid #f2f2f4;vertical-align:top}
th{color:#8a8a8e;font-weight:500;font-size:12px}
td.n{font-variant-numeric:tabular-nums;white-space:nowrap;font-weight:600}
img{width:100%;border-radius:10px;display:block}
.risk{font-size:13px;color:#3a3a3c;padding:8px 0;border-bottom:1px dashed #ececef}
.rule{font-size:12.5px;color:#5a5a5e;background:#f7f7f9;border-radius:9px;padding:9px 11px;margin-bottom:7px;line-height:1.55}
.rule b{color:#3a3a3c}
.risk:last-child{border-bottom:0}
.risk b{color:#c0392b;font-weight:600}
details{font-size:13px;color:#5a5a5e}
summary{cursor:pointer;color:#3a3a3c;font-weight:600;font-size:14px}
.foot{font-size:11.5px;color:#9a9aa0;margin-top:16px;line-height:1.7}

/* 窄屏（2026-12-01）：手机上「看不完整」的根因是 .vchip 的 white-space:nowrap +
   .vband 的 overflow:hidden——长句被裁在卡片右边缘，同时把页面撑出横向滚动。
   这里统一放开换行，并把表格/字号压到 360px 能装下。 */
img{max-width:100%;height:auto}
@media (max-width:480px){
  body{padding:10px 10px 28px;line-height:1.55}
  h1{font-size:17px}
  .sub{font-size:11.5px}
  .card{padding:12px;border-radius:12px}
  .verdict{padding:13px}
  .verdict .big{font-size:18px;line-height:1.35}
  .verdict .line{font-size:12.5px}
  .tabs{gap:6px;margin-top:10px}
  .tab{font-size:12px;padding:8px 2px}
  .tab .px{font-size:11px}
  table{font-size:11.5px}
  th{font-size:11px}
  th,td{padding:5px 2px}
  td.n{white-space:normal;word-break:break-all;letter-spacing:-.2px}
  .kv{font-size:13px;gap:6px;padding:7px 0}
  .kv .k{white-space:normal}
  .pill{font-size:11px}
  .rule,.risk{font-size:12px}
}
"""

SOURCE_TABLE = """
<table>
<tr><th>本站口径</th><th>原文（《教你炒股票》）</th></tr>
<tr><td>用<b>笔</b>做中枢的最小零件</td><td>第18/20课：中枢由"三个连续<b>次级别走势类型</b>"重叠确定，区间 <code>[max(a2,b2,c2), min(a1,b1,c1)]</code>，简化为 <code>[max(a2,c2), min(a1,c1)]</code>。笔≠走势类型，简化了一级。</td></tr>
<tr><td>延伸口径<b>分级别</b>：30min/5min 用整笔区间重叠即延伸；日线/月线用<b>笔端点</b>回落中枢 + 9 笔上限</td><td>第20课中心定理一：中枢延伸 ⟺ 任意 <code>[dn,gn]</code> 与 <code>[ZD,ZG]</code> 有重叠。30min/5min 按字面口径（笔≈次级别走势类型）；日线/月线一笔太长，整笔区间会贯穿中枢（实测月线上证上沿被撑到 3709），故用端点口径并截断。<b>2026-11-24 起分级别</b>。</td></tr>
<tr><td>月线闸门三态</td><td>站上月线中枢上沿=放行；在中枢内部=只做小级别；跌破下沿=大级别破位。本站把"内部"当作震荡而非破位，这是本站的读法，原文没有这条量化规则。</td></tr>
<tr><td>缺口只作一行<b>旁证</b>，不进判定</td><td>缺口不是缠论要素。原文里缺口只出现在<b>线段划分的特征序列</b>（有无缺口决定线段破坏要不要第三元素确认），是分类判据、不是目标位。本站连线段都没自动识别，所以缺口只作参考，信号灯 / 升级状态机 / 触发表一概不用它。</td></tr>
<tr><td>量价配合四象限</td><td>不用"缩量=好"的单边门槛：指数是加权合成，低位放量可能是出清也可能是破位加速，本站只做描述不做判定。</td></tr>
<tr><td>三买/三卖只认<b>第一次</b>回试</td><td>第20课：<i>"并不是任何回调回抽都是第三类买卖点，必须是第一次。"</i> —— 一致。</td></tr>
<tr><td>叫"<b>同向笔力度</b>（背驰近似）"</td><td>第16课：<i>"没有趋势，没有背驰；背驰是前后趋势间的比较。"</i> 本站比的是同向笔，不是两个趋势，所以只能叫近似。口径：<b>DIF 抬高</b>才算"减速"；只有绿柱面积缩小、DIF 仍创新低时，只标"减速待确认"。</td></tr>
<tr><td>末端笔<b>击穿校验</b>（本站新增，2026-11-27）</td><td>原文没有"笔已成立、但被后续新低否定"的显式条款。本站按笔的定义补一条：最后一笔之后若再创新低/新高，笔端延到极值那根、视为仍未走完——否则会把"底分型成立"误读成"跌完了"。</td></tr>
<tr><td>风控块</td><td>第16课：入场后一旦出现盘整，坚决退出；第20课：三买后不成趋势，在盘整高点出掉。</td></tr>
</table>
"""

# 2026-12-22 第二轮：SOURCE_TABLE 只留仓库/README 留档，不再渲染到线上页面
# （用户：911 字的原文对照看不懂，也不用于每日判断）。口径差异在 README 的
# 「与原著的差距」里仍可查。

# 2026-12-22 精简：三条风控原文从「每个指数各贴一遍」改为页底共用一次；
# 每个指数只保留当天真正触发的那一条（见 render 里的 risk_html）。
RISK_RULES_HTML = (
    '<div class="rule"><b>第16课</b>　入场后一旦出现盘整走势，坚决退出（盘整不参与，且盘整后有一半概率继续下跌）。</div>'
    '<div class="rule"><b>第20课</b>　三类买卖点必须是<b>第一次</b>回试；三买后若走不出第二个同级别中枢（不成趋势），就在盘整高点出掉。</div>'
    '<div class="rule"><b>第20课</b>　中枢延伸期间只做震荡，不做方向判断（价格在中枢内来回＝没有方向）。</div>'
)


def render(j, level, m30, monthly, hist_rows, gen_at, bt, sym, chart):
    dz, fib, mz = j["zs"], j["fib"] or {}, j["monthly_zs"] or {}
    act = j.get("action") or {"k": "—", "why": ""}
    pos_txt = "%s（%.0f~%.0f）" % ({"above": "中枢上方", "below": "中枢下方", "inside": "中枢内"}[j["pos"]], dz["zd"], dz["zg"])

    if j.get("sell3"):
        retest = "三卖 %.2f（第 1 次回试）" % j["sell3"]
        if j["retest_n"] > 1:
            retest += "，已第 %d 次" % j["retest_n"]
    elif j.get("buy3"):
        retest = "三买 %.2f（第 1 次回试）" % j["buy3"]
        if j["retest_n"] > 1:
            retest += "，已第 %d 次" % j["retest_n"]
    else:
        retest = "未出现"

    ll = j.get("last_leg") or {}
    if ll:
        llk = "最后一笔（日线·%s）" % ("向上" if ll["dir"] == "up" else "向下")
        lltxt = "%s %.2f → %s %.2f（%s）" % (
            ll["s"][5:10], ll["sp"], ll["e"][5:10], ll["ep"],
            "未走完" if ll["ongoing"] else "已走完")
        if ll.get("since"):
            lltxt += "，终点后又走 %d 根" % ll["since"]
    else:
        llk, lltxt = "最后一笔（日线）", "—"

    dd = j["d_down"] or {}
    if dd.get("new_extreme") and dd.get("dif_shrink") and dd.get("area_shrink"):
        dcls, dtxt = "p-amber", "价新低 + DIF 抬高 + 面积缩（≈底背驰）"
    elif dd.get("new_extreme") and dd.get("dif_shrink"):
        dcls, dtxt = "p-amber", "价新低但 DIF 抬高（有背离迹象）"
    elif dd.get("new_extreme") and dd.get("area_shrink"):
        dcls, dtxt = "p-amber", "价新低、DIF 仍新低（面积缩，减速待确认）"
    elif dd.get("new_extreme"):
        dcls, dtxt = "p-red", "价新低、DIF 与面积都没缩（比前段更猛）"
    else:
        dcls, dtxt = "p-grey", "未跌破前低"

    rows_res, rows_sup = [], []
    _c = j["close"]

    def _side(label, val):
        # 2026-12-03：关键位按现价分侧。旧版把 MA20 无条件挂"压力"，
        # 三个指数 MA20 全在现价下方；创业板还把高于现价的月线中枢上沿/0.618 挂"支撑"。
        if val is None:
            return
        (rows_res if val >= _c else rows_sup).append((label, val))

    _side("MA20", j["ma20"])
    if j.get("sell3"):
        _side("三卖 / 第一次反弹高点", j["sell3"])
    if fib.get("r618") and fib.get("valid", True):
        _side("0.618 回撤", fib["r618"])
    if mz and mz.get("zg"):
        _side("月线中枢上沿", mz["zg"])
    if fib.get("r786") and fib.get("valid", True):
        _side("0.786 回撤", fib["r786"])
    # 日线中枢上/下沿补一个参照（与级别梯的"最后中枢"同值，但分侧后不再方向错乱）
    if dz.get("zg") and dz["zg"] >= _c:
        rows_res.append(("日线中枢上沿", dz["zg"]))
    if dz.get("zd") and dz["zd"] < _c:
        rows_sup.append(("日线中枢下沿", dz["zd"]))
    # 上方最近 30min 中枢下沿（≤3% 内）＝决策带里的触发价，给关键位一个上方参照
    _up = _upper_zone(_c, j.get("m30_zs") or [])
    if _up and (_up["zd"] - _c) / _c <= 0.03:
        rows_res.append(("30min 上方中枢下沿", _up["zd"]))
    # 2026-12-08：下方最近 30min 中枢也列进支撑，与决策行同源。
    # 否则 fib 失效时（创业板）支撑列会空着，用户看不到脚下的结构。
    _low = _lower_zone(_c, j.get("m30_zs") or [])
    if _low:
        rows_sup.append(("30min 下方中枢上沿", round(_low["zg"], 2)))
        rows_sup.append(("30min 下方中枢下沿", round(_low["zd"], 2)))
    else:
        # 2026-12-27：已跌进更早的 30min 中枢内时，它也应有上下沿。
        # 旧版 only _lower_zone → 12-23/24 的 3565.59~3585.22 在关键位列消失，
        # 和当天“看 3565.59”的决策行不一致。
        _held = _zone_containing(_c, j.get("m30_zs") or [])
        if _held:
            _side("30min 已进入中枢上沿", round(_held["zg"], 2))
            _side("30min 已进入中枢下沿", round(_held["zd"], 2))
    rows_res.sort(key=lambda x: x[1])
    rows_sup.sort(key=lambda x: -x[1])

    # 日线本波已全回吐（现价跌破最后一笔向上笔起点）时，fib 位失效，不列进压力/支撑，
    # 用一行红字说明——否则创业板会把 +12.6% 的月线 0.618 当"压力"、把已经跌破的位当"支撑"。
    fib_note = ""
    if fib and fib.get("valid") is False:
        fib_note = ('<div style="font-size:11.5px;color:#c0392b;margin-top:8px;line-height:1.6">'
                    '日线本波 %.2f→%.2f（%s~%s）已全回吐，现价在起点下方 %.1f%%：'
                    '0.618/0.786 回撤位失效，不列；改看前低与下方中枢。</div>'
                    % (fib["lo"], fib["hi"], fib.get("s", ""), fib.get("e", ""),
                       abs((_c / fib["lo"] - 1) * 100)))

    conds = []
    if j["m30_zs"]:
        z = j["m30_zs"][-1]
        conds.append(("30 分钟收盘站回 <b>%.2f</b>（最后中枢下沿）并写出底分型" % z["zd"],
                      "短线止跌，可小仓做差，目标先看 MA20 %.2f" % j["ma20"]))
    if dd:
        conds.append(("再跌破 <b>%.2f</b> 时，绿柱面积仍小于 %.0f" % (dd.get("ext_last", 0), dd.get("area_prev", 0)),
                      "力度双缩且笔走完 → 一买近似"))
    if mz and mz.get("zg"):
        conds.append(("收盘跌破 <b>%.2f</b> 且一周收不回" % mz["zg"],
                      "大级别转弱，空间下移到 0.786（%.2f）" % fib.get("r786", 0)))
    conds.append(("反弹站上 <b>%.2f</b>" % dz["zd"], "回到中枢内，下跌结构才算被破坏"))

    trig = "".join('<div class="risk">【%s】%s</div>' % (a, b) for a, b in j["risk"])
    risk_html = trig or '<div class="risk">当前无触发</div>'

    def bt_rows(dct, labels):
        out = ""
        for k, lab, cls in labels:
            if k not in dct:
                continue
            v = dct[k]
            note = ""
            if v["n"] < 30:
                note = ' <span style="font-size:11px;color:#9a9aa0">样本不足</span>'
            elif k == "amber" and v["r20"] < 0:
                note = ' <span style="font-size:11px;color:#c0392b">20日期望为负</span>'
            out += ('<tr><td><span class="pill %s">%s</span>%s</td><td class="n">%d</td><td class="n">%+.2f%%</td>'
                    '<td class="n">%+.2f%%</td><td class="n">%+.2f%%</td><td class="n">%.0f%%</td><td class="n">%+.2f%%</td></tr>'
                    % (cls, lab, note, v["n"], v["r5"], v["r10"], v["r20"], v["win5"], v["dd20"]))
        return out

    labels = (("red", "红灯（空仓等）", "p-red"), ("amber", "黄灯（观察）", "p-amber"),
              ("green", "绿灯（持有）", "p-green"))
    btr = bt_rows((bt or {}).get("state", {}), labels) or '<tr><td colspan="7">样本不足</td></tr>'
    btt = bt_rows((bt or {}).get("trans", {}), labels) or '<tr><td colspan="7">样本不足</td></tr>'
    bt_period = ("%s ~ %s" % (bt["from"], bt["to"])) if bt and bt.get("from") else "—"

    for k, lab, cls in ():
        v = {}
        btr += ('<tr><td><span class="pill %s">%s</span></td><td class="n">%d</td><td class="n">%+.2f%%</td>'
                '<td class="n">%+.2f%%</td><td class="n">%+.2f%%</td><td class="n">%.0f%%</td><td class="n">%+.2f%%</td></tr>'
                % (cls, lab, v["n"], v["r5"], v["r10"], v["r20"], v["win5"], v["dd20"]))
    if not btr:
        btr = '<tr><td colspan="7">样本不足，暂不显示</td></tr>'

    hist_tbl = "".join(
        '<tr><td class="n">%s</td><td class="n">%.2f</td><td><span class="pill p-%s">%s</span></td></tr>'
        % (h.get("date", ""), h.get("close", 0),
           {"red": "red", "amber": "amber", "green": "green"}.get(h.get("light"), "grey"), h.get("title", ""))
        for h in reversed(hist_rows[-8:]))

    m30_txt = "—"
    if j["m30_zs"]:
        z = j["m30_zs"][-1]
        m30_txt = "最后中枢 %.0f~%.0f" % (z["zd"], z["zg"])
    if mz:
        if j["close"] > mz["zg"]:
            month_txt = "月线中枢 %.0f~%.0f（价格在其上方）" % (mz["zd"], mz["zg"])
        elif j["close"] < mz["zd"]:
            month_txt = "月线中枢 %.0f~%.0f（跌破下沿，大级别转弱）" % (mz["zd"], mz["zg"])
        else:
            month_txt = "月线中枢 %.0f~%.0f（在内，大级别震荡）" % (mz["zd"], mz["zg"])
    else:
        month_txt = "月线中枢不足"

    # ---------- 2026-11-24 新增渲染块 ----------
    fresh = j.get("fresh") or {}
    fresh_html = ""
    if fresh and not fresh.get("ok"):
        fresh_html = ('<div class="card" style="border-left:4px solid #c0392b">'
                      '<h2>数据滞后</h2><div class="line">最后一根日线是 <b>%s</b>，按交易日应为 <b>%s</b>'
                      '（落后约 %d 个交易日）。下一趟（15:45/18:45）覆盖；'
                      '动手前先看这里的日期。</div></div>' % (fresh.get("last"), fresh.get("want"), fresh.get("lag")))

    lad = j.get("ladder") or {}
    upg = j.get("upgrade") or {}
    upg_pill = ""
    if upg:
        upg_pill = (' <span class="pill %s">5min 升级 %d/4 · 起点 %.2f</span>'
                    % ("p-green" if upg.get("done", 0) >= 4 else "p-amber", upg.get("done", 0),
                       upg.get("lo") or 0))
    lad_rows = ""
    for r in lad.get("rows", []):
        if not r.get("ok"):
            lad_rows += '<tr><td>%s</td><td colspan="3" class="n">结构不足</td></tr>' % r["name"]
            continue
        need = ""
        # 2026-12-03：变量改名 pos_cell。旧版复用 pos_txt，被 5min 行最后一次赋值覆盖，
        # 模板"日线位置"实际显示的是 5min 的位置（创业板：日线中枢内 → 显示中枢下方 0.8%）。
        if r["pos"] == "中枢下方":
            pos_cell = "中枢下方 %.1f%%" % abs(r["dist"])
        elif r["pos"] == "中枢上方":
            pos_cell = "中枢上方 +%.1f%%" % abs(r["dist"])
        else:
            pos_cell = "中枢内"
        # 上一个中枢只在 3% 内才展示细节；方向词按压力/支撑分别写，不再统一"需涨"
        if r.get("pzd") is not None and abs(r.get("pdist", 999)) <= 3.0:
            pz = "%.2f~%.2f<br><span style=\"font-size:11px;color:#8a919c\">%s 距现价 %.2f%%</span>" % (
                r["pzd"], r["pzg"], r.get("ppos", ""), abs(r.get("pdist", 0)))
        elif r.get("pzd") is not None:
            pz = '<span style="color:#9a9aa0">远端 %.2f~%.2f（%+.1f%%）</span>' % (
                r["pzd"], r["pzg"], r.get("pdist", 0))
        else:
            pz = '<span style="color:#9a9aa0">—</span>'
        lad_rows += ('<tr><td>%s</td><td class="n">%.2f~%.2f</td>'
                     '<td class="n">%s</td><td class="n">%s</td></tr>'
                     % (r["name"], r["zd"], r["zg"], pos_cell, pz))
    ladder_html = ('<div class="card"><h2>级别梯 <span class="pill p-grey">现价 %.2f</span>%s</h2>'
                   '<table><tr><th>级别</th><th class="n">最后中枢</th>'
                   '<th class="n">位置/距边界</th><th class="n">上一个中枢（压力/支撑带）</th></tr>%s</table>'
                   '<div style="font-size:11.5px;color:#9a9aa0;margin-top:8px">'
                   '大级别定方向、小级别定动作。日线中枢只用来判“结构坏没坏”，'
                   '能不能动手看 30min / 5min；上方中枢就是压力带下沿／上沿。</div><!--GAP--></div>'
                   % (lad.get("close", j["close"]), upg_pill, lad_rows))

    # 「级别升级状态机」独立卡已并入级别梯（2026-12-01 合并，四关明细见页脚口径说明）
    upg_rows = ""
    upg_html = ""
    if upg:
        for s in upg["steps"]:
            upg_rows += ('<tr><td>%s</td><td><span class="pill %s">%s</span></td><td>%s</td></tr>'
                         % (s["name"], "p-green" if s["ok"] else "p-grey",
                            "已过" if s["ok"] else "未过", s["note"]))
    upg_html = ""
    if upg:
        upg_html = ('<div class="card"><h2>级别升级状态机 <span class="pill %s">%d/4</span></h2>'
                    '<div class="line" style="margin:0 0 10px">5min 起点 <b>%.2f</b>（%s）。'
                    '“5min 段成立 → 回踩不破 → 做出 30min 中枢”三件事依次完成，'
                    '才算 30min 级别启动；在此之前每次反弹都可能是最后一次。</div>'
                    '<table><tr><th>关口</th><th>状态</th><th>读数</th></tr>%s</table></div>'
                    % ("p-green" if upg["done"] >= 4 else "p-amber", upg["done"],
                       upg["lo"], upg["lo_date"][:16], upg_rows))

    # 缺口：非缠论口径，只作一行旁证挂在级别梯下面，不占卡片、不进判定
    gp = j.get("gaps") or []
    if gp:
        _gc = j["close"]
        gaps_up = [g for g in gp if g["lo"] > _gc]
        gaps_dn = [g for g in gp if g["hi"] < _gc]

        def _gap_txt(items):
            return ("、".join("%.2f~%.2f" % (g["lo"], g["hi"]) for g in items[:3])
                    + (" 等" if len(items) > 3 else ""))

        parts = []
        if gaps_up:
            parts.append("上方 %d 道跳空未补（%s）" % (len(gaps_up), _gap_txt(gaps_up)))
        if gaps_dn:
            parts.append("下方 %d 道跳空未补（%s）" % (len(gaps_dn), _gap_txt(gaps_dn)))
        if not parts:
            parts.append("跨现价/无明确侧跳空 %d 道" % len(gp))
        gap_note = ('<div style="font-size:11.5px;color:#9a9aa0;margin-top:6px;line-height:1.6">'
                    '旁证（<b>非缠论口径</b>，不进判定）：%s。'
                    '缠论里缺口只用于线段划分的特征序列，不是目标位；本站判定只看中枢。</div>'
                    % "；".join(parts))
    else:
        gap_note = ""
    ladder_html = ladder_html.replace("<!--GAP-->", gap_note)

    vol = j.get("vol") or {}
    vol_html = "—（数据源无成交量）"
    if vol:
        vol_html = '<span class="pill %s">%s</span> 量比 %.2fx，当日 %+.2f%%　%s' % (
            vol["cls"], vol["quad"], vol["ratio"], vol["chg"], vol["note"])

    stab = j.get("stab")
    stab_html = ""
    # 2026-12-22 精简：中枢已结束且未报不稳定时，T-1..T-3 的三行全是 +0.00 / +0.00
    # （页面自己写着「已结束时必为 0，属正常」）。这种块不渲染；只有中枢还在延伸
    # （bars_since_end == 0）或确实漂移（unstable）时才展示。
    if stab and ((stab.get("bars_since_end") or 0) == 0 or stab.get("unstable")):
        srows = "".join('<tr><td class="n">T-%d</td><td class="n">%s</td><td class="n">%s</td></tr>'
                        % (r["back"], r.get("start", ""),
                           "中枢起点变了" if r.get("new")
                           else "%+.2f / %+.2f" % (r.get("dzd") or 0, r.get("dzg") or 0))
                        for r in stab["rows"])
        stab_html = ('<details class="card"><summary>中枢稳定性自检（点开；中枢已结束时必为 0，属正常）</summary>'
                     '<div style="margin-top:10px">'
                     '<div class="line" style="margin:0 0 10px">当前日线中枢 <b>%.2f~%.2f</b>，'
                     '结束于 <b>%s</b>（距今 %d 根 K 线）。中枢若已结束多日，边界自然不会漂移；'
                     '真正要盯的是它还在延伸时会不会被尾部数据带跑。</div>'
                     '<table><tr><th class="n">回退</th><th class="n">中枢起点</th>'
                     '<th class="n">下沿/上沿漂移</th></tr>%s</table>'
                     '<div style="font-size:11.5px;color:#9a9aa0;margin-top:8px">'
                     '同一段行情少用最后几根 K 线重算，中枢边界应当基本不动。'
                     '漂移超过 5 点，说明边界依赖尾部数据，触发价要打折看。</div></div></details>'
                     % (stab["zd"], stab["zg"], stab.get("end", ""), stab.get("bars_since_end", 0), srows))

    return """%(fresh)s<div class="card">
  <h2>结构状态</h2>
  <div class="kv"><span class="k">日线位置</span><span class="v">%(pos)s</span></div>
  <div class="kv"><span class="k">三买 / 三卖</span><span class="v">%(retest)s</span></div>
  <div class="kv"><span class="k">同向笔力度（背驰近似）</span><span class="v"><span class="pill %(dcls)s">%(dtxt)s</span></span></div>
  <div class="kv"><span class="k">%(llk)s</span><span class="v">%(ll)s</span></div>
  <div class="kv"><span class="k">量价配合</span><span class="v">%(vol)s</span></div>
  <div class="kv"><span class="k">月线（大级别）</span><span class="v">%(month)s</span></div>
</div>
%(ladder)s
%(stab)s
<details class="card"><summary>风控提示 · 当前触发（原文规则见页底）</summary><div style="margin-top:10px">%(risk)s</div></details>
<div class="card">
  <h2>关键位 <span class="pill p-grey">仅补参考点；0.618/0.786=日线最后一笔回撤</span></h2>
  <table><tr><th>压力</th><th class="n">点位</th></tr>%(res)s</table>
  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>%(sup)s</table>
  %(fibnote)s
</div>
<div class="card">
  <h2>日线结构图 <span class="pill p-grey">蓝线=笔 橙框=中枢</span></h2>
  <img src="%(chart)s" loading="lazy" alt="结构图">
</div>
<details class="card"><summary>最近 8 次收盘结论（点开）</summary>
  <table style="margin-top:10px"><tr><th>日期</th><th class="n">收盘</th><th>结论</th></tr>%(hist)s</table>
</details>
""" % {
        "light": j["light"], "title": j["title"], "line": j["line"],
        "act": act["k"], "why": act["why"],
        "pos": pos_txt, "retest": retest, "dcls": dcls, "dtxt": dtxt, "llk": llk, "ll": lltxt,
        "m30": m30_txt, "month": month_txt, "risk": risk_html,
        "fresh": fresh_html, "ladder": ladder_html, "upg": upg_html,
        "stab": stab_html, "vol": vol_html,
        "res": "".join('<tr><td>%s</td><td class="n">%.2f</td></tr>' % (a, b) for a, b in rows_res),
        "sup": "".join('<tr><td>%s</td><td class="n">%.2f</td></tr>' % (a, b) for a, b in rows_sup),
        "fibnote": fib_note,
        "conds": "".join("<tr><td>%s</td><td>%s</td></tr>" % c for c in conds),
        "chart": chart, "hist": hist_tbl,
    }


def main():
    os.makedirs(SITE, exist_ok=True)
    now = datetime.now(timezone(timedelta(hours=8)))
    gen_at = now.strftime("%Y-%m-%d %H:%M")
    # 2026-12-16：发布标记。只有真正写完全部文件才写；workflow 读它决定
    # 是否部署——避免 update.py 因数据滞后/自检失败 return 后，Pages 把仓库里
    # 旧版 site/index.html 当成新站点发布。
    pub = os.path.join(BASE, ".published")
    if os.path.exists(pub):
        try:
            os.remove(pub)
        except Exception:
            pass
    mdate = market_date()
    today = now.strftime("%Y-%m-%d")
    hhmm = now.strftime("%H%M")
    if (mdate == today and hhmm < "1505"
            and os.environ.get("CHAN_ALLOW_INTRADAY") != "1"):
        print("未收盘（%s），本轮不发布，保留上一版；15:05 后再跑。"
              % now.strftime("%H:%M"), file=sys.stderr)
        return
    # 2026-12-27：盘后必须确认快照日期就是今天。旧逻辑的 want 来自同一份快照：
    # 15:05 后若快照和日线一起停在 T-1，last==want → lag=0 会被放行；
    # 15:45 已发今天、18:45 数据源再退到 T-1 时，还会用昨天覆盖今天。
    # 15:05 后 mdate != today 直接跳过（节假日也一样，本来没新数据）。
    if hhmm >= "1505" and mdate != today and os.environ.get("CHAN_ALLOW_STALE") != "1":
        print("快照日期 %s 不是今天 %s（数据源未更新或今天非交易日），本轮不发布，保留上一版。"
              % (mdate or "无", today), file=sys.stderr)
        return

    hpath = os.path.join(SITE, "history.json")
    bp_all = _bp_load()
    if bp_all is None:
        return
    if not os.path.exists(hpath):
        print("history.json 缺失，本轮不发布（不能把历史当空重写）", file=sys.stderr)
        return
    try:
        with open(hpath, encoding="utf-8") as f:
            hist_all = json.load(f)
    except Exception as e:  # noqa: BLE001
        print("history.json 读不了：%s: %s；本轮不发布" % (type(e).__name__, e), file=sys.stderr)
        return
    if isinstance(hist_all, list):   # 旧版单指数格式迁移
        hist_all = {"sh000001": hist_all}
    if not isinstance(hist_all, dict):
        print("history.json 结构不对（不是 dict），本轮不发布", file=sys.stderr)
        return
    for sym, _name in INDICES:
        if sym in hist_all and not isinstance(hist_all[sym], list):
            print("history.json 的 %s 不是 list，本轮不发布" % sym, file=sys.stderr)
            return

    tabs, panels, brief = [], [], {}
    alerts = []
    missing = []
    for sym, name in INDICES:
        daily_bars = get_daily(sym)
        if len(daily_bars) < 300:
            print("skip", sym, "no data", file=sys.stderr)
            missing.append(sym)
            continue
        m30_bars = get_30m(sym)
        m5_bars = get_5m(sym)
        # 2026-12-27：m30/m5 缺失或没走到收盘（15:00）时不再静默降级。
        # verdict_of 在没有 m30 时会掉进“已站上所有近期中枢”的兜底，能把 amber
        # 写成“可持有”。和日线滞后一样：结构数据不齐就整轮不发布。
        if len(m30_bars) <= 200 or len(m5_bars) <= 200:
            print("skip", sym, "30m/5m no data", len(m30_bars), len(m5_bars), file=sys.stderr)
            missing.append(sym)
            continue
        m30_last, m5_last = m30_bars[-1]["date"], m5_bars[-1]["date"]
        if (m30_last[:10] != daily_bars[-1]["date"][:10]
                or m5_last[:10] != daily_bars[-1]["date"][:10]
                or m30_last[11:16] != "15:00" or m5_last[11:16] != "15:00"):
            print("skip", sym, "30m/5m stale/incomplete", m30_last, m5_last,
                  "daily", daily_bars[-1]["date"], file=sys.stderr)
            missing.append(sym)
            continue
        level = analyze(daily_bars, sym, mode="endpoint", max_bi=9)
        m30 = analyze(m30_bars, sym)
        m5 = analyze(m5_bars, sym)
        monthly = analyze(to_monthly(daily_bars), sym, mode="endpoint", max_bi=9)
        j = judge(level, m30, monthly, m5, bp_all.get(sym), mdate)
        if j.get("buy_points"):
            bp_all[sym] = j["buy_points"]

        bt = {} if FAST else backtest(daily_bars)
        fib_, mz_ = j["fib"] or {}, j["monthly_zs"] or {}
        levels = []
        if j.get("sell3"):
            levels.append((j["sell3"], "SELL3 %.0f" % j["sell3"], (20, 128, 66)))
        if j.get("buy3"):
            levels.append((j["buy3"], "BUY3 %.0f" % j["buy3"], (20, 128, 66)))
        if fib_.get("r618") and fib_.get("valid", True):
            levels.append((fib_["r618"], "0.618 %.0f" % fib_["r618"], (216, 126, 16)))
        if mz_ and mz_.get("zg"):
            levels.append((mz_["zg"], "M-ZS %.0f" % mz_["zg"], (150, 60, 160)))
        chart = "chart_%s.png" % sym
        draw_chart(level, os.path.join(SITE, chart), levels=levels)

        rows = hist_all.get(sym, [])
        row = {"date": j["date"], "close": round(j["close"], 2), "light": j["light"],
               "title": j["title"], "struct": j.get("title_struct") or ""}
        rows = [h for h in rows if h.get("date") != row["date"]] + [row]
        hist_all[sym] = rows[-60:]

        idx = len(tabs)
        tabs.append('<button class="tab%s" data-i="%d">%s<span class="px"><span class="dot d-%s"></span>%.2f</span></button>'
                    % (" on" if idx == 0 else "", idx, name, j["light"], j["close"]))
        panels.append('<div class="panel%s" id="p%d">%s</div>'
                      % (" on" if idx == 0 else "", idx,
                         render(j, level, m30, monthly, rows, gen_at, bt, sym, chart)))
        upg = j.get("upgrade") or {}
        if (upg.get("done") or 0) >= 3:
            alerts.append("%s %d/4 关（起点 %.2f）" % (name, upg["done"], upg.get("lo") or 0))
        brief[sym] = {"name": name, "date": j["date"], "close": round(j["close"], 2),
                      "light": j["light"], "title": j["title"],
                      "title_struct": j.get("title_struct") or j["title"],
                      "verdict": j.get("verdict") or {},
                      "line": j["line"],
                      "action": j.get("action") or {},
                      "pos": j["pos"], "zs": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in j["zs"].items()},
                      "sell3": j["sell3"], "buy3": j["buy3"], "retest_n": j["retest_n"],
                      "gaps": j.get("gaps") or [], "vol": j.get("vol") or {},
                      "fresh": j.get("fresh") or {}, "stab": j.get("stab") or {},
                      "ladder": j.get("ladder") or {}, "upgrade": j.get("upgrade") or {},
                      "last_leg": j.get("last_leg") or {},
                      "buy_points": j.get("buy_points") or {},
                      "bt": bt, "gen_at": gen_at}

    if missing:
        print("有指数取数失败（%s），本轮不发布，保留上一版。"
              % "、".join(missing), file=sys.stderr)
        return

    # 数据滞后闸门（2026-11-27）：15:35 那趟常拿到 T-1，只出红条仍会把线上覆盖成昨天。
    # 任一指数 lag>0 就不写任何文件、直接退出——保留上一版，发布权交给后面那趟。
    stale = [(v.get("name", k), (v.get("fresh") or {}).get("lag", 0), v.get("date"))
             for k, v in brief.items() if (v.get("fresh") or {}).get("lag", 0) > 0]
    if stale and os.environ.get("CHAN_ALLOW_STALE") != "1":
        print("数据滞后（%s），本轮不发布，保留上一版；下一趟再跑。"
              % "；".join("%s 落后 %d 个交易日（最新 %s）" % (n, lag, d) for n, lag, d in stale),
              file=sys.stderr)
        return

    # 方向自洽闸门（2026-12-01）：标题/动作/灯/触发失效价不自洽就不发布。
    # 旧版出过"科创50 标题写减仓、动作卡写轻仓试探"这种同一张卡片内互斥的情况，
    # 那种输出比没有输出更糟——用户得先决定信哪一半才能动。
    bad = [(v.get("name", k), why) for k, v in brief.items()
           for why in [consistency(v)] if why]
    if bad and os.environ.get("CHAN_ALLOW_CONFLICT") != "1":
        print("方向不自洽（%s），本轮不发布，保留上一版。"
              % "；".join("%s：%s" % (n, w) for n, w in bad), file=sys.stderr)
        return
    data_path = os.path.join(SITE, "data.json")
    bp_path = os.path.join(SITE, "buy_points.json")
    _write_json_atomic(hpath, hist_all)
    _write_json_atomic(data_path, brief)
    _write_json_atomic(bp_path, bp_all)
    # 写完立刻回读一遍：三份状态 JSON 必须都可解析，坏了就不写 .published。
    for _p in (hpath, data_path, bp_path):
        with open(_p, encoding="utf-8") as f:
            json.load(f)

    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5,user-scalable=yes,viewport-fit=cover">
<meta name="theme-color" content="#f4f5f7"><title>指数缠论看板</title><style>__CSS__</style>
<style>
.vband{margin:10px 0 4px;border-radius:12px;overflow:hidden;border:1px solid #e3e5ea;background:#fff}
.vband h3{margin:0;padding:9px 13px;font-size:13px;font-weight:600;color:#5b6270;background:#f7f8fa;border-bottom:1px solid #eef0f3}
.vrow{display:flex;gap:10px;align-items:flex-start;padding:11px 13px;border-top:1px solid #f1f2f5;flex-wrap:wrap}
.vrow:first-of-type{border-top:0}
.vname{font-weight:700;font-size:14px;min-width:74px;color:#23262d}
.vmain{flex:1 1 320px;font-size:13.5px;line-height:1.55;color:#23262d}
.vmain b{color:#111}
.vchips{display:flex;gap:6px;flex-wrap:wrap;margin-top:5px}
.vchip{font-size:12px;padding:2px 8px;border-radius:10px;background:#f2f4f7;color:#4b5260;
       white-space:normal;word-break:break-word;line-height:1.45}
.vchip.trig{background:#eef4ff;color:#1e4fa8}
.vchip.inv{background:#fdeeee;color:#a32727}
.vchip.addz{background:#eefaf1;color:#1c6b3a}
.vchip.size{background:#fff6e5;color:#8a5a10}
.bbar{padding:8px 13px;font-size:12.5px;background:#fdeeee;color:#a32727;border-bottom:1px solid #f3d8d8}
</style></head><body>
<h1>指数缠论看板</h1>
<div class="sub">上证指数 · 创业板指 · 科创50　生成 __GEN__</div>
__VERDICT__
<div class="tabs">__TABS__</div>
__ALERT__
__PANELS__
__SHARED__
<div class="foot">
  数据：日线/30 分钟来自新浪财经（备用腾讯），月线由日线合成；MACD(12,26,9)。<br>
  笔与中枢按"包含处理 → 分型 → 笔 → 笔中枢"机械划分，<b>线段未自动识别、用笔代替次级别走势类型</b>，
  所以"中枢""背驰"都是原文口径的近似，不是原著的严格实现。不构成投资建议。
</div>
<script>
document.querySelectorAll('.tab').forEach(function(b){
  b.addEventListener('click',function(){
    document.querySelectorAll('.tab').forEach(function(x){x.classList.remove('on')});
    document.querySelectorAll('.panel').forEach(function(x){x.classList.remove('on')});
    b.classList.add('on');
    document.getElementById('p'+b.dataset.i).classList.add('on');
    // 2026-12-05：取消切换时强制滚到页顶——用户点标签往往已经滚到面板处，
    // 强制回顶会把人甩离刚看的位置。保持当前滚动位置即可。
  });
});
</script>
</body></html>"""
    # 顶部 5min 启动横幅已取消（2026-12-01）：关数并入「级别梯」表头，避免与顶部决策带抢注意力。
    alert_html = ""

    # 顶部「一句话」带（2026-12-01 改版）：动作标签 + 级别 + A/B 互斥路径 + 仓位。
    # 旧版三颗并列 chip（触发/加仓/失效）把突破剧本和回落剧本压成一行：站上触发位之后
    # 还要等跌回加仓位，实际是「突破失败」才成立，用户按它执行会崩。详见 verdict.py 头注释。
    items = []
    data_date = ""
    for k, v in brief.items():
        vd = v.get("verdict") or {}
        if not vd.get("title"):
            continue
        data_date = data_date or (v.get("date") or "")
        pos = {"inside": "日线中枢内", "above": "日线上方",
               "below": "日线中枢下方"}.get(v.get("pos"), "日线中枢内")
        items.append({"name": v["name"], "price": v["close"],
                      "trig": vd.get("trigger"), "sup": vd.get("add_zone"),
                      "inv": vd.get("invalidate"), "act": vd.get("act"),
                      "size": vd.get("size"), "down": vd.get("down_zs"),
                      "say": vd.get("say"),
                      "achip": vd.get("achip"), "bchip": vd.get("bchip"),
                      "note": vd.get("note"), "buy": vd.get("buy"),
                      "watch": vd.get("watch"),
                      "lvl": "%s 级别｜%s" % (vd.get("level") or "日线", pos)})
    if _vmod and items:
        verdict_html = _vmod.render_band(items, data_date, gen_at)
        css_extra = _vmod.CSS
    else:
        vrows = ['<div class="vrow"><div class="vname">%s<span class="px" style="display:block;'
                 'font-weight:400;font-size:12px;color:#7a828f">%.2f</span></div>'
                 '<div class="vmain"><b>%s</b></div></div>' % (it["name"], it["price"], it["say"])
                 for it in items]
        verdict_html = ('<div class="vband"><h3>今天只看这一行</h3>%s</div>' % "".join(vrows)) if vrows else ""
        css_extra = ""

    # 2026-12-22 精简：三条风控原文从每指数各贴一份改为页底共用一次；
    # 「口径 vs 原文」911 字只留仓库 README 留档，不再渲染到线上页面（第二轮）。
    shared_html = (
        '<details class="card"><summary>风控规则（原文，三指数共用）</summary>'
        '<div style="margin-top:10px">' + RISK_RULES_HTML + '</div></details>'
    )

    html = (html.replace("__CSS__", CSS + css_extra).replace("__GEN__", gen_at)
            .replace("__VERDICT__", verdict_html)
            .replace("__TABS__", "".join(tabs)).replace("__ALERT__", alert_html)
            .replace("__PANELS__", "".join(panels))
            .replace("__SHARED__", shared_html))
    with open(os.path.join(SITE, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    with open(pub, "w", encoding="utf-8") as f:
        f.write(gen_at)
    print("OK", gen_at, "|", " ; ".join("%s %s %.2f" % (v["name"], v["light"], v["close"]) for v in brief.values()))


if __name__ == "__main__":
    main()
