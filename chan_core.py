"""极简缠论引擎：包含处理 -> 分型 -> 笔 -> 笔中枢 -> 走势类型 -> MACD 背驰。
只做日线级别（可复用到其它 OHLC 序列）。
所有划分都是确定性的，规则照《散户的胜利》1-11 讲。
"""
import numpy as np
import pandas as pd


# ---------- 1. 包含处理 ----------
def merge_inclusion(df):
    bars = []
    for i, r in df.reset_index(drop=True).iterrows():
        bars.append({"i": i, "date": r["date"], "h": float(r["high"]), "l": float(r["low"]),
                     "o": float(r["open"]), "c": float(r["close"]), "src": [i]})
    merged = []
    for b in bars:
        if not merged:
            merged.append(dict(b))
            continue
        last = merged[-1]
        inc = (b["h"] >= last["h"] and b["l"] <= last["l"]) or (b["h"] <= last["h"] and b["l"] >= last["l"])
        if not inc:
            merged.append(dict(b))
            continue
        if len(merged) >= 2:
            up = last["h"] > merged[-2]["h"]
        else:
            up = b["h"] > last["h"]
        if up:
            nh, nl = max(last["h"], b["h"]), max(last["l"], b["l"])
        else:
            nh, nl = min(last["h"], b["h"]), min(last["l"], b["l"])
        merged[-1] = {"i": last["i"], "date": last["date"], "h": nh, "l": nl,
                      "o": last["o"], "c": last["c"], "src": last["src"] + b["src"]}
    return merged


# ---------- 2. 分型 ----------
def find_fx(m):
    out = []
    for i in range(1, len(m) - 1):
        a, b, c = m[i - 1], m[i], m[i + 1]
        if b["h"] > a["h"] and b["h"] > c["h"] and b["l"] > a["l"] and b["l"] > c["l"]:
            out.append({"mi": i, "type": "top", "price": b["h"], "date": b["date"]})
        elif b["h"] < a["h"] and b["h"] < c["h"] and b["l"] < a["l"] and b["l"] < c["l"]:
            out.append({"mi": i, "type": "bottom", "price": b["l"], "date": b["date"]})
    return out


# ---------- 3. 笔 ----------
def build_bi(fx, min_gap=4):
    """连通的一笔序列：后一笔的起点 = 前一笔的终点。同向更极端的端点用于延伸最后一笔。"""
    bis = []
    last = None
    for f in fx:
        if last is None:
            last = f
            continue
        if f["type"] == last["type"]:
            better = (f["price"] > last["price"]) if f["type"] == "top" else (f["price"] < last["price"])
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
        else:
            continue
    if last is not None:
        bis.append({"s": last, "e": last, "dir": None, "high": last["price"], "low": last["price"], "_open": True})
    return bis


# ---------- 4. 笔中枢 ----------
def overlap(a, b, c):
    zd = max(a["low"], b["low"], c["low"])
    zg = min(a["high"], b["high"], c["high"])
    return (zd, zg) if zd < zg else None


def build_zs(bis, min_bi=3):
    closed = [b for b in bis if not b.get("_open")]
    zs = []
    i = 0
    while i + 2 < len(closed):
        z = overlap(closed[i], closed[i + 1], closed[i + 2])
        if not z:
            i += 1
            continue
        zd, zg = z
        j = i + 2
        while j + 1 < len(closed):
            nb = closed[j + 1]
            if nb["high"] >= zd and nb["low"] <= zg:
                j += 1
            else:
                break
        zs.append({"i0": i, "i1": j, "zd": zd, "zg": zg,
                   "start": closed[i]["s"]["date"], "end": closed[j]["e"]["date"],
                   "nbi": j - i + 1,
                   "hi": max(b["high"] for b in closed[i:j + 1]),
                   "lo": min(b["low"] for b in closed[i:j + 1])})
        i = j + 1
    return zs


# ---------- 5. MACD ----------
def macd(close, fast=12, slow=26, sig=9):
    c = pd.Series(close)
    ef = c.ewm(span=fast, adjust=False).mean()
    es = c.ewm(span=slow, adjust=False).mean()
    dif = ef - es
    dea = dif.ewm(span=sig, adjust=False).mean()
    hist = 2 * (dif - dea)
    return dif.values, dea.values, hist.values


def area_hist(hist, a, b, sign=1):
    seg = hist[a:b + 1]
    return float(np.sum(np.where(np.sign(seg) == sign, seg, 0.0)))


if __name__ == "__main__":
    import json
    import sys
    csv = sys.argv[1] if len(sys.argv) > 1 else "sh000001_d.csv"
    df = pd.read_csv(csv)
    df = df.reset_index(drop=True)
    m = merge_inclusion(df)
    fx = find_fx(m)
    bis = build_bi(fx)
    closed = [b for b in bis if not b.get("_open")]
    zs = build_zs(bis)
    dif, dea, hist = macd(df["close"].values)
    out = {
        "n_bars": len(df),
        "n_merged": len(m),
        "n_fx": len(fx),
        "n_bi": len(closed),
        "bis": [{"dir": b["dir"], "s": b["s"]["date"], "e": b["e"]["date"],
                 "sp": round(b["s"]["price"], 2), "ep": round(b["e"]["price"], 2)} for b in closed[-14:]],
        "zs": [{"start": z["start"], "end": z["end"], "zd": round(z["zd"], 2), "zg": round(z["zg"], 2),
                "nbi": z["nbi"], "hi": round(z["hi"], 2), "lo": round(z["lo"], 2)} for z in zs[-6:]],
    }
    json_txt = json.dumps(out, ensure_ascii=False, indent=1)
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
            f.write(json_txt)
        print("OK ->", sys.argv[2])
    else:
        print(json_txt)
