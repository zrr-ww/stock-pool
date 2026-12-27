# -*- coding: utf-8 -*-
"""
fetch.py —— 两池选股 · 数据抓取层（只抓、不算）
用法：
    python fetch.py            抓 pool.txt + etf.txt 全部
    python fetch.py --sample   只抓前 3 只
    python fetch.py --hist     强制重抓一年日线
产物：raw.json
"""
import argparse
import json
import time
import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import akshare as ak

ROOT = Path(__file__).resolve().parent
RAW_PATH = ROOT / "raw.json"
CACHE_DIR = ROOT / "cache"
CACHE_DIR.mkdir(exist_ok=True)
SLEEP = 1.0

_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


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
        m = re.search(r"(\d{6})", line)
        if not m:
            continue
        code = m.group(1)
        if code not in seen:
            seen.add(code)
            out.append(code)
    return out


# ---------- 1. 快照（腾讯，1 个请求） ----------
def get_spot(codes):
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


# ---------- 2. 一年区间 → 位置%（腾讯） ----------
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


# ---------- 3. 分红（自然年） ----------
def div_info(code, price):
    """本自然年已实施分红 → 当年股息率 + 历年分红明细"""
    df = ak.stock_fhps_detail_em(symbol=code)
    if df is None or df.empty or "现金分红-现金分红比例" not in df.columns:
        return {}
    df = df.copy()
    df["dps"] = pd.to_numeric(df["现金分红-现金分红比例"], errors="coerce") / 10.0
    df["ex"] = pd.to_datetime(col(df, "除权除息日"), errors="coerce")
    df["rpt"] = pd.to_datetime(col(df, "报告期"), errors="coerce")
    today = pd.Timestamp(date.today())
    paid = df[(df["dps"].notna()) & (df["dps"] > 0) & (df["ex"].notna()) & (df["ex"] <= today)].copy()
    paid = paid.sort_values("ex")
    y0 = pd.Timestamp(date.today().year, 1, 1)
    year_sum = float(paid.loc[paid["ex"] >= y0, "dps"].sum())
    by_year = {}
    for _, r in paid.iterrows():
        y = int(r["ex"].year)
        if y < date.today().year - 3:
            continue
        by_year.setdefault(str(y), []).append(
            {"ex": r["ex"].strftime("%Y-%m-%d"), "dps": round(float(r["dps"]), 4)})
    cur = by_year.get(str(date.today().year), [])
    years = sorted(paid["rpt"].dt.year.dropna().astype(int).unique(), reverse=True)
    n = 0
    if len(years):
        n = 1
        for a, b in zip(years, years[1:]):
            if a - b == 1:
                n += 1
            else:
                break
    return {"dps_year": round(year_sum, 4),
            "div_year": date.today().year,
            "div_yield": round(year_sum / price * 100, 2) if price else None,
            "div_count_year": len(cur),
            "div_seq": len(cur),
            "div_by_year": by_year,
            "div_years": n,
            "last_div_year": int(years[0]) if years else None}


# ---------- 4. ROE（新浪，近 3 年年报平均） ----------
def roe_info(code):
    df = None
    for k in range(3):
        try:
            df = ak.stock_financial_analysis_indicator(symbol=code,
                                                      start_year=str(date.today().year - 4))
            break
        except Exception:
            if k == 2:
                raise
            time.sleep(5)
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
    out = {"roe3": round(float(s.mean()), 2),
           "roe_list": [round(float(x), 2) for x in s]}
    try:
        if len(ann):
            last = ann.iloc[-1]

            def _g(name):
                try:
                    return num(last[name])
                except Exception:
                    return None

            out["gross_margin"] = _g("销售毛利率(%)") or _g("主营业务利润率(%)")
            out["net_margin"] = _g("销售净利率(%)")
            out["debt_ratio"] = _g("资产负债率(%)")
            out["ocf_ps"] = _g("每股经营性现金流(元)")
            out["eps"] = _g("摊薄每股收益(元)")
            out["np_growth"] = _g("净利润增长率(%)")
            out["rev_growth"] = _g("主营业务收入增长率(%)")
    except Exception:
        pass
    return out

# ---------- 5. 基金分红（ETF） ----------
def etf_div_map():
    """近两年基金分红：{代码: {年: [{"ex","dps"}]}}"""
    out = {}
    for yr in (date.today().year, date.today().year - 1):
        try:
            df = ak.fund_fh_em(year=str(yr))
        except Exception as e:
            print("  [warn] fund_fh_em", yr, "失败：", e)
            continue
        if df is None or df.empty:
            continue
        cc = "基金代码" if "基金代码" in df.columns else "BZDM"
        ac = "分红" if "分红" in df.columns else "FHFCZ"
        dc = ("除息日期" if "除息日期" in df.columns
              else ("除息日" if "除息日" in df.columns else "FSRQ"))
        amt = pd.to_numeric(df[ac], errors="coerce")
        dt_ = pd.to_datetime(df[dc], errors="coerce")
        for code, a, d in zip(df[cc].astype(str).str.zfill(6), amt, dt_):
            if pd.isna(a) or pd.isna(d):
                continue
            out.setdefault(code, {}).setdefault(str(int(d.year)), []).append(
                {"ex": d.strftime("%Y-%m-%d"), "dps": round(float(a), 4)})
    for c in out:
        for y in out[c]:
            out[c][y].sort(key=lambda x: x["ex"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--hist", action="store_true")
    args = ap.parse_args()

    stocks = read_list("pool.txt")
    etfs = read_list("etf.txt")
    if args.sample:
        stocks, etfs = stocks[:3], etfs[:2]

    print("[1/4] 拉快照（腾讯）…")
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
    etf_div_all = etf_div_map()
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
        try:
            item.update(year_range(code, etf=True, force=args.hist))
        except Exception as e:
            item["errors"].append(f"hist:{e}")
        dd = etf_div_all.get(code, {})
        cur = dd.get(str(date.today().year), [])
        tot = sum(x["dps"] for x in cur)
        if item.get("price"):
            item["dps_year"] = round(tot, 4)
            item["div_year"] = date.today().year
            item["div_yield"] = round(tot / item["price"] * 100, 2)
            item["div_count_year"] = len(cur)
            item["div_seq"] = len(cur)
            item["div_by_year"] = dd
        out["etfs"][code] = item
        time.sleep(SLEEP)
        print(f"      {i:>2}/{len(etfs)} {code} {item.get('name', '')}")

    RAW_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1,
                                   default=lambda o: o.item() if hasattr(o, "item") else str(o)),
                        encoding="utf-8")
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
    print("代码   名称        现价     股息%  位置%  规模(亿)")
    for c, d in out["etfs"].items():
        cap = d.get("mktcap")
        print(f"{c} {str(d.get('name', '')):<8} {d.get('price') or '—':>7} "
              f"{d.get('div_yield') or '—':>6} {d.get('position') or '—':>6} "
              f"{(cap / 1e8) if cap else '—':>8}")
        if d["errors"]:
            print("        ⚠ " + "; ".join(d["errors"]))


if __name__ == "__main__":
    main()	