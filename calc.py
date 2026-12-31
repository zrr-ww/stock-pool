# -*- coding: utf-8 -*-
"""calc.py —— 规则层 v5：raw.json + rules.json + holdings.txt → data.json / web/data.js"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = json.loads((ROOT / "raw.json").read_text(encoding="utf-8"))
RULES = json.loads((ROOT / "rules.json").read_text(encoding="utf-8"))
TAGS = json.loads((ROOT / "tags.json").read_text(encoding="utf-8")) if (ROOT / "tags.json").exists() else {}
SPECIAL = json.loads((ROOT / "special_div.json").read_text(encoding="utf-8")) if (ROOT / "special_div.json").exists() else {}


def clamp(x, a, b):
    return max(a, min(b, x))


def lin(v, lo, hi, full):
    if v is None:
        return None
    if lo == hi:
        return full
    return clamp((v - lo) / (hi - lo), 0, 1) * full


def is_cycle(tag):
    return any(str(t) == "cycle" for t in (tag or []))


def is_financial(tag):
    return any(str(t) in ("ind:银行", "ind:保险", "ind:证券") for t in (tag or []))


def _date(s):
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def _eligible_events(code, events):
    """特别分红：只有连续 3 个实施年度都发才计入，断一年剔除。"""
    special_dates = set(SPECIAL.get(code) or [])
    if not special_dates:
        return list(events), []
    special_years = {int(x[:4]) for x in special_dates if _date(x)}
    eligible_years = {
        y for y in special_years
        if all((y - i) in special_years for i in range(3))
    }
    kept, dropped = [], []
    for e in events:
        ex = e.get("ex")
        if ex in special_dates and int(ex[:4]) not in eligible_years:
            dropped.append(e)
        else:
            kept.append(e)
    return kept, dropped


def _fiscal_year(e):
    """分红所属财年（报告期年份）；缺失时按除权月份兜底。"""
    fy = e.get("fy")
    if fy is not None:
        try:
            return int(fy)
        except (TypeError, ValueError):
            pass
    ex = _date(e.get("ex"))
    if not ex:
        return None
    # 兜底：年报分红通常在次年 4–7 月除权，中期分红在当年 8 月以后。
    return ex.year if ex.month >= 8 else ex.year - 1


def _annual_totals(events):
    """按财年（分红所属报告期）汇总每股现金分红。"""
    out = {}
    for e in events:
        fy = _fiscal_year(e)
        if fy is None:
            continue
        out[fy] = out.get(fy, 0.0) + float(e.get("dps") or 0)
    return {y: round(v, 4) for y, v in out.items() if v > 0}


def _ttm_dps(events, today):
    start = today - timedelta(days=365)
    total = 0.0
    for e in events:
        ex = _date(e.get("ex"))
        if ex and start < ex <= today:
            total += float(e.get("dps") or 0)
    return round(total, 4)


def _prior_ttm_dps(events, today):
    end = today - timedelta(days=365)
    start = end - timedelta(days=365)
    total = 0.0
    for e in events:
        ex = _date(e.get("ex"))
        if ex and start < ex <= end:
            total += float(e.get("dps") or 0)
    return round(total, 4)


def _consecutive_years(annual):
    ys = sorted(annual)
    if not ys:
        return 0
    n, idx = 1, len(ys) - 1
    while idx > 0:
        if ys[idx] - ys[idx - 1] == 1:
            n += 1
            idx -= 1
        else:
            break
    return n


def _cycle_avg_dps(annual, today, cfg, first_year=None):
    max_years = int(cfg.get("max_years", 10))
    min_years = int(cfg.get("min_years", 5))
    if first_year is None:
        first_year = min(annual) if annual else today.year
    # 5–10 年窗口内，没有分红的年份也计入平均（按 0 计），避免只挑高分年份。
    start = max(today.year - (max_years - 1), int(first_year))
    years = list(range(start, today.year + 1))
    if len(years) < min_years:
        return None, len(years)
    vals = [annual.get(y, 0.0) for y in years]
    return round(sum(vals) / len(years), 4), len(years)


def gate_checks(s, tag, today):
    g = RULES["gate"]
    checks = [
        (s.get("div_yield") is not None and s["div_yield"] >= g["div_yield_min"],
         "股息率 %s%%（需 ≥ %s%%）" % (s.get("div_yield"), g["div_yield_min"])),
        (s.get("div_years") is not None and s["div_years"] >= g["div_years_min"],
         "连续分红 %s 年（需 ≥ %s 年）" % (s.get("div_years"), g["div_years_min"])),
        (s.get("roe3") is not None and s["roe3"] >= g["roe_min"],
         "ROE %s%%（需 ≥ %s%%）" % (s.get("roe3"), g["roe_min"])),
    ]
    if is_cycle(tag):
        need = int(RULES.get("cycle", {}).get("min_years", 5))
        n = s.get("avg_years")
        checks.append((s.get("dps_avg") is not None and n is not None and n >= need,
                       "周期股分红历史 %s 年（需 ≥ %s 年，不足不买）" % (n, need)))
    veto = [str(t).split(":", 1)[-1] for t in (tag or []) if str(t).startswith("veto")]
    return checks, veto


def score_of(s):
    parts = {
        "div_yield": lin(s.get("div_yield"), 3, 6, 16),
        "roe": lin(s.get("roe3"), 8, 18, 11),
        "pb": lin(s.get("pb"), 2.0, 0.5, 9),
        "pe": lin(s.get("pe"), 25, 5, 7),
        "turnover": lin(s.get("turnover"), 3.0, 0.5, 4),
    }
    pos = s.get("position")
    parts["watch_zone"] = None if pos is None else (5 if pos <= RULES.get("position", {}).get("low", 40) else 0)
    got = sum(v for v in parts.values() if v is not None)
    mx = sum(RULES.get("score", {}).get("weights", {}).get(k, 0) for k, v in parts.items() if v is not None)
    score = round(100 * got / mx, 1) if mx else 0
    return score


def _latest_growth(hist):
    hist = sorted([h for h in (hist or []) if h.get("fy") is not None], key=lambda x: x["fy"], reverse=True)
    return hist


def hard_checks(s, tag):
    hard_cfg = RULES.get("hard", {})
    hard = []
    np_lim = hard_cfg.get("np_growth_min", -10)
    rev_lim = hard_cfg.get("rev_growth_min", -10)
    np_hist = _latest_growth(s.get("np_growth_hist"))
    rev_hist = _latest_growth(s.get("rev_growth_hist"))
    if is_cycle(tag):
        def bad_years(hist, lim):
            return [h for h in hist[:2] if h.get("yoy") is not None and h["yoy"] <= lim]
        np_bad, rev_bad = bad_years(np_hist, np_lim), bad_years(rev_hist, rev_lim)
        # 连续两个年度都出现净利或营收同比 −10% 以上才否决
        if len(np_bad) >= 2 and len(rev_bad) >= 2:
            hard.append("周期股连续两年净利/营收下滑（%s%%/%s%%）" % (
                np_bad[0]["yoy"], rev_bad[0]["yoy"]))
        elif len(np_bad) >= 2:
            hard.append("周期股连续两年净利 ≤ %s%%（%s、%s）" % (np_lim, np_bad[0]["yoy"], np_bad[1]["yoy"]))
        elif len(rev_bad) >= 2:
            hard.append("周期股连续两年营收 ≤ %s%%（%s、%s）" % (rev_lim, rev_bad[0]["yoy"], rev_bad[1]["yoy"]))
    else:
        if np_hist and np_hist[0].get("yoy") is not None and np_hist[0]["yoy"] <= np_lim:
            hard.append("净利 %s%%（单年 −10%%+）" % np_hist[0]["yoy"])
        if rev_hist and rev_hist[0].get("yoy") is not None and rev_hist[0]["yoy"] <= rev_lim:
            hard.append("营收 %s%%（单年 −10%%+）" % rev_hist[0]["yoy"])

    debt = s.get("debt_ratio")
    if debt is None:
        debt = s.get("debt_ratio_calc")
    debt_max = hard_cfg.get("debt_max", 75)
    if debt is not None and (not is_financial(tag)) and debt > debt_max:
        hard.append("负债率 %s%% > %s%%" % (debt, debt_max))

    if s.get("div_cut"):
        hard.append("分红下降或停发（%s 财年 %s vs %s 财年 %s）" % (
            s.get("last_full_year"), s.get("dps_last_full"),
            s.get("prev_full_year"), s.get("dps_prev_full")))
    if s.get("dps_used") is not None and s["dps_used"] <= 0:
        hard.append("D = 0（停分/取消）")
    if s.get("dividend_data_missing"):
        hard.append("分红数据待核（接口未返回）")
    return hard


def soft_checks(s, tag):
    soft_cfg = RULES.get("soft", {})
    soft = []
    eps = s.get("eps")
    d = s.get("dps_used")
    if eps and eps > 0 and d:
        s["payout"] = round(d / eps * 100, 1)
        if s["payout"] > soft_cfg.get("payout_max", 70) or s["payout"] < soft_cfg.get("payout_min", 30):
            soft.append("分红率 %s%%" % s["payout"])
        pnp = s.get("parent_np")
        ocf = s.get("act_cash_flow_net")
        if pnp and ocf is not None:
            shares = pnp / eps
            if shares > 0:
                s["ocf_ps"] = round(ocf / shares, 4)
                s["ocf_cover"] = round(s["ocf_ps"] / d, 2)
                if (not is_financial(tag)) and s["ocf_cover"] < soft_cfg.get("ocf_cover_min", 1.0):
                    soft.append("经营现金流只够分红 %s 倍" % s["ocf_cover"])
    return soft


def ref_price_of(s, tag):
    cfg = RULES.get("ref_price", {})
    r_min = cfg.get("min_yield") or (RULES.get("gate", {}).get("div_yield_min", 4.5) / 100.0)
    d = s.get("dps_used")
    if not d or d <= 0:
        return None, None, r_min
    label = "平均D" if is_cycle(tag) else "TTM D"
    return round(d / r_min, 2), ("%s %s ÷ %.1f%%" % (label, d, r_min * 100)), r_min


def read_holdings():
    p = ROOT / "holdings.txt"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = line.replace(",", " ").replace("，", " ").split()
        if len(parts) < 2:
            continue
        code = parts[0].zfill(6)
        try:
            shares = float(parts[1])
            cost = float(parts[2]) if len(parts) > 2 else 0.0
        except ValueError:
            continue
        start = None
        if len(parts) > 3:
            try:
                start = datetime.strptime(parts[3], "%Y-%m-%d").date()
            except ValueError:
                start = None
        out.append({"code": code, "shares": shares, "cost": cost, "start": start})
    return out


def next_div_date(cur):
    if not cur:
        return None
    t = date.today()
    cand = []
    for x in cur:
        try:
            mm, dd = int(x["ex"][5:7]), int(x["ex"][8:10])
            d0 = date(t.year, mm, dd)
            if d0 <= t:
                d0 = date(t.year + 1, mm, dd)
            cand.append(d0)
        except ValueError:
            continue
    return min(cand) if cand else None


def _project_calendar(b, shares, today, horizon=365):
    """按历史分红节奏估算未来 horizon 天内的除息到账（估算，非公告）。
    个股用最近完整财年的分红节奏（中期+末期）；ETF 用近 12 个月实际分红节奏。"""
    if b.get("fund_dividends") is not None:
        evs = [e for e in (b.get("fund_dividends") or [])
               if _date(e.get("ex")) and today - timedelta(days=365) < _date(e["ex"]) <= today]
    else:
        fy = b.get("last_full_year")
        evs = (b.get("div_by_fy") or {}).get(str(fy)) or []
        if not evs:
            evs = (b.get("div_by_year") or {}).get(str(today.year)) or []
    end = today + timedelta(days=horizon)
    seen_month = {}
    for e in evs:
        ex = _date(e.get("ex"))
        if not ex:
            continue
        m = ex.month
        if m not in seen_month or ex > seen_month[m][0]:
            seen_month[m] = (ex, float(e.get("dps") or 0))
    out = []
    for m, (ex, dps) in seen_month.items():
        def mk(y):
            try:
                return date(y, m, ex.day)
            except ValueError:
                return date(y, m, 28)
        d0 = mk(today.year)
        if d0 <= today:
            d0 = mk(today.year + 1)
        if today < d0 <= end and dps > 0:
            out.append({"date": d0.isoformat(), "dps": round(dps, 4),
                        "amount": round(dps * shares, 2)})
    return sorted(out, key=lambda x: x["date"])


def _cash_dps(events, start, year=None):
    """每股已实施分红合计（真实现金口径，含特别分红）。
    start：建仓日（含）之后除息的才算；year：限定除息日所在日历年。"""
    total = 0.0
    for x in events:
        ex = x.get("ex") or ""
        if len(ex) < 10:
            continue
        if year is not None and int(ex[:4]) != year:
            continue
        if start is not None and ex < start.isoformat():
            continue
        total += float(x.get("dps") or 0)
    return total


def build_holdings(stocks, etfs):
    idx = {}
    for x in stocks + etfs:
        idx[x["code"]] = x
    agg = {}
    for h in read_holdings():
        a = agg.setdefault(h["code"], {"code": h["code"], "shares": 0.0, "cost_mv": 0.0, "start": None, "lots": []})
        a["shares"] += h["shares"]
        a["cost_mv"] += h["shares"] * (h["cost"] or 0)
        a["lots"].append(h)
        if h.get("start") and (a["start"] is None or h["start"] < a["start"]):
            a["start"] = h["start"]
    for a in agg.values():
        a["cost"] = round(a["cost_mv"] / a["shares"], 4) if a["shares"] else 0.0

    res = []
    y0 = date.today().year
    tiso = date.today().isoformat()
    for h in agg.values():
        b = idx.get(h["code"])
        row = {"code": h["code"], "shares": h["shares"], "cost": h["cost"]}
        if not b:
            row["name"] = h["code"]
            res.append(row)
            continue
        price = b.get("price") or 0
        cost = h["cost"] if (h["cost"] and h["cost"] > 0) else price
        # 实际到账：按每笔买入的建仓日逐笔过滤（加仓部分不算早期分红）
        events = b.get("div_events") or b.get("fund_dividends") or []
        got_cash, rec_cash = 0.0, 0.0
        for lot in h["lots"]:
            st = lot.get("start")
            got_cash += _cash_dps(events, st, None if st else y0) * lot["shares"]
            rec_cash += _cash_dps(events, st, y0) * lot["shares"]
        got_sum = round(got_cash, 2)
        received = round(rec_cash, 2)
        today_cash = 0.0
        for lot in h["lots"]:
            st = lot.get("start")
            for x in events:
                ex = x.get("ex") or ""
                if ex == tiso and (st is None or st.isoformat() <= ex):
                    today_cash += float(x.get("dps") or 0) * lot["shares"]
        days_out = max((date.today() - h["start"]).days, 1) if h.get("start") else 365
        start_s = h["start"].isoformat() if h.get("start") else None

        # 年度分红测算：ETF 用滚动 12 个月基金分红（月度分红基金按完整日历年会失真）；
        # 个股仍按最近完整财年已实施分红（v5 口径）
        if b.get("fund_ttm_dps") is not None:
            dps_ref = b.get("fund_ttm_dps")
            annual_basis = "滚动 12 个月基金分红"
        else:
            dps_ref = b.get("dps_last_full")
            if dps_ref is None:
                by = b.get("div_by_year") or {}
                dps_ref = round(sum(x["dps"] for x in (by.get(str(y0 - 1)) or [])), 4)
            annual_basis = "最近完整财年已实施分红"
        nd = next_div_date((b.get("div_by_year") or {}).get(str(y0)) or [])

        annual = round((dps_ref or 0) * h["shares"], 2)
        row.update({
            "name": b.get("name"), "price": price,
            "div_yield": b.get("div_yield"),
            "mv": round(price * h["shares"], 2),
            "cost_mv": round(cost * h["shares"], 2),
            "pnl": round((price - cost) * h["shares"], 2),
            "pnl_pct": round((price - cost) / cost * 100, 2) if cost else None,
            "received": received,
            "today_div": round(today_cash, 2),
            "got": got_sum, "days": days_out, "start": start_s,
            "dps_ref": dps_ref, "annual_div": annual,
            "annual_basis": annual_basis,
            "yield_on_cost": round(annual / (cost * h["shares"]) * 100, 2) if cost and h["shares"] else None,
            "next_date": (("约" + str(nd.month) + "月") if nd else None),
            "next_iso": nd.isoformat() if nd else None,
        })
        res.append(row)
    return res


def main():
    today = date.today()
    out = {
        # as_of = 行情对应的真实交易日（不是抓取时间）；凌晨/盘前补抓也不会标错日期
        "as_of": (RAW.get("trade_date") or (RAW.get("fetched_at") or "")[:10])[:10],
        "trade_date": (RAW.get("trade_date") or (RAW.get("fetched_at") or "")[:10])[:10],
        "generated_at": RAW.get("fetched_at"),
        "source": RAW.get("source") or "同花顺金融数据 API",
        "rules_version": RULES.get("version"),
        "stocks": [], "etfs": [],
        "warnings": list(RAW.get("errors") or []),
    }
    gate_cfg = RULES.get("gate", {})
    pos_cfg = RULES.get("position", {})

    for code, d in RAW["stocks"].items():
        s = dict(d)
        tag = TAGS.get(code, [])
        all_events = list(s.get("div_events") or [])
        events = list(all_events)
        first_year = min([int(e["ex"][:4]) for e in all_events if e.get("ex")], default=None)
        if events:
            kept, dropped = _eligible_events(code, events)
            s["special_excluded"] = dropped
            events = kept
        else:
            s["dividend_data_missing"] = True
        s["div_by_year"] = {}
        for e in events:
            ex = _date(e.get("ex"))
            if ex and ex.year >= today.year - 4:
                s["div_by_year"].setdefault(str(ex.year), []).append(e)
        for yy in s["div_by_year"]:
            s["div_by_year"][yy].sort(key=lambda x: x.get("ex") or "")
        s["div_by_fy"] = {}
        for e in events:
            fy = _fiscal_year(e)
            if fy is not None and fy >= today.year - 5:
                s["div_by_fy"].setdefault(str(fy), []).append(e)
        for yy in s["div_by_fy"]:
            s["div_by_fy"][yy].sort(key=lambda x: x.get("ex") or "")
        annual = _annual_totals(events)
        s["annual_totals"] = annual

        # 最近两个完整财年（按分红所属报告期；当前财年不计入“完整财年”）
        completed = sorted([y for y in annual if y < today.year])
        last_full = completed[-1] if completed else None
        prev_full = completed[-2] if len(completed) > 1 else None
        s["dps_last_full"] = annual.get(last_full) if last_full else None
        s["dps_prev_full"] = annual.get(prev_full) if prev_full else None
        s["last_full_year"] = last_full
        s["prev_full_year"] = prev_full
        s["div_cut"] = bool(
            last_full is not None and prev_full is not None
            and annual.get(last_full, 0) < annual.get(prev_full, 0)
        )
        s["dps_year_cur"] = round(sum(
            float(e.get("dps") or 0) for e in events
            if _date(e.get("ex")) is not None and _date(e.get("ex")).year == today.year
        ), 4)

        ttm = _ttm_dps(events, today)
        prior_ttm = _prior_ttm_dps(events, today)
        s["dps_ttm"] = ttm
        s["dps_prior_ttm"] = prior_ttm
        s["dps_yoy_decline"] = bool(ttm < prior_ttm and prior_ttm > 0)
        s["div_years"] = _consecutive_years(annual)
        s["div_year"] = today.year
        # 个股分红档案：累计次数 / 近5年分红增长 / 近3年均派息
        s["div_count"] = len(all_events)
        if last_full is not None and (last_full - 5) in annual and annual[last_full - 5] > 0:
            s["div_growth_5y"] = round((annual[last_full] / annual[last_full - 5] - 1) * 100, 1)
        else:
            s["div_growth_5y"] = None
        last3 = completed[-3:]
        s["avg3_dps"] = round(sum(annual[y] for y in last3) / len(last3), 4) if last3 else None

        s["dps_used"] = ttm
        s["yield_basis"] = "滚动 12 个月 TTM"
        # 周期股：门槛与参考价改用 5–10 年平均 D（v5 口径；不足 5 年不买，由 gate_checks 拦截）
        if is_cycle(tag):
            avg, n_years = _cycle_avg_dps(annual, today, RULES.get("cycle", {}), first_year)
            s["dps_avg"] = avg
            s["avg_years"] = n_years
            if avg is not None and avg > 0:
                s["dps_used"] = avg
                s["yield_basis"] = "周期股 5–10 年平均 D（%d 年）" % n_years
        price = s.get("price")
        s["div_yield"] = round(s["dps_used"] / price * 100, 2) if (price and s.get("dps_used")) else None
        if s.get("dps_used") is not None and price:
            s["ref_yield"] = s["div_yield"]

        # 指标兜底
        if s.get("debt_ratio") is None:
            s["debt_ratio"] = s.get("debt_ratio_calc")
        s["near"] = False
        s["hard"] = hard_checks(s, tag)
        s["soft"] = soft_checks(s, tag)

        checks, veto = gate_checks(s, tag, today)
        # 周期股 ROE 仍需 ≥ 10%，但用近 3 年均；若接口缺失则直接不达标
        ok = all(c[0] for c in checks) and not veto and not s["hard"]

        ref, src, g_used = ref_price_of(s, tag)
        s["ref_price"], s["ref_src"], s["g_used"] = ref, src, g_used
        last_full_dps = s.get("dps_last_full") or 0
        ttm_dps = s.get("dps_ttm") or 0
        r_cfg = RULES.get("ref_price", {})
        min_yield = r_cfg.get("min_yield") or (RULES.get("gate", {}).get("div_yield_min", 4.5) / 100.0)
        s["yield_last_full"] = round(last_full_dps / price * 100, 2) if (price and last_full_dps) else None
        s["ref_last_full"] = round(
            last_full_dps / min_yield, 2
        ) if last_full_dps else None
        watch_tag = any(str(t).startswith("watch") for t in (tag or []))
        auto_watch = bool(
            not is_cycle(tag) and last_full_dps > 0 and ttm_dps < last_full_dps * 0.75
            and (s.get("div_years") or 0) >= 5 and (s.get("roe3") or 0) >= 10
        )
        s["watch_special"] = bool(watch_tag or auto_watch)
        s["watch_reason"] = "人工标记" if watch_tag else ("分红节奏待核" if auto_watch else None)
        if ref and price:
            s["at_ref"] = price <= ref
        else:
            s["at_ref"] = False
        lowpos = (s.get("position") is not None and s["position"] <= pos_cfg.get("low", 40))
        s["low_position"] = lowpos
        s["score"] = score_of(s)

        s["pool"] = "ok" if ok else None
        s["veto"] = list(veto) + s["hard"]

        notes = []
        if s["hard"]:
            notes.append("硬伤：" + "；".join(s["hard"]))
        if s.get("special_excluded"):
            notes.append("特别分红未满连续 3 年，已剔除 %d 次" % len(s["special_excluded"]))
        if ok:
            notes.append("三条全中 + 参考分 %s → 达标（可买）" % s["score"])
        else:
            fails = [m for okk, m in checks if not okk]
            if veto:
                notes.append("一票否决：" + "、".join(veto))
            if fails:
                notes.append("未过门槛：" + "；".join(fails))
            s["near"] = (len(fails) == 1 and not veto and not s["hard"])

        if s.get("dps_used") is not None:
            notes.append("%s · D=%s · 现价股息率 %s%%" % (
                s.get("yield_basis"), s.get("dps_used"), s.get("div_yield")))
        if is_cycle(tag):
            notes.append("周期股（两年否决口径）；连续分红 %s 年；ROE3 %s%%" % (
                s.get("div_years"), s.get("roe3")))
        if s.get("div_cut"):
            notes.append("最近完整财年（%s）分红 %s 低于上一财年（%s）%s" % (
                s.get("last_full_year"), s.get("dps_last_full"),
                s.get("prev_full_year"), s.get("dps_prev_full")))
        if s.get("watch_special"):
            notes.append(
                "特例观察（%s）：TTM D=%s；最近完整财年 D=%s，按完整财年股息率 %s%%、辅助参考价 ¥%s（非 v5 门槛口径）" % (
                    s.get("watch_reason"), s.get("dps_ttm"), s.get("dps_last_full"),
                    s.get("yield_last_full"), s.get("ref_last_full")))

        if ref and price:
            if price <= ref:
                notes.append("现价已到参考价 ¥%s（%s）" % (ref, src))
            elif price <= ref * 1.20:
                notes.append("接近参考价 ¥%s（%s）" % (ref, src))
            else:
                notes.append("离参考价 ¥%s 还远（%s）" % (ref, src))

        extra = []
        for label, key in [("毛利率", "gross_margin"), ("净利率", "net_margin"),
                           ("负债率", "debt_ratio"), ("分红率", "payout"),
                           ("现金流覆盖", "ocf_cover")]:
            if s.get(key) is not None:
                suffix = " 倍" if key == "ocf_cover" else "%"
                extra.append("%s %s%s" % (label, s[key], suffix))
        hists = s.get("np_growth_hist") or []
        if hists:
            extra.append("净利增速 %s%%" % hists[0].get("yoy"))
        revs = s.get("rev_growth_hist") or []
        if revs:
            extra.append("营收增速 %s%%" % revs[0].get("yoy"))
        if extra:
            notes.append(" · ".join(extra))
        if s["soft"]:
            notes.append("软伤：" + "；".join(s["soft"]))
        if s.get("price") is None:
            notes.append("未取到行情")
        if s.get("errors"):
            notes.append("数据提示：" + "；".join(s["errors"]))

        stars = 0
        if s["pool"]:
            stars = 1
            if lowpos or s["at_ref"]:
                stars = 2
            if lowpos and s["at_ref"]:
                stars = 3
        s["stars"], s["notes"], s["tags"] = stars, notes, tag
        out["stocks"].append(s)

    out["stocks"].sort(key=lambda x: (0 if x["pool"] else 1, -(x.get("score") or 0)))

    ef = RULES.get("etf", {}) or {}
    for code, d in RAW["etfs"].items():
        e = dict(d)
        cfg = (ef.get("targets", {}) or {}).get(code, {})
        ty = cfg.get("target_yield") or ef.get("target_yield", 0.05)
        e["target_yield"] = ty
        fund_events = e.get("fund_dividends") or []
        fund_ttm = _ttm_dps(fund_events, today)
        e["fund_ttm_dps"] = fund_ttm
        e["div_year"] = today.year
        e["div_count"] = len(fund_events)
        # 基金分红没有报告期概念，按除息日所在日历年归集（与页面“本年度已实施”一致）
        e["dps_year_cur"] = round(sum(
            float(x.get("dps") or 0) for x in fund_events
            if (x.get("ex") or "")[:4] == str(today.year)
        ), 4)
        e["fund_div_yield"] = round(fund_ttm / e["price"] * 100, 2) if (e.get("price") and fund_ttm) else None
        index_yield = cfg.get("index_dividend_yield")
        if index_yield is not None:
            index_yield = float(index_yield)
            e["index_yield"] = index_yield
            e["dps_index"] = round(e["price"] * index_yield / 100, 4) if e.get("price") else None
            e["index_yield_note"] = cfg.get("index_yield_note") or "人工配置"
            e["yield_basis"] = "指数股息率 %.2f%%（%s）" % (index_yield, e["index_yield_note"])
        else:
            e["index_yield"] = None
            e["dps_index"] = None
            e["yield_basis"] = "基金实际分红滚动 12 个月（指数股息率接口不提供，暂代）"
        #
        d_yield = index_yield if index_yield is not None else (e.get("fund_div_yield") or 0)
        e["div_yield"] = round(d_yield, 2) if d_yield is not None else None
        if e.get("dps_index"):
            e["ref_price"] = round(e["dps_index"] / ty, 3)
        elif fund_ttm:
            e["ref_price"] = round(fund_ttm / ty, 3)
        else:
            e["ref_price"] = None
        lowv, highv = e.get("year_low"), e.get("year_high")
        if "low" in e:
            lowv, highv = e.get("low"), e.get("high")
        buys = []
        if lowv is not None and highv is not None and highv > lowv:
            for pct in (60, 40, 20):
                buys.append(round(lowv + (highv - lowv) * pct / 100.0, 3))
        e["buy_levels"] = buys
        notes = []
        notes.append(e.get("yield_basis"))
        if e.get("index_code"):
            notes.append("跟踪指数 %s（%s）" % (e.get("index_name"), e.get("index_code")))
        if e.get("ref_price"):
            notes.append("参考价 ¥%s（D%s ÷ 目标股息率 %.0f%%）" % (
                e["ref_price"], e.get("dps_index") or e.get("fund_ttm_dps"), ty * 100))
        if buys:
            notes.append("三档买点 %s（250 日区间 60/40/20）" % " / ".join([str(x) for x in buys]))
        if e.get("index_yield") is not None:
            iy = e["index_yield"]
            if iy < 3.5:
                notes.append("指数股息率 %.2f%% < 3.5%% → 清仓" % iy)
            elif iy < 4.0:
                notes.append("指数股息率 %.2f%% < 4%% → 减 1/3" % iy)
            else:
                notes.append("指数股息率 %.2f%%：未触发减仓线" % iy)
        notes.append("卖出：指数股息率 <4% 减 1/3，<3.5% 清仓；港股通 ETF 溢价 ≤1% 才买")
        if cfg.get("fee") is not None:
            notes.append("费率 %s%%" % cfg["fee"])
        if e.get("fund_scale") is not None:
            notes.append("基金规模 %.1f 亿" % (e["fund_scale"] / 1e8))
        if e.get("errors"):
            notes.append("数据提示：" + "；".join(e["errors"]))
        e["notes"] = notes
        out["etfs"].append(e)

    out["holdings"] = build_holdings(out["stocks"], out["etfs"])

    # 分红日历（未来 12 个月估算）+ 今日到账 + 覆盖生活/复利参数
    bmap = {x["code"]: x for x in out["stocks"] + out["etfs"]}
    calendar = []
    for h in out["holdings"]:
        b = bmap.get(h["code"])
        if not b or not h.get("shares"):
            continue
        for ev in _project_calendar(b, h["shares"], today):
            calendar.append({"date": ev["date"], "code": h["code"],
                             "name": b.get("name") or h["code"],
                             "dps": ev["dps"], "amount": ev["amount"]})
    calendar.sort(key=lambda x: x["date"])
    monthly = []
    end = today + timedelta(days=365)
    y, m = today.year, today.month
    while (y, m) <= (end.year, end.month):
        key = "%04d-%02d" % (y, m)
        monthly.append({"month": key, "amount": round(sum(
            c["amount"] for c in calendar if c["date"][:7] == key), 2)})
        m += 1
        if m > 12:
            m, y = 1, y + 1
    out["calendar"] = calendar
    out["calendar_monthly"] = monthly
    out["calendar_total"] = round(sum(c["amount"] for c in calendar), 2)
    td_items = [{"code": h["code"], "name": h.get("name") or h["code"], "amount": h["today_div"]}
                for h in out["holdings"] if (h.get("today_div") or 0) > 0]
    out["today_div"] = {"date": today.isoformat(),
                        "total": round(sum(x["amount"] for x in td_items), 2),
                        "items": td_items}
    starts = [h["start"] for h in out["holdings"] if h.get("start")]
    out["first_start"] = min(starts) if starts else None
    out["expenses"] = RULES.get("expenses") or []
    out["monthly_add"] = RULES.get("monthly_add", 4000)

    total = RULES.get("total_assets") or 0
    tw = RULES.get("target_weights", {}) or {}
    for h in out["holdings"]:
        if total:
            h["weight"] = round((h.get("mv") or 0) / total * 100, 1)
        if h["code"] in tw:
            h["target"] = tw[h["code"]]
            if h.get("weight") is not None:
                h["weight_diff"] = round(h["weight"] - h["target"], 1)
    out["total_assets"] = total
    if total:
        out["cash"] = round(total - sum((h.get("mv") or 0) for h in out["holdings"]), 2)

    (ROOT / "data.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "web").mkdir(exist_ok=True)
    (ROOT / "web" / "data.js").write_text(
        "window.__DATA__ = " + json.dumps(out, ensure_ascii=False) + ";", encoding="utf-8")

    print("\n数据日期 %s  股票 %d 只  ETF %d 只  持仓 %d 条" % (
        out["as_of"], len(out["stocks"]), len(out["etfs"]), len(out["holdings"])))
    print("\n代码   名称        现价    参考价  池   星  股息%  位置")
    for s in out["stocks"]:
        print("  %s %-8s %7s  %7s  %-3s %s  %5s  %5s" % (
            s["code"], s.get("name", ""), s.get("price"), s.get("ref_price") or "—",
            "OK" if s["pool"] else "-", "★" * s["stars"], s.get("div_yield"), s.get("position")))
        for n in s["notes"]:
            print("        · " + n)


if __name__ == "__main__":
    main()
