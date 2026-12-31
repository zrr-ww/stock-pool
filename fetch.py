# -*- coding: utf-8 -*-
"""
fetch.py —— 两池选股 · 同花顺 Financial-API 数据抓取层（只抓、不算）

用法：
    python fetch.py

凭据：
    环境变量 HITHINK_FINANCE_API_KEY
    或本机 ~/.config/hithink-finance/credentials.env 中的同名配置

产物：raw.json
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW_PATH = ROOT / "raw.json"
CACHE_PATH = ROOT / "fundamentals_cache.json"
API_BASE = "https://fuyao.aicubes.cn"
CST = timezone(timedelta(hours=8))
MIN_INTERVAL = 0.12          # 约 8 QPS，留出余量，低于个人账户 10 QPS 上限


def load_api_key():
    key = (os.environ.get("HITHINK_FINANCE_API_KEY") or "").strip()
    if key:
        return key
    cred = Path.home() / ".config" / "hithink-finance" / "credentials.env"
    if cred.exists():
        for line in cred.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].strip()
            if line.startswith("HITHINK_FINANCE_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(
        "缺少 HITHINK_FINANCE_API_KEY。请在 GitHub Actions Secret 或本机 "
        "~/.config/hithink-finance/credentials.env 中配置。"
    )


KEY = load_api_key()
_last_request = 0.0


def load_cache():
    if not CACHE_PATH.exists():
        return {}
    try:
        d = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


CACHE = load_cache()


def cache_get(key, ttl_days):
    entry = CACHE.get(key)
    if not isinstance(entry, dict):
        return None
    try:
        d = date.fromisoformat(entry.get("date") or "")
    except Exception:
        return None
    if (date.today() - d).days > ttl_days:
        return None
    return entry.get("data")


def cache_put(key, data):
    CACHE[key] = {"date": date.today().isoformat(), "data": data}


def save_cache():
    CACHE_PATH.write_text(json.dumps(CACHE, ensure_ascii=False, separators=(",", ":")),
                          encoding="utf-8")


def _throttle():
    global _last_request
    wait = MIN_INTERVAL - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()


def api_get(path, params=None):
    """调用同花顺 Financial-API；成功返回 data，失败抛出异常。"""
    params = params or {}
    qs = urllib.parse.urlencode(params)
    url = API_BASE + path + (("?" + qs) if qs else "")
    last_err = None
    for attempt in range(4):
        _throttle()
        req = urllib.request.Request(
            url,
            headers={
                "X-api-key": KEY,
                "User-Agent": "stock-pool/2.0",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as r:
                body = json.loads(r.read().decode("utf-8"))
            code = body.get("code")
            if code == 0:
                return body.get("data") or {}
            msg = str(body.get("message") or "")
            if code == 4001:
                if "daily_limited" in msg:
                    raise RuntimeError("同花顺 API 每日额度已用完，请明天再试")
                time.sleep(1.2)
                last_err = RuntimeError("同花顺 API 限流：" + msg)
                continue
            if code in (5002, 5003) and attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                last_err = RuntimeError("同花顺 API 上游异常：" + msg)
                continue
            raise RuntimeError("同花顺 API %s 返回 code=%s：%s" % (path, code, msg))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            if e.code == 429:
                if "daily_limited" in detail:
                    raise RuntimeError("同花顺 API 每日额度已用完，请明天再试")
                time.sleep(1.2)
                last_err = RuntimeError("同花顺 API HTTP 429 限流")
                continue
            if e.code >= 500 and attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                last_err = RuntimeError("同花顺 API HTTP %s" % e.code)
                continue
            raise RuntimeError("同花顺 API HTTP %s：%s" % (e.code, detail))
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise last_err or RuntimeError("同花顺 API 请求失败")


def num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return float(x)
    s = str(x).replace("%", "").replace(",", "").strip()
    if s in ("", "nan", "None", "--", "-", "NaT"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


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


def exchange_of(code):
    if code[0] in "569":
        return "SH"
    if code[0] in "48" or code.startswith("92"):
        return "BJ"
    return "SZ"


def thscode(code):
    return code + "." + exchange_of(code)


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def ts_to_date(ms):
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=CST).date().isoformat()


def ms_now():
    return int(datetime.now(tz=CST).timestamp() * 1000)


def date_start_ms(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=CST).timestamp() * 1000)


# ---------- 1. 股票快照 + 估值 ----------
def get_stock_snapshots(codes):
    if not codes:
        return {}
    ths = [thscode(c) for c in codes]
    snap = api_get("/api/a-share/prices/snapshot", {"thscodes": ",".join(ths)})
    val = api_get("/api/a-share/valuations/snapshot", {"thscodes": ",".join(ths)})

    out = {}
    for item in snap.get("item") or []:
        code = str(item.get("ticker") or "")
        out[code] = {
            "code": code,
            "price": num(item.get("last_price")),
            "pct": num(item.get("price_change_ratio_pct")),
            "amount": num(item.get("turnover")),
            "volume": num(item.get("volume")),
            "high_today": num(item.get("high_price")),
            "low_today": num(item.get("low_price")),
            "prev_close": num(item.get("prev_price")),
        }
    for item in val.get("item") or []:
        code = str(item.get("ticker") or "")
        row = out.setdefault(code, {"code": code})
        row.update({
            "name": item.get("name"),
            "pe": num(item.get("pe_ttm")),
            "pe_mrq": num(item.get("pe_mrq")),
            "pb": num(item.get("pb_mrq")),
            "ps": num(item.get("ps_ttm")),
            "pcf": num(item.get("pcf_ttm")),
        })
    return out


# ---------- 2. 250 交易日区间 ----------
def _range_from_bars(bars):
    bars = sorted([b for b in (bars or []) if b.get("close_price") is not None],
                  key=lambda x: x.get("date_ms") or 0)
    bars = bars[-250:]
    if not bars:
        return {}
    lows = [num(b.get("low_price")) for b in bars if num(b.get("low_price")) is not None]
    highs = [num(b.get("high_price")) for b in bars if num(b.get("high_price")) is not None]
    closes = [num(b.get("close_price")) for b in bars if num(b.get("close_price")) is not None]
    if not lows or not highs or not closes:
        return {}
    low, high, close = min(lows), max(highs), closes[-1]
    pos = (close - low) / (high - low) * 100 if high > low else None
    return {
        "low": round(low, 3),
        "high": round(high, 3),
        "close": round(close, 3),
        "position": round(pos, 1) if pos is not None else None,
        "bars": len(bars),
        "last_bar": ts_to_date(bars[-1].get("date_ms")),
    }


def get_stock_histories(codes, days=450):
    if not codes:
        return {}
    start = date_start_ms(date.today() - timedelta(days=days))
    end = ms_now()
    out = {}
    for group in chunks([thscode(c) for c in codes], 10):
        data = api_get(
            "/api/a-share/prices/historical-batch",
            {
                "thscodes": ",".join(group),
                "interval": "1d",
                "start": start,
                "end": end,
                "adjust": "forward",
            },
        )
        for g in data.get("item") or []:
            code = str(g.get("thscode") or "").split(".")[0]
            out[code] = _range_from_bars(g.get("item") or [])
    return out


# ---------- 3. 分红事件 ----------
def get_dividends(code):
    ck = "div_" + code
    cached = cache_get(ck, 1)
    if isinstance(cached, list):
        return cached
    data = api_get(
        "/api/a-share/corporate-actions/adjustment-factors",
        {"thscode": thscode(code)},
    )
    events = []
    for x in data.get("item") or []:
        dps = num(x.get("dividend_per_share"))
        ex = ts_to_date(x.get("ex_date_ms"))
        if dps is None or dps <= 0 or not ex:
            continue
        events.append({"ex": ex, "dps": round(dps, 4)})
    events.sort(key=lambda x: x["ex"])
    cache_put(ck, events)
    return events


EASTMONEY_DIV_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def get_dividend_fiscal_years(code):
    """每次分红所属财年（报告期年份）。

    同花顺复权因子接口只有除权日和每股分红，没有报告期；这里用东方财富分红送配
    数据按除权日匹配 REPORT_DATE 年份，供 calc.py 按财年口径比较。失败返回空字典，
    由 calc.py 按除权日所在月份兜底。
    """
    ck = "divfy_" + code
    cached = cache_get(ck, 7)
    if isinstance(cached, dict):
        return cached
    params = {
        "reportName": "RPT_SHAREBONUS_DET",
        "columns": "SECURITY_CODE,REPORT_DATE,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,ASSIGN_PROGRESS",
        "pageNumber": 1,
        "pageSize": 100,
        "sortColumns": "REPORT_DATE,EX_DIVIDEND_DATE",
        "sortTypes": "-1,-1",
        "filter": '(SECURITY_CODE="%s")' % code,
    }
    out = {}
    try:
        url = EASTMONEY_DIV_URL + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "stock-pool/2.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=25) as r:
            body = json.loads(r.read().decode("utf-8"))
        for row in ((body.get("result") or {}).get("data") or []):
            ex = str(row.get("EX_DIVIDEND_DATE") or "")[:10]
            rep = str(row.get("REPORT_DATE") or "")[:10]
            if len(ex) == 10 and len(rep) == 10:
                out[ex] = int(rep[:4])
        cache_put(ck, out)
    except Exception as e:
        print("      [warn] %s 分红报告期获取失败: %s" % (code, e))
    return out


# ---------- 4. 财务报表（批量） ----------
def get_statements(codes):
    if not codes:
        return {}, {}, {}
    cached = {}
    missing = []
    for c in codes:
        data = cache_get("stmt_" + c, 7)
        if isinstance(data, dict):
            cached[c] = data
        else:
            missing.append(c)
    out_inc, out_bs, out_cf = {}, {}, {}
    for c, data in cached.items():
        out_inc[c] = data.get("income") or []
        out_bs[c] = data.get("balance") or []
        out_cf[c] = data.get("cash") or []
    if not missing:
        return out_inc, out_bs, out_cf
    tmp_inc, tmp_bs, tmp_cf = {}, {}, {}
    for group in chunks([thscode(c) for c in missing], 10):
        base = {"thscodes": ",".join(group), "period": "annual", "limit": 4}
        for path, store in (
            ("/api/a-share/financials/income-statements-batch", tmp_inc),
            ("/api/a-share/financials/balance-sheets-batch", tmp_bs),
            ("/api/a-share/financials/cash-flow-statements-batch", tmp_cf),
        ):
            data = api_get(path, base)
            for g in data.get("item") or []:
                code = str(g.get("thscode") or "").split(".")[0]
                store[code] = sorted(
                    g.get("item") or [],
                    key=lambda x: x.get("fiscal_year") or 0,
                    reverse=True,
                )
    for c in missing:
        inc, bs, cf = tmp_inc.get(c, []), tmp_bs.get(c, []), tmp_cf.get(c, [])
        out_inc[c], out_bs[c], out_cf[c] = inc, bs, cf
        cache_put("stmt_" + c, {"income": inc, "balance": bs, "cash": cf})
    return out_inc, out_bs, out_cf


# ---------- 5. 财务指标（ROE 等，按年） ----------
def get_indicators(code, years=3):
    ck = "ind_" + code
    cached = cache_get(ck, 20)
    if isinstance(cached, dict):
        return cached
    by_year = {}
    y = date.today().year - 1
    for i in range(years + 1):
        year = y - i
        try:
            data = api_get(
                "/api/a-share/financials/indicators",
                {"thscode": thscode(code), "report": "%d-4" % year},
            )
        except Exception:
            continue
        flat = {}
        for ab in data.get("abilities") or []:
            for ind in ab.get("indicators") or []:
                flat[ind.get("index_id")] = num(ind.get("value"))
        flat["_year"] = year
        by_year[year] = flat
        if len([x for x in by_year.values() if x.get("index_weighted_avg_roe") is not None]) >= years:
            break
    roe_vals = []
    for year in sorted(by_year, reverse=True):
        v = by_year[year].get("index_weighted_avg_roe")
        if v is not None:
            roe_vals.append(round(v, 2))
        if len(roe_vals) >= years:
            break
    latest_year = max([yy for yy, x in by_year.items()
                       if x.get("assets_debt_ratio") is not None or x.get("index_weighted_avg_roe") is not None],
                      default=None)
    latest = by_year.get(latest_year, {}) if latest_year else {}
    out = {
        "roe3": round(sum(roe_vals) / len(roe_vals), 2) if roe_vals else None,
        "roe_list": roe_vals,
        "gross_margin": latest.get("sale_gross_margin"),
        "net_margin": latest.get("sale_net_interest_ratio"),
        "debt_ratio": latest.get("assets_debt_ratio"),
    }
    cache_put(ck, out)
    return out


# ---------- 6. ETF 数据 ----------
def get_etf_data(codes):
    if not codes:
        return {}
    ths = [thscode(c) for c in codes]
    snap = api_get("/api/fund/market/snapshot", {"thscode": ",".join(ths)})
    out = {}
    for item in snap.get("item") or []:
        code = str(item.get("ticker") or "")
        out[code] = {
            "code": code,
            "price": num(item.get("last_price")),
            "pct": num(item.get("price_change_ratio_pct")),
            "amount": num(item.get("turnover")),
            "turnover": num(item.get("turnover_ratio_pct")),
            "prev_close": num(item.get("prev_price")),
        }

    # 历史日线（批量，最多 5 年）
    start = date_start_ms(date.today() - timedelta(days=450))
    end = ms_now()
    for group in chunks(ths, 10):
        data = api_get(
            "/api/fund/market/historical-batch",
            {"thscodes": ",".join(group), "interval": "1d", "start": start, "end": end},
        )
        for g in data.get("item") or []:
            code = str(g.get("thscode") or "").split(".")[0]
            out.setdefault(code, {"code": code}).update(_range_from_bars(g.get("item") or []))

    for code in codes:
        row = out.setdefault(code, {"code": code})
        row.setdefault("errors", [])
        # 盘前/集合竞价前快照可能没有 last_price（深市尤其明显）：用最后一根日K收盘价兜底
        if row.get("price") is None and row.get("close") is not None:
            row["price"] = row["close"]
            row["price_fallback"] = "last_close"
        # 基金资料
        try:
            prof = cache_get("fund_profile_" + code, 20)
            if not isinstance(prof, dict):
                prof = api_get("/api/fund/profile/detail", {"thscode": thscode(code)})
                items = prof.get("item") or []
                p = items[0] if items else {}
                prof = {
                    "name": p.get("fund_name"),
                    "fund_scale": num(p.get("fund_scale")),
                    "index_code": p.get("main_index_thscode"),
                    "index_name": p.get("main_index_name"),
                    "unit_nav": num(p.get("unit_nav")),
                }
                cache_put("fund_profile_" + code, prof)
            row.update(prof)
        except Exception as e:
            row["errors"].append("profile:%s" % e)
        # 基金分红（只记账 + 缺指数股息率时兜底展示）
        try:
            events = cache_get("fund_div_" + code, 1)
            if not isinstance(events, list):
                div = api_get("/api/fund/corporate-actions/dividends", {"thscode": thscode(code)})
                events = []
                for x in div.get("item") or []:
                    dps = num(x.get("per_ten_cash_before_tax"))
                    ex = ts_to_date(x.get("ex_dividend_date_ms"))
                    if dps is None or dps <= 0 or not ex:
                        continue
                    events.append({"ex": ex, "dps": round(dps / 10.0, 4)})
                events.sort(key=lambda x: x["ex"])
                cache_put("fund_div_" + code, events)
            row["fund_dividends"] = events
            row["div_by_year"] = _by_year(events)
        except Exception as e:
            row["errors"].append("fund_div:%s" % e)
    return out


def _by_year(events, keep_years=4):
    y = date.today().year
    out = {}
    for e in events:
        yy = int(e["ex"][:4])
        if yy < y - keep_years:
            continue
        out.setdefault(str(yy), []).append(e)
    return out


# ---------- 汇总 ----------
def _growth(rows, field):
    """rows 按 fiscal_year 降序。返回最新一期和上一期的同比（%）。"""
    vals = []
    for x in rows:
        v = num(x.get(field))
        if v is not None:
            vals.append((x.get("fiscal_year"), v))
    vals.sort(key=lambda t: t[0] or 0, reverse=True)
    hist = []
    for i in range(len(vals) - 1):
        fy, cur = vals[i]
        prev_fy, prev = vals[i + 1]
        if prev_fy is None or fy is None or prev_fy != fy - 1:
            continue
        if prev == 0:
            continue
        hist.append({"fy": fy, "yoy": round((cur - prev) / abs(prev) * 100, 2)})
    return hist


def main():
    stocks = read_list("pool.txt")
    etfs = read_list("etf.txt")
    errors = []

    print("[1/5] 拉取股票快照与估值…")
    snapshot = get_stock_snapshots(stocks)
    print("      %d 只" % len(snapshot))

    print("[2/5] 拉取 250 日行情…")
    histories = get_stock_histories(stocks)
    print("      %d 只" % len(histories))

    print("[3/5] 拉取财务报表与分红…")
    incomes, balances, cashflows = get_statements(stocks)
    indicators = {}
    for i, code in enumerate(stocks, 1):
        try:
            indicators[code] = get_indicators(code)
        except Exception as e:
            indicators[code] = {}
            errors.append("%s indicators:%s" % (code, e))
        print("      %2d/%d %s" % (i, len(stocks), code))

    print("[4/5] 拉取 ETF 数据…")
    etf_data = get_etf_data(etfs)
    print("      %d 只" % len(etf_data))

    out = {
        "source": "同花顺金融数据 API（fuyao.aicubes.cn）",
        "fetched_at": datetime.now(tz=CST).strftime("%Y-%m-%d %H:%M:%S"),
        "stocks": {},
        "etfs": {},
        "errors": errors,
    }

    for code in stocks:
        s = {"code": code, "errors": []}
        s.update(snapshot.get(code, {}))
        s.update(histories.get(code, {}))
        s.update(indicators.get(code, {}))
        # 盘前抓取时部分市场快照 last_price 为空：用最后一根日K收盘价兜底，避免现价/股息率/市值全空
        if s.get("price") is None and s.get("close") is not None:
            s["price"] = s["close"]
            s["price_fallback"] = "last_close"
        try:
            events = get_dividends(code)
            fy_map = get_dividend_fiscal_years(code)
            for e in events:
                fy = fy_map.get(e.get("ex"))
                if fy is None:
                    exd = date.fromisoformat(e["ex"])
                    fy = exd.year if exd.month >= 8 else exd.year - 1
                e["fy"] = fy
            s["div_events"] = events
            s["div_by_year"] = _by_year(events)
        except Exception as e:
            s["errors"].append("dividends:%s" % e)
            s["div_events"] = []

        inc = incomes.get(code, [])
        bs = balances.get(code, [])
        cf = cashflows.get(code, [])
        s["np_growth_hist"] = _growth(inc, "parent_holder_net_profit")
        s["rev_growth_hist"] = _growth(inc, "operating_income")
        if inc:
            latest = inc[0]
            prev = inc[1] if len(inc) > 1 else None
            s["fy"] = latest.get("fiscal_year")
            s["eps"] = num(latest.get("basic_eps"))
            s["parent_np"] = num(latest.get("parent_holder_net_profit"))
            s["revenue"] = num(latest.get("operating_income"))
            s["parent_np_prev"] = num(prev.get("parent_holder_net_profit")) if prev else None
            s["revenue_prev"] = num(prev.get("operating_income")) if prev else None
        if bs:
            latest = bs[0]
            s["assets_total"] = num(latest.get("assets_total"))
            s["total_debt"] = num(latest.get("total_debt"))
            if s["assets_total"] and s["total_debt"] is not None:
                s["debt_ratio_calc"] = round(s["total_debt"] / s["assets_total"] * 100, 2)
        if cf:
            s["act_cash_flow_net"] = num(cf[0].get("act_cash_flow_net"))
        out["stocks"][code] = s

    out["etfs"] = etf_data
    # 实际行情交易日：取所有标的最新一根日K的日期。
    # 凌晨/盘前补抓时，数据仍是上一交易日收盘，不能用抓取当天日期冒充。
    bar_dates = [s.get("last_bar") for s in out["stocks"].values()]
    bar_dates += [e.get("last_bar") for e in etf_data.values()]
    bar_dates = [b for b in bar_dates if b]
    out["trade_date"] = max(bar_dates) if bar_dates else out["fetched_at"][:10]
    save_cache()
    RAW_PATH.write_text(
        json.dumps(out, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)),
        encoding="utf-8",
    )
    print("[5/5] 已写 %s（%.0f KB）" % (RAW_PATH.name, RAW_PATH.stat().st_size / 1024))
    print("      行情交易日 %s（抓取时间 %s）" % (out["trade_date"], out["fetched_at"]))

    print("\n=== 股票 ===")
    for code, s in out["stocks"].items():
        print("  %s %-8s 价=%s 位置=%s 股息事件=%d ROE3=%s 错误=%s" % (
            code, s.get("name") or "", s.get("price"), s.get("position"),
            len(s.get("div_events") or []), s.get("roe3"),
            "; ".join(s.get("errors") or []) or "无"))

    print("\n=== ETF ===")
    for code, e in out["etfs"].items():
        print("  %s %-16s 价=%s 位置=%s 规模=%s 指数=%s 错误=%s" % (
            code, e.get("name") or "", e.get("price"), e.get("position"),
            e.get("fund_scale"), e.get("index_name"),
            "; ".join(e.get("errors") or []) or "无"))


if __name__ == "__main__":
    main()
