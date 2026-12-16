# -*- coding: utf-8 -*-
"""决策带生成器：把「判断素材」压成「一条动作 + 两条互斥路径」。

口径（2026-12-01 与用户确认）：
1. 每行必须有一个动作标签，用户不再自己翻译「贴压力 / 等方向」。
2. A（突破）与 B（回落）互斥：A 的加仓只在触发位上方做，B 的承接只在站不上触发位时才有意义。
3. 加仓位与失效位间距 < 2% 时强制标「只认收盘」，并把带宽写出来。
4. 承接位距现价 > 5% 时写「回踩太远不挂单」，B 路径改口为「先不参与」——不给用户一个 10% 外的数字让它以为在等机会。
5. 数据日期与生成时间分开标。

两处使用方：
- preview-standalone.html：本文件 main() 直接把 DATA 渲染上去（静态预览）。
- update.py：main() 里把 verdict_of 的结果拼成 items 调 render_band()。
"""

import datetime
import io
import os
import shutil

CSS = """
.vact{display:inline-block;padding:2px 9px;border-radius:6px;background:#fff3da;color:#8a5a10;
      font-weight:800;font-size:12px;margin-right:7px;white-space:nowrap}
.vlvl{font-size:11.5px;color:#7a828f;white-space:nowrap}
.vnote{font-size:11.5px;color:#9a9aa0;margin-top:5px;line-height:1.5}
.vhd{float:right;font-weight:400;font-size:11.5px;color:#9a9aa0;padding-top:2px}
/* 决策带里的长句必须能折行：nowrap + .vband{overflow:hidden} 会在手机右边缘直接裁掉 */
.vchip{white-space:normal;word-break:break-word;border-radius:10px;line-height:1.45}
@media (max-width:480px){
  .vband h3{font-size:12.5px;padding:8px 11px}
  .vhd{float:none;display:block;padding-top:3px}
  .vrow{gap:2px;padding:10px 11px}
  .vname{min-width:0;width:100%;font-size:13.5px}
  .vname .px{display:inline !important;font-size:12px !important;margin-left:6px}
  .vmain{flex:1 1 100%;font-size:13px}
  .vact{font-size:11.5px;margin-right:5px}
  .vlvl{font-size:11px}
  .vchip{font-size:11.5px;padding:3px 8px}
  .vnote{font-size:11px}
}
"""


def act_label(d):
    """动作标签：优先用 verdict_of 生成的动作（与标题/价位同源），
    不再用 gt 二次生成——否则科创50 绿灯会被写成"观察·未到触发"，与"持有"打架。"""
    act = d.get("act")
    if not act:
        trig, price = d.get("trig"), d["price"]
        if not trig:
            return "空仓等"
        gt = trig / price - 1
        if gt < -0.005:
            act = "已突破 · 可加 1/3"
        elif gt <= 0.01:
            act = "不追 · 空仓等收盘"
        else:
            act = "观察 · 未到触发"
    gs = (d["sup"] / d["price"] - 1) if d.get("sup") else 0
    if gs < -0.05:
        act += " · 回踩太远不挂单"
    return act


def say_of(d):
    """一句话：绿档讲"持有/回踩加"，其余只讲「离触发位多远」，不讲情绪。"""
    if (d.get("act") or "").startswith("持有"):
        return d.get("say") or "结构未坏，持有；回踩下方支撑不破才加，收盘跌破失效价撤。"
    trig, price = d.get("trig"), d["price"]
    if not trig:
        return d.get("say") or ""
    gt = trig / price - 1
    if gt <= 0.01:
        return ("现价贴 %.2f，只差 %.2f 点（%+.2f%%）；收盘站上才算突破，否则继续等。"
                % (trig, trig - price, gt * 100))
    if gt > 0.01:
        return "离开触发位 %.2f 还有 %+.2f%%，没到就不动手。" % (trig, gt * 100)
    return "已在 %.2f 上方 %+.2f%%，按 A 路径处理。" % (trig, gt * 100)


def row_html(d):
    head = ('<div class="vrow"><div class="vname">%s<span class="px" style="display:block;'
            'font-weight:400;font-size:12px;color:#7a828f">%.2f</span></div>'
            '<div class="vmain">' % (d["name"], d["price"]))
    trig, sup, inv = d.get("trig"), d.get("sup"), d.get("inv")
    tag = ('<div><span class="vact">%s</span><span class="vlvl">%s</span></div>'
           % (act_label(d), d.get("lvl") or ""))
    body = "<b>%s</b>" % (d.get("say") or say_of(d))

    # 结构不稳（红灯 / 还没形成可用中枢）：不给买入触发，但给观察位/失效位。
    # 2026-12-17：红灯不能只剩“空仓”，否则首屏表头的“触发·失效”落空，用户不知道何时该改主意。
    if not (trig and sup and inv) or sup <= inv:
        chips = ""
        if d.get("watch"):
            chips += '<span class="vchip">%s</span>' % d["watch"]
        chips += '<span class="vchip size">%s</span>' % (d.get("size") or "空仓，不设挂单")
        note_html = ('<div class="vnote">%s</div>' % d["note"]) if d.get("note") else ""
        return (head + tag + body +
                '<div class="vchips">%s</div>' % chips +
                note_html + '</div></div>')

    gt = trig / d["price"] - 1
    gs = sup / d["price"] - 1
    # 2026-12-03 修正：
    # 1) A 路径的止损改用结构位 inv（30min 中枢下沿），不再用触发位 trig 本身
    #    （旧版"收盘跌回 trig 下方"＝零距离止损，且与 B 路径的 inv 口径不一致）。
    # 2) B 路径只有承接位 sup 在现价下方才成立。旧版把 update.py 的 add_zone（突破后
    #    回踩位）直接当"回落承接位"，三个指数都出现"承接位比现价高 0.3%~2.3%"的反向路径。
    aw = inv / trig - 1
    a_bw = "，带宽 %.2f%%%s" % (abs(aw) * 100, " 只认收盘" if abs(aw) < 0.02 else "")
    # 2026-12-09：chip 必须带级别。触发/失效位全部取自 30min 中枢（绿档除外），
    # 不标级别会被读成日线结论——用户原话「给结论的时候还要加上级别」。
    a_chip = d.get("achip") or ('A(30min) 突破 收盘&gt;%.2f 加 1/3（回踩不破 %.2f 持有）'
                                '｜止损 收盘&lt;%.2f%s' % (trig, trig, inv, a_bw))
    down = d.get("down") or {}
    if d.get("bchip"):
        # 2026-12-11：三类买卖点状态机自己给 chips（买点写死、中枢只作当日支撑/压力），
        # 不再按「触发/承接」旧模板重新拼，避免同一天两种说法。
        b_chip = d["bchip"]
        note = d.get("note") or ""
    elif sup < d["price"]:
        w = inv / sup - 1
        bw = "，带宽 %.2f%%%s" % (abs(w) * 100, " 只认收盘" if abs(w) < 0.02 else "")
        if down.get("zg") and abs(down["zg"] - sup) < 0.005:
            # 2026-12-08：B 路径必须写清「跌破哪条线进入哪个中枢、破哪条才是下一档」。
            # 旧版只写「承接 X｜止损 Y」，用户看不出 Y 是下方中枢的哪条边。
            nxt = ("，下一档看 " + down["next"]) if down.get("next") else ""
            b_chip = ('B(30min) 回落 %.2f（%+.2f%%）进下方 30min 中枢 %.2f~%.2f'
                      '｜收盘破 %.2f 走坏%s%s'
                      % (sup, gs * 100, down["zd"], down["zg"], down["zd"], nxt, bw))
            note = ("A/B 互斥：站不上 %.2f 就走 B——回落到 %.2f 是下方中枢上沿；"
                    "收盘破 %.2f 才结构走坏。站上了，只在 %.2f 上方做。"
                    % (trig, sup, down["zd"], trig))
        else:
            b_chip = ('B(30min) 回落 承接 %.2f（%+.2f%%）｜止损 收盘&lt;%.2f%s'
                      % (sup, gs * 100, inv, bw))
            note = ("A/B 互斥：站不上 %.2f，B 才成立；站上了，只在 %.2f 上方做，"
                    "别再等跌回 %.2f。" % (trig, trig, sup))
    else:
        b_chip = ('B(30min) 暂不成立（承接 %.2f 在现价上方）｜站不上 %.2f 就空仓等'
                  % (sup, trig))
        note = ("A/B 互斥：站不上 %.2f，承接位 %.2f 还在现价上方，不挂单；"
                "站上了，只在 %.2f 上方做。" % (trig, sup, trig))
    if d.get("size"):
        note = (note + "｜" if note else "") + "仓位口径：%s" % d["size"]
    # 2026-12-16：首笔仓位只认 verdict 的 buy 标记。支撑触发价在现价下方
    # 不等于“今天可买”（上证 3585.22 一例）；空仓等回踩一律 0。
    size_txt = "首笔 1/3 仓 · 今日可买 %s" % ("1/3" if d.get("buy") else "0")
    chips = (
        '<span class="vchip trig">%s</span>'
        '<span class="vchip addz">%s</span>'
        '<span class="vchip size">%s</span>'
        % (a_chip, b_chip, size_txt)
    )
    return head + tag + body + '<div class="vchips">%s</div>' % chips + \
        '<div class="vnote">%s</div></div></div>' % note


def render_band(items, data_date, gen_at=None):
    gen_at = gen_at or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    head = ('<div class="vband"><h3>今天只看这一行（动作 · 级别 · 触发 · 失效 · 仓位）'
            '<span class="vhd">数据截至 %s 收盘 · 生成 %s</span></h3>' % (data_date, gen_at))
    return head + "".join(row_html(d) for d in items) + "</div>"


# ---------------------------------------------------------------- 静态预览用
DATA = [
    dict(name="上证指数", price=3674.49, trig=3674.82, sup=3585.22, inv=3565.59,
         lvl="30min 级别｜日线中枢内"),
    dict(name="创业板指", price=2542.18, trig=2548.11, sup=2248.30, inv=2222.77,
         lvl="30min 级别｜日线中枢内"),
    dict(name="科创50", price=1422.00, trig=1430.00, sup=1277.34, inv=1256.53,
         lvl="30min 级别｜日线上方"),
]
DATA_DATE = "2026-11-30"


def _patch(path, band, css):
    with io.open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    hit = [i for i, ln in enumerate(lines) if 'class="vband"' in ln]
    assert len(hit) == 1, "vband 行定位失败: %r" % hit
    lines[hit[0]] = band
    text = "\n".join(lines)
    idx = text.rfind("</style>")
    assert idx != -1, "找不到 </style>"
    return text[:idx] + css + text[idx:]


def _fix_tag(text, old, new, expect=1):
    n = text.count(old)
    assert n == expect, "替换命中 %d 次（期望 %d）: %s" % (n, expect, old[:60])
    return text.replace(old, new)


def main():
    site = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")
    path = os.path.join(site, "preview-standalone.html")
    bak = path + ".bak-20261201-verdict"
    if os.path.exists(bak):
        shutil.copy2(bak, path)          # 幂等：每次从原始版重放
    else:
        shutil.copy2(path, bak)

    text = _patch(path, render_band(DATA, DATA_DATE), CSS)
    text = _fix_tag(text, "生成 2026-12-01 05:50</div>", "</div>")

    # 月线口径：价格在中枢上方，不是中枢在上方
    text = _fix_tag(text, "月线中枢 3041~3419（在上方）", "月线中枢 3041~3419（价格在其上方）")
    text = _fix_tag(text, "月线中枢 854~1168（在上方）", "月线中枢 854~1168（价格在其上方）")

    # 关键位：MA20 低于现价就是支撑，不能挂在压力表
    text = _fix_tag(text,
                    '<tr><td>MA20</td><td class="n">3606.84</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">3506.03</td></tr>',
                    '<tr><td>30min 上中枢下沿</td><td class="n">3674.82</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>MA20</td><td class="n">3606.84</td></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">3506.03</td></tr>')
    text = _fix_tag(text,
                    '<tr><td>MA20</td><td class="n">2388.85</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>月线中枢上沿</td><td class="n">2661.28</td></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">2589.80</td></tr>',
                    '<tr><td>压力位</td><td class="n">2548.11</td></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">2589.80</td></tr>'
                    '<tr><td>月线中枢上沿</td><td class="n">2661.28</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>MA20</td><td class="n">2388.85</td></tr>')
    text = _fix_tag(text,
                    '<tr><td>MA20</td><td class="n">1257.78</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">1257.48</td></tr>',
                    '<tr><td>压力位</td><td class="n">1430.00</td></tr></table>\n'
                    '  <table style="margin-top:8px"><tr><th>支撑</th><th class="n">点位</th></tr>'
                    '<tr><td>MA20</td><td class="n">1257.78</td></tr>'
                    '<tr><td>0.618 回撤</td><td class="n">1257.48</td></tr>')

    # 创业板支撑带在现价下方，方向词写反了
    text = _fix_tag(text, "支撑带 需涨 1.20%", "支撑带 需跌 1.20%")

    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print("patched:", path)


if __name__ == "__main__":
    main()
