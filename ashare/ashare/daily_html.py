# -*- coding: utf-8 -*-
"""每日指令邮件模板：固定版式，纯内联样式 + 表格，兼容主流邮箱。"""

from __future__ import annotations

from html import escape as esc

RED = "#c62828"   # A股：涨/买入
GREEN = "#2e7d32"  # 跌/卖出
GREY = "#6b7280"

ACTION_STYLE = {
    "BUY": ("买入", RED),
    "SELL": ("卖出", GREEN),
    "HOLD": ("持仓不动", GREY),
}


def _money(v) -> str:
    return "-" if v is None else f"{float(v):,.2f}"


def _pct(v) -> str:
    if v is None:
        return "-"
    v = float(v)
    color = RED if v > 0 else (GREEN if v < 0 else GREY)
    return f'<span style="color:{color}">{v:+.2f}%</span>'


def _th(text: str, align: str = "left") -> str:
    return (f'<th align="{align}" style="padding:8px 10px;background:#f3f4f6;border-bottom:1px solid #e5e7eb;'
            f'font-size:12px;color:#374151;font-weight:600;white-space:nowrap">{text}</th>')


def _td(text: str, align: str = "left", color: str = "#111827", bold: bool = False) -> str:
    weight = "600" if bold else "400"
    return (f'<td align="{align}" style="padding:8px 10px;border-bottom:1px solid #f0f0f0;'
            f'font-size:13px;color:{color};font-weight:{weight}">{text}</td>')


def _section(title: str, body: str, subtitle: str = "") -> str:
    sub = f'<div style="font-size:12px;color:{GREY};margin-top:2px">{esc(subtitle)}</div>' if subtitle else ""
    return f"""
<table width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px 0;border:1px solid #e5e7eb;border-radius:8px;border-collapse:separate">
  <tr><td style="padding:14px 18px 6px 18px">
    <div style="font-size:15px;font-weight:700;color:#111827">{esc(title)}</div>{sub}
  </td></tr>
  <tr><td style="padding:6px 18px 16px 18px">{body}</td></tr>
</table>"""


def _instruction_card(d: dict) -> str:
    label, color = ACTION_STYLE[d["action"]]
    if d["action"] == "HOLD":
        main = f'<div style="font-size:34px;font-weight:800;color:{color};letter-spacing:2px">持仓不动 · 今日不交易</div>'
        detail = ('<div style="font-size:14px;color:#374151;margin-top:10px">'
                  '今日不挂单、不调仓，按现有结构继续持有；下一次报告重新评估。</div>')
    else:
        main = (f'<div style="font-size:34px;font-weight:800;color:{color};letter-spacing:2px">'
                f'{label} {esc(str(d["name"]))}</div>')
        detail = f"""
<div style="font-size:15px;color:#111827;margin-top:10px">
  代码 <b>{esc(str(d["symbol"]))}</b> ｜ 挂单价 <b style="color:{color}">{d["price_low"]:.3f} – {d["price_high"]:.3f}</b>
  ｜ 数量 <b>{int(d["shares"])} 股</b> ｜ 约 <b>{_money(d["amount"])} 元</b>
</div>
<div style="font-size:12px;color:{GREY};margin-top:8px">
  执行方式：限价单，价格区间内挂单；区间内未成交则视为当日未交易，次日重新评估。
  {"止损 " + f"{d['stop_loss']:.3f}" if d.get("stop_loss") else ""}
  {"｜目标 " + f"{d['take_profit']:.3f}" if d.get("take_profit") else ""}
</div>"""
    return f"""
<table width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px 0;border:2px solid {color};border-radius:10px">
  <tr><td style="padding:18px 22px;background:#ffffff">
    <div style="font-size:11px;color:{GREY};letter-spacing:3px;margin-bottom:6px">TODAY'S ONLY ACTION</div>
    {main}{detail}
  </td></tr>
</table>"""


def _reason_block(d: dict) -> str:
    m = d.get("macro_summary") or "-"
    mi = d.get("micro_summary") or "-"
    fl = d.get("flow_summary") or "-"
    vl = d.get("value_logic") or "-"
    pp = d.get("position_plan") or "-"
    why = d.get("reason") or "-"
    rk = d.get("risk") or "-"
    body = f"""
<table width="100%" cellpadding="0" cellspacing="0">
  <tr><td style="padding:4px 0 10px 0;font-size:13px;color:#111827;line-height:1.75">
    <b>决策依据：</b>{esc(why)}
  </td></tr>
  <tr><td style="padding:0 0 8px 0;font-size:13px;color:#111827;line-height:1.75">
    <b>仓位安排：</b>{esc(pp)}
  </td></tr>
  <tr><td style="padding:0;font-size:13px;color:#111827;line-height:1.75">
    <b>主要风险：</b>{esc(rk)}
  </td></tr>
</table>"""
    macro = _section("宏观环境", f'<div style="font-size:13px;line-height:1.8;color:#111827">{esc(m)}</div>')
    micro = _section("微观与资金", f'<div style="font-size:13px;line-height:1.8;color:#111827">{esc(mi)}<br><br>{esc(fl)}</div>')
    value = _section("长期价值支撑", f'<div style="font-size:13px;line-height:1.8;color:#111827">{esc(vl)}</div>')
    return _section("今日决策", body) + macro + micro + value


def _positions(rows: list[dict]) -> str:
    if not rows:
        return _section("持仓核对", '<div style="font-size:13px;color:#111827">当前空仓</div>')
    trs = []
    for p in rows:
        color = RED if p["pnl"] >= 0 else GREEN
        trs.append(
            "<tr>"
            + _td(f'{esc(str(p["symbol"]))} {esc(str(p["name"]))}', bold=True)
            + _td(f'{p["shares"]:.0f}', "right")
            + _td(f'{p["cost"]:.3f}', "right")
            + _td(f'{p["price"]:.3f}', "right")
            + _td(f'<span style="color:{color}">{p["pnl_pct"]:+.2f}%</span>', "right")
            + _td(f'{p["mv"]:,.0f}', "right")
            + _td(f'{p["weight"]}%', "right")
            + _td(f'{p["sellable"]:.0f}', "right")
            + "</tr>"
        )
    body = f"""
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">
<tr>{_th("标的")}{_th("持股", "right")}{_th("成本", "right")}{_th("现价", "right")}{_th("浮盈", "right")}{_th("市值", "right")}{_th("占比", "right")}{_th("可卖(T+1)", "right")}</tr>
{''.join(trs)}
</table>"""
    return _section("持仓核对", body, "可卖数量为今日可卖上限，T+1 买入部分不可卖")


def _settled(records: list[dict]) -> str:
    if not records:
        return ""
    trs = []
    for r in records:
        ins = r["instruction"]
        name = f'{ins.get("symbol") or "-"} {ins.get("name") or ""}'.strip()
        status = {
            "filled": '<span style="color:#c62828;font-weight:600">已触价成交</span>',
            "missed": '<span style="color:#2e7d32;font-weight:600">未触价 · 未交易</span>',
            "blocked_t1": '<span style="color:#6b7280;font-weight:600">触价但T+1锁定</span>',
        }.get(r["status"], r["status"])
        trs.append(
            "<tr>" + _td(ins["date"]) + _td(name) + _td(ins["action"])
            + _td(f'{ins.get("price_low")}~{ins.get("price_high")}')
            + _td(f'高{r.get("check_high", ins.get("check_high"))} / 低{r.get("check_low", ins.get("check_low"))}')
            + _td(status) + "</tr>"
        )
    body = f"""
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">
<tr>{_th("日期")}{_th("标的")}{_th("动作")}{_th("指令区间")}{_th("当日高低")}{_th("核对结果")}</tr>
{''.join(trs)}
</table>"""
    return _section("上次指令核对", body)


def _flows(f: dict) -> str:
    if not f.get("available"):
        return _section("板块资金流向", '<div style="font-size:13px;color:#6b7280">数据源暂不可用</div>')
    def rows(items, color):
        out = []
        for r in items[:6]:
            out.append(
                "<tr>" + _td(esc(r["name"])) + _td(f'{r["pct"]:+.2f}%', "right", RED if r["pct"] > 0 else GREEN)
                + _td(f'{r["net"]:+.2f} 亿', "right", color, True) + _td(esc(r.get("leader") or "-")) + "</tr>"
            )
        return "".join(out)
    body = f"""
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">
<tr>{_th("净流入行业")}{_th("涨跌", "right")}{_th("主力净额", "right")}{_th("领涨股")}</tr>
{rows(f["inflow"], RED)}
<tr><td colspan="4" style="height:6px"></td></tr>
<tr>{_th("净流出行业")}{_th("涨跌", "right")}{_th("主力净额", "right")}{_th("领涨股")}</tr>
{rows(f["outflow"], GREEN)}
</table>"""
    return _section("板块资金流向异动", body, "按主力净额排序，单位亿元")


def render(snap: dict, d: dict) -> str:
    label, color = ACTION_STYLE[d["action"]]
    pos_pct = snap["position_pct"]
    source = d.get("source") or "-"
    header = f"""
<div style="font-size:12px;color:{GREY};letter-spacing:2px">ASHARE DAILY DISCIPLINE</div>
<div style="font-size:24px;font-weight:800;color:#111827;margin:6px 0 4px 0">每日交易指令 · {snap['today']}</div>
<div style="font-size:12px;color:{GREY}">生成 {snap['generated_at']} ｜ {snap['session']} ｜ 结论来源 {esc(source)}</div>
"""

    account = f"""
<table width="100%" cellpadding="0" cellspacing="0">
<tr>
  <td style="padding:6px 0;font-size:13px">总资产 <b>{_money(snap['total'])}</b> 元</td>
  <td style="padding:6px 0;font-size:13px">持仓市值 <b>{_money(snap['market_value'])}</b> 元</td>
  <td style="padding:6px 0;font-size:13px">现金 <b>{_money(snap['cash'])}</b> 元</td>
  <td style="padding:6px 0;font-size:13px">仓位 <b>{pos_pct}%</b></td>
</tr>
</table>"""

    idx_rows = "".join(
        "<tr>" + _td(k) + _td(str(v.get("price") or "-"), "right") + _td(_pct(v.get("pct_chg")), "right") + "</tr>"
        for k, v in snap["index"].items() if isinstance(v, dict)
    )
    idx = f"""
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">
<tr>{_th("指数")}{_th("点位", "right")}{_th("涨跌", "right")}</tr>{idx_rows}
</table>"""

    body = f"""
<div style="background:#f9fafb;padding:24px 0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" style="max-width:760px;margin:0 auto;background:#ffffff;padding:24px 26px;border-radius:10px">
<tr><td>{header}</td></tr>
<tr><td>{_instruction_card(d)}</td></tr>
<tr><td>{_reason_block(d)}</td></tr>
<tr><td>{_section("账户", account)}</td></tr>
<tr><td>{_positions(snap["positions"])}</td></tr>
<tr><td>{_settled(snap.get("settled") or [])}</td></tr>
<tr><td>{_section("指数", idx)}</td></tr>
<tr><td>{_flows(snap.get("flow") or {})}</td></tr>
<tr><td style="padding-top:8px;border-top:1px solid #e5e7eb;font-size:11px;color:{GREY};line-height:1.7">
本邮件由程序按固定规则生成，仅作研究与纪律执行参考，不构成投资建议。A股 T+1、有涨跌停限制，
止损价不保证成交价。指令未触价即视为当日未交易，持仓不变。请以自己的实际成交为准。
</td></tr>
</table>
</div>"""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股每日指令 {snap['today']}</title></head>
<body style="margin:0;padding:0;background:#f9fafb">{body}</body></html>"""