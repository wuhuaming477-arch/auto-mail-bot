# -*- coding: utf-8 -*-
"""机构持仓、ETF 资金流、央行储备、财经日历（全部公开数据）。"""

from __future__ import annotations

import datetime as dt
import json
import re
import time

import requests

from . import config

CACHE = config.ROOT / "cache"
UA = {"User-Agent": "Mozilla/5.0"}


def _cached(name: str, ttl: int, fn):
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"{name}.json"
    if p.exists() and time.time() - p.stat().st_mtime < ttl:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    data = fn()
    if data:
        try:
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return data


def cftc_gold() -> dict:
    """CFTC 黄金期货持仓（周频，CFTC 官网旧版报表，无需密钥）。"""

    def fetch():
        r = requests.get("https://www.cftc.gov/dea/futures/deacmxsf.htm", headers=UA, timeout=25)
        t = r.text
        i = t.find("GOLD - COMMODITY EXCHANGE INC.")
        if i < 0:
            return {}
        seg = t[i : i + 2500]
        date_m = re.search(r"POSITIONS AS OF\s+([\d/]+)", seg)
        oi_m = re.search(r"OPEN INTEREST:\s*([\d,]+)", seg)
        lines = seg.splitlines()
        vals = None
        for idx, line in enumerate(lines):
            if "COMMITMENTS" in line:
                for l2 in lines[idx + 1 : idx + 4]:
                    nums = re.findall(r"-?\d[\d,]*", l2)
                    if len(nums) >= 9:
                        vals = [int(x.replace(",", "")) for x in nums[:9]]
                        break
            if vals:
                break
        chg = None
        for idx, line in enumerate(lines):
            if "CHANGES FROM" in line:
                for l2 in lines[idx + 1 : idx + 4]:
                    nums = re.findall(r"-?\d[\d,]*", l2)
                    if len(nums) >= 9:
                        chg = [int(x.replace(",", "")) for x in nums[:9]]
                        break
            if chg:
                break
        if not vals:
            return {}
        return {
            "date": date_m.group(1) if date_m else "",
            "open_interest": int(oi_m.group(1).replace(",", "")) if oi_m else None,
            "nc_long": vals[0], "nc_short": vals[1], "nc_spreads": vals[2],
            "nc_net": vals[0] - vals[1],
            "nc_net_chg": (chg[0] - chg[1]) if chg else None,
            "comm_long": vals[3], "comm_short": vals[4],
        }

    return _cached("cftc", 21600, fetch)


def etf_holdings() -> dict:
    """全球黄金 ETF 总库存（吨）与日增减。"""

    def fetch():
        import akshare as ak

        df = ak.macro_cons_gold()
        df = df.tail(25)
        last = df.iloc[-1]
        prev = df.iloc[-2]
        return {
            "date": str(last["日期"]),
            "tonnes": round(float(last["总库存"]), 2),
            "chg_1d": round(float(last["增持/减持"]), 2),
            "chg_5d": round(float(last["总库存"]) - float(df.iloc[-6]["总库存"]), 2),
            "chg_20d": round(float(last["总库存"]) - float(df.iloc[0]["总库存"]), 2),
            "value_usd_bn": round(float(last["总价值"]) / 1e8, 1),
        }

    return _cached("etf", 3600, fetch)


def cb_gold_reserve() -> dict:
    """中国央行黄金储备（月度，万盎司）。"""

    def fetch():
        import akshare as ak

        df = ak.macro_china_foreign_exchange_gold().tail(3)
        last, prev = df.iloc[-1], df.iloc[-2]
        return {
            "month": str(last["统计时间"]),
            "value": float(last["黄金储备"]),
            "chg_mom": round(float(last["黄金储备"]) - float(prev["黄金储备"]), 2),
        }

    return _cached("cb_gold", 86400, fetch)


HIGH_KW = ["非农", "CPI", "PPI", "GDP", "利率决议", "FOMC", "鲍威尔", "零售", "PCE",
           "失业", "PMI", "ISM", "初请", "消费者信心", "耐用品", "贸易帐", "通胀", "加息", "降息"]


def events(days: int = 3) -> list[dict]:
    """未来财经事件（百度股市通日历，取美国/欧元区/中国/日本）。"""

    def fetch():
        h = {
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
        }
        s = requests.Session()
        s.headers.update(h)
        try:
            s.get("https://gushitong.baidu.com/calendar", timeout=15)
        except Exception:
            return []
        hh = {**h, "accept": "application/vnd.finance-web.v1+json",
              "origin": "https://gushitong.baidu.com", "referer": "https://gushitong.baidu.com/"}
        out = []
        for d in range(days + 1):
            day = dt.date.today() + dt.timedelta(days=d)
            p = {"start_date": day.isoformat(), "end_date": day.isoformat(), "pn": "0",
                 "rn": "100", "cate": "economic_data", "finClientType": "pc"}
            try:
                j = s.get("https://finance.pae.baidu.com/sapi/v1/financecalendar",
                          params=p, headers=hh, timeout=15).json()
                info = (j.get("Result") or {}).get("calendarInfo") or []
                for item in (info[0].get("list") or []) if info else []:
                    if item.get("region") not in ("美国", "欧元区", "中国", "日本"):
                        continue
                    out.append({
                        "date": item.get("date", ""),
                        "time": item.get("time", ""),
                        "region": item.get("region", ""),
                        "title": item.get("title", ""),
                        "star": item.get("star", ""),
                        "forecast": item.get("indicateVal", ""),
                        "former": item.get("formerVal", ""),
                    })
            except Exception:
                continue
        for it in out:
            it["important"] = any(k in it["title"] for k in HIGH_KW)
        out.sort(key=lambda x: (not x["important"], x["date"], x["time"]))
        important = [x for x in out if x["important"]]
        return (important + [x for x in out if not x["important"]])[:30]

    return _cached("events", 1800, fetch)


def hours_until(date_s: str, time_s: str) -> float | None:
    try:
        target = dt.datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M")
        return round((target - dt.datetime.now()).total_seconds() / 3600, 1)
    except Exception:
        return None