# -*- coding: utf-8 -*-
"""每日唯一交易指令：结算昨日 → 采集 → AI 决策 → 固定模板 HTML → 邮件。

纪律约定
  1. 每天只输出一个动作：HOLD（持仓不动）/ BUY / SELL
  2. 指令带明确价格区间与股数，A股按 100 股整数倍、T+1 约束
  3. 次日开盘先核对昨日指令是否触价：未触及即视为未交易，持仓不变
  4. 所有价格、股数在服务端二次校验，模型输出不合规即降级为 HOLD
"""

from __future__ import annotations

import datetime as dt

import numpy as np

from . import ai, config, daily_html, datasource, mailer, news, portfolio, score

ROOT = config.ROOT

# 东方财富平台可交易的保守型资产池（货币/国债/黄金/红利/宽基）
SAFE_POOL = [
    ("518880", "黄金ETF"),
    ("511010", "国债ETF"),
    ("511880", "银华日利ETF"),
    ("512890", "红利低波ETF"),
    ("510300", "沪深300ETF"),
]

ACTION_CN = {"HOLD": "持仓不动", "BUY": "买入", "SELL": "卖出"}


def today_str() -> str:
    return dt.date.today().isoformat()


def session_label(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    if now.weekday() >= 5:
        return "休市（周末）"
    t = now.time()
    if t < dt.time(9, 15):
        return "盘前"
    if t < dt.time(9, 30):
        return "集合竞价"
    if t <= dt.time(11, 30) or dt.time(13, 0) <= t <= dt.time(15, 0):
        return "交易中"
    if t < dt.time(13, 0):
        return "午间休市"
    return "已收盘"


# ---------------------------------------------------------------- 结算

def _touch(ins: dict, high: float, low: float, open_px: float | None) -> tuple[bool, float]:
    lo, hi = float(ins["price_low"]), float(ins["price_high"])
    ref = open_px if open_px else (lo + hi) / 2
    if ins["action"] == "BUY":
        if low <= hi and high >= lo:
            return True, min(max(ref, lo), hi)
    else:
        if high >= lo and low <= hi:
            return True, max(min(ref, hi), lo)
    return False, 0.0


def _settle_one(ins: dict, high: float, low: float, open_px: float | None, check_date: str) -> dict:
    touched, fill = _touch(ins, high, low, open_px)
    rec = {"instruction": ins, "touched": touched, "fill": fill, "date": ins["date"],
           "check_high": high, "check_low": low}
    if not touched:
        portfolio.mark(ins["id"], "missed", check_date, high, low, note="未触及指令区间，视为当日未交易")
        rec["status"] = "missed"
        return rec
    if ins["action"] == "BUY":
        shares = float(ins["shares"] or 0)
        portfolio.apply_buy(ins["symbol"], ins["name"], shares, fill, check_date)
        portfolio.add_trade(check_date, ins["symbol"], ins["name"], "BUY", fill, shares, ins["id"])
        portfolio.mark(ins["id"], "filled", check_date, high, low, fill, note="已触价，按限价成交")
        rec["status"] = "filled"
        rec["shares"] = shares
    else:
        want = float(ins["shares"] or 0)
        sold = portfolio.apply_sell(ins["symbol"], want, fill, check_date)
        if sold <= 0:
            portfolio.mark(ins["id"], "blocked_t1", check_date, high, low, fill, note="触价但无可卖数量（T+1 锁定）")
            rec["status"] = "blocked_t1"
            rec["shares"] = 0
        else:
            portfolio.add_trade(check_date, ins["symbol"], ins["name"], "SELL", fill, sold, ins["id"])
            portfolio.mark(ins["id"], "filled", check_date, high, low, fill, note="已触价，按限价成交")
            rec["status"] = "filled"
            rec["shares"] = sold
    return rec


def settle(cfg: dict | None = None) -> list[dict]:
    """核对所有早于今天的 pending 指令；并按当前快照核对今天的指令。"""
    cfg = cfg or config.load()
    today = today_str()
    out = []

    for ins in portfolio.pending_before(today):
        try:
            d = datasource.daily(ins["symbol"], years=2)
            row = d[d["date"] == ins["date"]]
            if row.empty:
                portfolio.mark(ins["id"], "no_data", note="当日无K线，跳过结算")
                continue
            r = row.iloc[0]
            out.append(_settle_one(ins, float(r["high"]), float(r["low"]), float(r["open"]), ins["date"]))
        except Exception as e:
            portfolio.mark(ins["id"], "no_data", note=f"结算失败: {e}")

    # 当天指令用实时最高/最低核对（午间或收盘后）
    now = dt.datetime.now()
    if now.time() >= dt.time(11, 30):
        for ins in portfolio.pending_today(today):
            if ins["action"] == "HOLD":
                continue
            try:
                q = datasource.quote(ins["symbol"])
                out.append(_settle_one(ins, float(q["high"]), float(q["low"]), float(q.get("open") or 0), today))
            except Exception:
                pass
    return out


# ---------------------------------------------------------------- 采集

def _enrich_positions() -> list[dict]:
    pos = portfolio.positions()
    if not pos:
        return []
    qs = datasource.quotes([p["symbol"] for p in pos])
    total_mv = 0.0
    rows = []
    for p in pos:
        q = qs.get(datasource.full_symbol(p["symbol"])) or datasource.quote(p["symbol"])
        price = float(q.get("price") or p["cost"])
        mv = price * float(p["shares"])
        total_mv += mv
        rows.append({
            **p,
            "name": q.get("name") or p["name"],
            "price": price,
            "pct_chg": q.get("pct_chg"),
            "high": q.get("high"),
            "low": q.get("low"),
            "mv": mv,
            "pnl": (price - float(p["cost"])) * float(p["shares"]),
            "pnl_pct": (price / float(p["cost"]) - 1) * 100 if p["cost"] else 0.0,
            "sellable": float(p["sellable"] or 0),
        })
    for r in rows:
        r["weight"] = mv_pct(r["mv"], total_mv)
    return rows


def mv_pct(mv: float, total_mv: float) -> float:
    return round(mv / total_mv * 100, 2) if total_mv else 0.0


def gather() -> dict:
    cfg = config.load()
    pos = _enrich_positions()
    cash = portfolio.cash()
    mv = sum(p["mv"] for p in pos)
    total = mv + cash

    symbols = [p["symbol"] for p in pos] + [c for c, _ in SAFE_POOL if c not in [p["symbol"] for p in pos]]
    details = {}
    for sym in symbols:
        try:
            details[sym] = score.build_advice(sym, total or cfg["capital"], include_market_ref=False)
        except Exception as e:
            details[sym] = {"symbol": sym, "error": str(e)}

    index = {}
    try:
        idx_q = datasource.quotes(["sh000001", "sh000688", "sz399006", "sh000300"])
        for code, label in (("sh000001", "上证指数"), ("sh000688", "科创50"),
                            ("sz399006", "创业板指"), ("sh000300", "沪深300")):
            q = idx_q.get(code, {})
            index[label] = {"price": q.get("price"), "pct_chg": q.get("pct_chg")}
    except Exception as e:
        index["error"] = str(e)

    breadth = {}
    try:
        breadth = datasource.breadth()
    except Exception as e:
        breadth = {"available": False, "error": str(e)}

    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "today": today_str(),
        "session": session_label(),
        "positions": pos,
        "cash": cash,
        "market_value": mv,
        "total": total,
        "position_pct": round(mv / total * 100, 2) if total else 0.0,
        "details": details,
        "index": index,
        "breadth": breadth,
        "news": news.headlines(),
        "flow": news.sector_flow(),
        "recent": portfolio.recent_instructions(6),
    }


# ---------------------------------------------------------------- 指令

def _round_tick(symbol: str, price: float) -> float:
    _, _, kind = datasource.market_of(symbol)
    return round(price, 2 if kind == "stock" else 3)


def _hold(snap: dict, reason: str) -> dict:
    return {
        "date": snap["today"], "session": snap["session"], "action": "HOLD",
        "symbol": None, "name": None, "price_low": None, "price_high": None,
        "shares": None, "amount": None, "stop_loss": None, "take_profit": None,
        "reason": reason,
        "macro_summary": "", "micro_summary": "", "flow_summary": "",
        "value_logic": "", "position_plan": "", "risk": "",
        "confidence": 0.0, "source": "rule",
    }


def rule_instruction(snap: dict) -> dict:
    """确定性兜底：满仓且趋势偏弱 → 减仓到保守资产；否则不动。"""
    pos = snap["positions"]
    if not pos:
        return _hold(snap, "空仓状态，规则引擎不主动开仓，等待 AI 给出机会")

    def mid_of(sym: str):
        d = snap["details"].get(sym) or {}
        if d.get("error"):
            return None
        return {s["key"]: s.get("score") for s in d.get("scores", [])}.get("mid")

    weakest = min(pos, key=lambda p: (mid_of(p["symbol"]) if mid_of(p["symbol"]) is not None else 0))
    w_mid = mid_of(weakest["symbol"])
    if snap["position_pct"] >= 80 and w_mid is not None and w_mid < -0.35 and weakest["sellable"] >= 100:
        shares = int(weakest["sellable"] // 2 // 100 * 100)
        if shares >= 100:
            px = float(weakest["price"])
            return {
                **_hold(snap, f"{weakest['name']} 中期分数 {w_mid:+.2f} 偏弱且仓位 {snap['position_pct']}% 过满，减半仓"),
                "action": "SELL", "symbol": weakest["symbol"], "name": weakest["name"],
                "price_low": _round_tick(weakest["symbol"], px * 0.996),
                "price_high": _round_tick(weakest["symbol"], px * 1.004),
                "shares": shares, "amount": round(shares * px, 2),
                "stop_loss": None, "take_profit": None,
                "confidence": 0.55,
            }
    return _hold(snap, "规则引擎未发现需要调整的信号，保持现有结构")


def _validate(data: dict, snap: dict) -> dict:
    """硬约束校验：不满足即降级 HOLD。"""
    action = str(data.get("action", "HOLD")).upper()
    if action not in ("BUY", "SELL"):
        return _hold(snap, str(data.get("reason") or "无优势机会，保持不动"))

    symbol = str(data.get("symbol") or "").strip()
    holdings = {p["symbol"]: p for p in snap["positions"]}
    allowed = set(holdings) | {c for c, _ in SAFE_POOL}
    if symbol not in allowed:
        return _hold(snap, f"模型给出不在允许池内的标的 {symbol}，已降级为不动")

    try:
        price = float(datasource.quote(symbol)["price"])
    except Exception:
        return _hold(snap, f"{symbol} 行情不可用，降级为不动")

    lo = float(data.get("price_low") or 0)
    hi = float(data.get("price_high") or 0)
    if not (0 < lo <= hi):
        return _hold(snap, "价格区间无效，降级为不动")
    if abs(lo / price - 1) > 0.05 or abs(hi / price - 1) > 0.05:
        return _hold(snap, "价格区间偏离现价超过 5%，降级为不动")

    shares = int(float(data.get("shares") or 0) // 100 * 100)
    if shares < 100:
        return _hold(snap, "股数不足 1 手，降级为不动")

    if action == "SELL":
        avail = int(holdings.get(symbol, {}).get("sellable", 0) // 100 * 100)
        if avail < 100:
            return _hold(snap, f"{symbol} 无可卖数量（T+1 或未持仓），降级为不动")
        shares = min(shares, avail)
    else:
        max_shares = int(snap["cash"] // (hi * 100) * 100)
        if max_shares < 100:
            return _hold(snap, "现金不足 1 手，降级为不动")
        shares = min(shares, max_shares)

    name = (holdings.get(symbol) or {}).get("name") or dict(SAFE_POOL).get(symbol) or symbol
    return {
        "date": snap["today"], "session": snap["session"], "action": action,
        "symbol": symbol, "name": name,
        "price_low": _round_tick(symbol, lo), "price_high": _round_tick(symbol, hi),
        "shares": shares, "amount": round(shares * hi, 2),
        "stop_loss": float(data["stop_loss"]) if data.get("stop_loss") else None,
        "take_profit": float(data["take_profit"]) if data.get("take_profit") else None,
        "reason": str(data.get("reason") or ""),
        "macro_summary": str(data.get("macro_summary") or ""),
        "micro_summary": str(data.get("micro_summary") or ""),
        "flow_summary": str(data.get("flow_summary") or ""),
        "value_logic": str(data.get("value_logic") or ""),
        "position_plan": str(data.get("position_plan") or ""),
        "risk": str(data.get("risk") or ""),
        "confidence": float(data.get("confidence") or 0),
        "source": data.get("source") or "ai",
    }


def build_prompt(snap: dict) -> str:
    L = []
    L += [
        "你是严格执行纪律的A股交易助理。基于下面由程序固定采集的数据，给出【今天唯一的】交易指令。",
        "只允许一个动作：HOLD（持仓不动）/ BUY（买入）/ SELL（卖出）。宁可不动，也不给模糊建议。",
        "输出必须是一个 JSON 对象，不要 markdown 代码块，不要多余文字。",
        "",
        f"## 时间\n{snap['generated_at']}  {snap['session']}  交易日 {snap['today']}",
        "",
        "## 账户",
        f"- 总资产 {snap['total']:.2f} 元；持仓市值 {snap['market_value']:.2f}；现金 {snap['cash']:.2f}；仓位 {snap['position_pct']}%",
    ]
    if snap["positions"]:
        L.append("- 持仓明细（T+1 可卖数量为今日可卖上限）：")
        for p in snap["positions"]:
            L.append(
                f"  · {p['symbol']} {p['name']} {p['shares']:.0f}股 成本{p['cost']:.3f} 现价{p['price']:.3f} "
                f"浮盈{p['pnl_pct']:+.2f}% 占比{p['weight']}% 今日可卖{p['sellable']:.0f}股"
            )
    else:
        L.append("- 当前空仓")

    L += ["", "## 指数"]
    for k, v in snap["index"].items():
        if isinstance(v, dict):
            L.append(f"- {k}: {v.get('price')} ({v.get('pct_chg')}%)")
    b = snap.get("breadth") or {}
    if b.get("available"):
        L.append(f"- 涨跌家数: 上涨{b.get('up')} 下跌{b.get('down')} 涨停{b.get('limit_up')} 跌停{b.get('limit_down')}")

    L += ["", "## 标的指标（持仓 + 保守资产池）"]
    for sym, d in snap["details"].items():
        if d.get("error"):
            L.append(f"- {sym}: 数据不可用（{d['error']}）")
            continue
        q, lv = d["quote"], d["levels"]
        sc = {s["key"]: s for s in d["scores"]}
        L.append(
            f"- {sym} {d['name']} 现价{q.get('price')} 涨跌{q.get('pct_chg')}% 量比{q.get('vol_ratio')} "
            f"ATR{lv['atr_pct']}% | 短{sc['short']['score']:+.2f} 中{sc['mid']['score']:+.2f} 长{sc['long']['score']:+.2f} "
            f"| 支撑{lv['supports'][0]['price'] if lv['supports'] else '-'} 阻力{lv['resistances'][0]['price'] if lv['resistances'] else '-'}"
        )

    fl = snap["flow"]
    if fl.get("available"):
        L += ["", "## 行业资金流（亿元）"]
        L.append("净流入前列: " + "；".join(f"{r['name']} {r['net']:+.2f}" for r in fl["inflow"][:6]))
        L.append("净流出前列: " + "；".join(f"{r['name']} {r['net']:+.2f}" for r in fl["outflow"][:6]))

    nw = snap["news"]
    if nw.get("available"):
        L += ["", "## 消息面（固定采集，按标签分类）"]
        L += news.macro_lines(nw)

    L += [
        "",
        "## 硬约束（违反即被判为无效，系统会自动改成 HOLD）",
        "1. SELL 只能卖当前持仓，shares ≤ 该标的今日可卖数量，且为 100 的整数倍；A股 T+1，今天买的今天不能卖。",
        "2. BUY 只能买上面列出的标的（持仓 + 保守资产池：518880 黄金ETF / 511010 国债ETF / 511880 银华日利 / 512890 红利低波 / 510300 沪深300）；shares 为 100 的整数倍，金额不得超过现金。",
        "3. price_low ≤ price_high，且两者都必须在现价 ±5% 以内；限价单次日按此区间挂。",
        "4. 若信号不足以支撑明确操作，必须输出 HOLD，不要为了给建议而交易。",
        "5. 若满仓且无更好标的，只能选择 HOLD 或 SELL 部分换入保守资产，不允许加杠杆。",
        "",
        "## 输出 JSON",
        "{",
        '  "action": "HOLD|BUY|SELL",',
        '  "symbol": "代码或null", "name": "名称或null",',
        '  "price_low": 0.000, "price_high": 0.000,',
        '  "shares": 0, "stop_loss": 0.000, "take_profit": 0.000,',
        '  "macro_summary": "宏观总结，120字内，必须引用上面给出的数据/消息",',
        '  "micro_summary": "微观与资金面总结，120字内，含板块资金流与技术位",',
        '  "flow_summary": "资金与板块异动一句话",',
        '  "value_logic": "长期价值支撑逻辑，100字内",',
        '  "position_plan": "仓位安排：保持结构还是切换，给出目标仓位百分比",',
        '  "reason": "为什么今天做这个动作，80字内",',
        '  "risk": "主要风险，60字内",',
        '  "confidence": 0.0',
        "}",
    ]
    return "\n".join(L)


def decide(snap: dict, use_ai: bool = True) -> dict:
    base = rule_instruction(snap)
    if not use_ai or not ai.enabled():
        return base
    try:
        data = ai.ask(build_prompt(snap))
        data["source"] = "ai:" + ai.model()
        out = _validate(data, snap)
        # 叙述性字段即使校验失败也保留，方便阅读
        for k in ("macro_summary", "micro_summary", "flow_summary", "value_logic", "position_plan", "risk"):
            if not out.get(k) and data.get(k):
                out[k] = str(data[k])
        if not out.get("reason") and data.get("reason"):
            out["reason"] = str(data["reason"])
        out["source"] = data["source"]
        return out
    except Exception as e:
        base["risk"] = f"AI 调用失败，已回退规则引擎：{e}"
        base["source"] = "rule(fallback)"
        return base


def run(use_mail: bool = False, use_ai: bool = True, out: str | None = None) -> dict:
    cfg = config.load()
    portfolio.init()
    settled = settle(cfg)
    snap = gather()
    snap["settled"] = settled
    decision = decide(snap, use_ai)

    html = daily_html.render(snap, decision)
    outbox = ROOT / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    path = out or (outbox / f"daily_{dt.datetime.now():%Y%m%d_%H%M}.html")
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")

    portfolio.supersede_pending(snap["today"])
    if decision["action"] != "HOLD":
        portfolio.save_instruction(decision)

    subject = f"【A股指令】{snap['today']} {ACTION_CN[decision['action']]}"
    if decision["action"] != "HOLD":
        subject += f" {decision['name']}({decision['symbol']}) {decision['price_low']}~{decision['price_high']}"

    result = {"html": str(path), "subject": subject, "action": decision["action"],
              "source": decision.get("source"), "sent": False, "settled": len(settled)}
    if use_mail:
        ok, msg = mailer.send_html(subject, html, cfg)
        result["sent"] = ok
        result["mail_message"] = msg
    return result