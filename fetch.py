	# -*- coding: utf-8 -*-
"""
fetch.py —— 两池选股 · 数据抓取层（只抓、不算）

用法：
    python fetch.py            抓 pool.txt + etf.txt 全部
    python fetch.py --sample   只抓前 3 只，30 秒内验证接口通不通
    python fetch.py --hist     强制重抓一年日线（默认当天缓存复用）

产物：raw.json  —— 只放"原始事实"，不含任何判断
"""
import argparse
import json
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import akshare as ak

ROOT = Path(__file__).resolve().parent
RAW_PATH = ROOT / "raw.json"
CACHE_DIR = ROOT / "cache"
CACHE_DIR.mkdir(exist_ok=True)
SLEEP = 1.0

# ---------- 小工具 ----------
def num(x):
    if x is None:
        return None
    s = str(x).replace("%", "").replace(",", "").strip()
    if s in ("", "nan", "None", "--", "-", "NaT"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def col(df, name):
    return df[name] if name in df.columns else pd.Series([None] * len(df), index=df.index)


def read_list(fname):
    p = ROOT / fname
    if not p.exists():
        return []
    seen, out = set(), []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        code = line.split()[0].zfill(6)
        if code.isdigit() and code not in seen:
            seen.add(code)
            out.append(code)
    return out


# ---------- 1. 快照（只抓自己的这几十只，1 个请求） ----------
import requests

_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


def _secid(code):
    return ("1." if code[0] in "569" else "0.") + code


def get_spot(codes):
    """腾讯行情：1 个请求拿 现价/换手/PE/PB/市值（绕开东财限流）"""
    syms = ",".join(("sh" if c[0] in "569" else "sz") + c for c in codes)
    url = "https://qt.gtimg.cn/q=" + syms
    h = {"User-Agent": _UA["User-Agent"], "Referer": "https://gu.qq.com/"}
    r = requests.get(url, headers=h, timeout=15)
    r.encoding = "gbk"
    rows = []
    for line in r.text.split(";"):
        if "=" not in line:
            continue
        f = line.split("=", 1)[1].strip().strip('"').split("~")
        if len(f) < 50:
            continue
        cap = num(f[45])
        fcap = num(f[44])
        rows.append({
            "代码": f[2].zfill(6),
            "名称": f[1],
            "最新价": num(f[3]),
            "涨跌幅": num(f[32]),
            "成交额": num(f[37]),
            "换手率": num(f[38]),
            "市盈率-动态": num(f[39]),
            "市净率": num(f[46]),
            "总市值": cap * 1e8 if cap else None,
            "流通市值": fcap * 1e8 if fcap else None,
        })
    if not rows:
        return pd.DataFrame(columns=["名称", "最新价", "涨跌幅", "成交额", "换手率",
                                     "市盈率-动态", "市净率", "总市值", "流通市值"])
    return pd.DataFrame(rows).set_index("代码")
# ---------- 2. 一年区间 → 位置% ----------
def year_range(code, etf=False, force=False):
    tag = "etf" if etf else "stk"
    cache = CACHE_DIR / f"{tag}_{code}.json"
    if not force and cache.exists():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            if d.get("date") == str(date.today()):
                return d
        except Exception:
            pass
    sym = ("sh" if code[0] in "569" else "sz") + code
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    r = requests.get(url, params={"param": f"{sym},day,,,320,qfq"},
                     headers=_UA, timeout=15)
    r.raise_for_status()
    data = (r.json().get("data") or {}).get(sym) or {}
    rows = data.get("qfqday") or data.get("day") or []
    rows = rows[-250:]
    if not rows:
        return {}
    low = min(float(x[4]) for x in rows)
    high = max(float(x[3]) for x in rows)
    close = float(rows[-1][2])
    pos = (close - low) / (high - low) * 100 if high > low else None
    out = {"date": str(date.today()), "low": round(low, 3), "high": round(high, 3),
           "close": round(close, 3),
           "position": round(pos, 1) if pos is not None else None}
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out

# ---------- 3. 分红 → 股息率TTM + 连续分红年数 ----------
def div_info(code, price):
    df = ak.stock_fhps_detail_em(symbol=code)
    if df is None or df.empty or "现金分红-现金分红比例" not in df.columns:
        return {}
    df = df.copy()
    df["dps"] = pd.to_numeric(df["现金分红-现金分红比例"], errors="coerce") / 10.0
    df["ex"] = pd.to_datetime(col(df, "除权除息日"), errors="coerce")
    df["rpt"] = pd.to_datetime(col(df, "报告期"), errors="coerce")
    paid = df[(df["dps"].notna()) & (df["dps"] > 0) & (df["ex"].notna())].copy()
    cut = pd.Timestamp(date.today() - timedelta(days=365))
    ttm = float(paid.loc[paid["ex"] >= cut, "dps"].sum())
    years = sorted(paid["rpt"].dt.year.dropna().astype(int).unique(), reverse=True)
    n = 0
    if len(years):
        n = 1
        for a, b in zip(years, years[1:]):
            if a - b == 1:
                n += 1
            else:
                break
    return {"dps_ttm": round(ttm, 4),
            "div_yield": round(ttm / price * 100, 2) if price else None,
            "div_years": n,
            "last_div_year": int(years[0]) if years else None}


# ---------- 4. ROE（近 3 年年报平均） ----------
def roe_info(code):
    """ROE：新浪财务指标（年报），取近 3 年平均"""
    df = ak.stock_financial_analysis_indicator(symbol=code,
                                              start_year=str(date.today().year - 4))
    if df is None or df.empty or "净资产收益率(%)" not in df.columns:
        return {}
    df = df.copy()
    if "日期" in df.columns:
        df["rpt"] = pd.to_datetime(df["日期"], errors="coerce")
    else:
        df["rpt"] = pd.to_datetime(df.index, errors="coerce")
    df["roe"] = pd.to_numeric(df["净资产收益率(%)"], errors="coerce")
    ann = df[df["rpt"].dt.month == 12].sort_values("rpt")
    s = ann["roe"].dropna().tail(3)
    if s.empty:
        s = df.sort_values("rpt")["roe"].dropna().tail(3)
    if s.empty:
        return {}
    return {"roe3": round(float(s.mean()), 2),
            "roe_list": [round(float(x), 2) for x in s]}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--hist", action="store_true")
    args = ap.parse_args()

    stocks = read_list("pool.txt")
    etfs = read_list("etf.txt")
    if args.sample:
        stocks, etfs = stocks[:3], etfs[:2]

    print("[1/4] 拉全市场快照 …")
    spot = get_spot(stocks + etfs)
    print(f"      OK，{len(spot)} 只")

    out = {"fetched_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
           "stocks": {}, "etfs": {}}

    print(f"[2/4] 股票 {len(stocks)} 只（快照 / 日线 / 分红 / ROE）…")
    for i, code in enumerate(stocks, 1):
        item = {"code": code, "errors": []}
        sub = spot[spot.index == code]
        if len(sub):
            r = sub.iloc[0]
            item.update(name=str(r.get("名称", "")),
                        price=num(r.get("最新价")), pct=num(r.get("涨跌幅")),
                        turnover=num(r.get("换手率")), pe=num(r.get("市盈率-动态")),
                        pb=num(r.get("市净率")), mktcap=num(r.get("总市值")),
                        float_cap=num(r.get("流通市值")))
        else:
            item["errors"].append("快照无此代码")
        try:
            item.update(year_range(code, etf=False, force=args.hist))
        except Exception as e:
            item["errors"].append(f"hist:{e}")
        try:
            item.update(div_info(code, item.get("price") or 0))
        except Exception as e:
            item["errors"].append(f"div:{e}")
        try:
            item.update(roe_info(code))
        except Exception as e:
            item["errors"].append(f"roe:{e}")
        out["stocks"][code] = item
        time.sleep(SLEEP)
        print(f"      {i:>2}/{len(stocks)} {code} {item.get('name', '')}")

    etf_spot = spot
    print(f"[3/4] ETF {len(etfs)} 只 …")
    for i, code in enumerate(etfs, 1):
        item = {"code": code, "errors": []}
        sub = etf_spot[etf_spot.index == code]
        if len(sub):
            r = sub.iloc[0]
            item.update(name=str(r.get("名称", "")),
                        price=num(r.get("最新价")), pct=num(r.get("涨跌幅")),
                        amount=num(r.get("成交额")), mktcap=num(r.get("总市值")),
                        float_cap=num(r.get("流通市值")))
            for k in ("IOPV实时估值", "基金折价率"):
                if k in r.index:
                    item["iopv" if k.startswith("IOPV") else "discount"] = num(r.get(k))
        try:
            item.update(year_range(code, etf=True, force=args.hist))
        except Exception as e:
            item["errors"].append(f"hist:{e}")
        out["etfs"][code] = item
        time.sleep(SLEEP)
        print(f"      {i:>2}/{len(etfs)} {code} {item.get('name', '')}")

    RAW_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    print(f"[4/4] 已写 {RAW_PATH.name}（{RAW_PATH.stat().st_size / 1024:.0f} KB）")

    print("\n=== 股票 ===")
    print("代码   名称        现价    PB    PE    换手%  股息%  ROE3   位置%  连分")
    for c, d in out["stocks"].items():
        print(f"{c} {str(d.get('name', '')):<8} "
              f"{d.get('price') or '—':>7} {d.get('pb') or '—':>6} {d.get('pe') or '—':>6} "
              f"{d.get('turnover') or '—':>5} {d.get('div_yield') or '—':>6} "
              f"{d.get('roe3') or '—':>6} {d.get('position') or '—':>6} {d.get('div_years') or 0:>4}")
        if d["errors"]:
            print("        ⚠ " + "; ".join(d["errors"]))

    print("\n=== ETF ===")
    print("代码   名称        现价     位置%  规模(亿)  折价率")
    for c, d in out["etfs"].items():
        cap = d.get("mktcap")
        print(f"{c} {str(d.get('name', '')):<8} {d.get('price') or '—':>7} "
              f"{d.get('position') or '—':>6} "
              f"{(cap / 1e8) if cap else '—':>8} {d.get('discount') or '—':>6}")
        if d["errors"]:
            print("        ⚠ " + "; ".join(d["errors"]))


if __name__ == "__main__":
    main()