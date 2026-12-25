# -*- coding: utf-8 -*-
"""
calc.py —— 规则层：raw.json + rules.json + holdings.txt → data.json / web/data.js
"""
import json
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = json.loads((ROOT / "raw.json").read_text(encoding="utf-8"))
RULES = json.loads((ROOT / "rules.json").read_text(encoding="utf-8"))
TAGS = json.loads((ROOT / "tags.json").read_text(encoding="utf-8")) if (ROOT / "tags.json").exists() else {}


def clamp(x, a, b):
    return max(a, min(b, x))


def lin(v, lo, hi, full):
    if v is None:
        return None
    if lo == hi:
        return full
    return clamp((v - lo) / (hi - lo), 0, 1) * full


def gate_checks(s):
    g1, g2 = RULES["low_pb"]["gate"], RULES["high_roe"]["gate"]
    low = [
        (s.get("pb") is not None and s["pb"] <= g1["pb_max"], f'PB {s.get("pb")}（需 ≤ {g1["pb_max"]}）'),
        (s.get("pe") is not None and s["pe"] <= g1["pe_max"], f'PE {s.get("pe")}（需 ≤ {g1["pe_max"]}）'),
        (s.get("turnover") is not None and s["turnover"] <= g1["turnover_max"], f'换手 {s.get("turnover")}%（需 ≤ {g1["turnover_max"]}%）'),
        (s.get("div_yield") is not None and s["div_yield"] >= g1["div_yield_min"], f'股息 {s.get("div_yield")}%（需 ≥ {g1["div_yield_min"]}%）'),
    ]
    high = [
        (s.get("roe3") is not None and s["roe3"] >= g2["roe_min"], f'ROE {s.get("roe3")}%（需 ≥ {g2["roe_min"]}%）'),
        (s.get("div_years") is not None and s["div_years"] >= g2["div_years_min"], f'连续分红 {s.get("div_years")} 年（需 ≥ {g2["div_years_min"]} 年）'),
        (s.get("div_yield") is not None and s["div_yield"] >= g2["div_yield_min"], f'股息 {s.get("div_yield")}%（需 ≥ {g2["div_yield_min"]}%）'),
    ]
    return low, high


def score_of(s):
    parts = {
        "div_yield": lin(s.get("div_yield"), 3, 6, 16),
        "roe": lin(s.get("roe3"), 8, 18, 11),
        "pb": lin(s.get("pb"), 2.0, 0.5, 9),
        "pe": lin(s.get("pe"), 25, 5, 7),
        "turnover": lin(s.get("turnover"), 3.0, 0.5, 4),
    }
    pos = s.get("position")
    parts["watch_zone"] = None if pos is None else (5 if pos <= RULES["position"]["low"] else 0)

    got = sum(v for v in parts.values() if v is not None)
    mx = sum(RULES["score"]["weights"][k] for k, v in parts.items() if v is not None)
    score = round(100 * got / mx, 1) if mx else 0
    missing = [k for k in RULES["score"]["weights"] if k not in parts]
    return score, missing


def ref_price_of(s, tag):
    low, high = s.get("year_low"), s.get("year_high")
    if low is None or high is None or high <= low:
        return None, None
    p = RULES["ref_price"]["low_pct"]
    if "regional_bank" in tag:
        pct = p["regional_bank"]
    elif "high_leverage" in tag:
        pct = p["high_leverage"]
    elif "central_soe" in tag:
        pct = p["central_soe"]
    elif s.get("pool") == "low_pb":
        pct = p["low_pb"]
    else:
        pct = p["normal"]
        a = low + (high - low) * pct / 100.0
    dps = s.get("dps_year")
    if not dps:
        by = s.get("div_by_year") or {}
        items = by.get(str((s.get("div_year") or 0) - 1)) or []
        dps = round(sum(x["dps"] for x in items), 4)
    b = None
    if dps:
                b = dps / (RULES["ref_price"]["target_div_yield"] / 100.0)
    cands = [x for x in (a, b) if x is not None]
    if not cands:
        return None, None
    ref = min(cands)
    return round(ref, 2), ("低位标准" if ref == a else "股息估值")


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


def build_holdings(stocks, etfs):
    idx = {}
    for x in stocks + etfs:
        idx[x["code"]] = x
    res = []
    for h in read_holdings():
        b = idx.get(h["code"])
        row = {"code": h["code"], "shares": h["shares"], "cost": h["cost"]}
        if not b:
            row["name"] = h["code"]
            res.append(row)
            continue
        price = b.get("price") or 0
        cost = h["cost"] if (h["cost"] and h["cost"] > 0) else price
        dps_year = b.get("dps_year") or 0
        ycur = b.get("div_year") or 0
        by = b.get("div_by_year") or {}
        cur = by.get(str(ycur)) or []
        prev = by.get(str(ycur - 1)) or cur
        dps_ref = round(sum(x["dps"] for x in prev), 4)
        nd = next_div_date(cur)

        annual = round(dps_ref * h["shares"], 2)
        if h.get("start"):
            st = h["start"]
            days = max((date.today() - st).days, 1)
            got_ps = 0.0
            for items in by.values():
                for x in items:
                    if st.isoformat() <= x["ex"] <= date.today().isoformat():
                        got_ps += x["dps"]
            got_sum = round(got_ps * h["shares"], 2)
            start_s, days_out = st.isoformat(), days
        else:
            got_sum = round(dps_year * h["shares"], 2)
            start_s, days_out = None, 365

        row.update({
            "name": b.get("name"), "price": price,
            "div_yield": b.get("div_yield"),
            "mv": round(price * h["shares"], 2),
            "cost_mv": round(cost * h["shares"], 2),
            "pnl": round((price - cost) * h["shares"], 2),
            "pnl_pct": round((price - cost) / cost * 100, 2) if cost else None,
            "received": round(dps_year * h["shares"], 2),
            "got": got_sum,
            "days": days_out,
            "start": start_s,
            "dps_ref": dps_ref,
            "annual_div": annual,
            "yield_on_cost": round(annual / (cost * h["shares"]) * 100, 2) if cost and h["shares"] else None,
            "next_date": (("约" + str(nd.month) + "月") if nd else None),
            "next_iso": nd.isoformat() if nd else None,
        })
        res.append(row)
    return res


def main():
    out = {"as_of": RAW["fetched_at"][:10], "generated_at": RAW["fetched_at"],
           "stocks": [], "etfs": []}

    for code, d in RAW["stocks"].items():
        s = dict(d)
        if s.get("low") is not None:
            s["year_low"], s["year_high"] = s.pop("low"), s.pop("high")

        tag = TAGS.get(code, [])
        low_checks, high_checks = gate_checks(s)
        ok_low = all(c[0] for c in low_checks)
        ok_high = all(c[0] for c in high_checks)

        score, missing = score_of(s)
        s["score"] = score
        s["pool"] = None
        if ok_low and score >= RULES["low_pb"]["score_min"]:
            s["pool"] = "low_pb"
        elif ok_high:
            s["pool"] = "high_roe"

        notes = []
        if s["pool"] == "low_pb":
            notes.append(f'四条全中 + 质量分 {score} → 低估池')
        elif s["pool"] == "high_roe":
            notes.append(f'ROE {s.get("roe3")}% · 连续分红 {s.get("div_years")} 年 · 股息 {s.get("div_yield")}% → 优质池')
        else:
            fail_low = [m for ok, m in low_checks if not ok]
            fail_high = [m for ok, m in high_checks if not ok]
            miss = fail_low if len(fail_low) <= len(fail_high) else fail_high
            s["near"] = (len(miss) == 1)
            notes.append("未过门槛：" + "；".join(miss))

        ref, src = ref_price_of(s, tag)
        price = s.get("price")
        s["ref_price"], s["ref_src"] = ref, src
        if ref and price:
            if price <= ref:
                notes.append(f"现价已到参考价 ¥{ref}（{src}）")
            elif price <= ref * (1 + RULES["ref_price"]["hide_if_price_above_ref_pct"] / 100):
                notes.append(f"现价还没到参考价 ¥{ref}（{src}），到达后可列入观察名单")
            else:
                notes.append(f"离参考价 ¥{ref} 还远，先放着")

        lowpos = (s.get("position") or 100) <= RULES["position"]["low"]
        atref = bool(ref and price and price <= ref)
        stars = 0
        if s["pool"]:
            stars = 1
            if lowpos or atref:
                stars = 2
            if lowpos and atref:
                stars = 3
        s["stars"], s["notes"], s["tags"] = stars, notes, tag
        out["stocks"].append(s)

    out["stocks"].sort(key=lambda x: (0 if x["pool"] else 1, -x["score"]))

    for code, d in RAW["etfs"].items():
        d = dict(d)
        if d.get("low") is not None:
            d["year_low"], d["year_high"] = d.pop("low"), d.pop("high")
        out["etfs"].append(d)

    out["holdings"] = build_holdings(out["stocks"], out["etfs"])

    (ROOT / "data.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "web").mkdir(exist_ok=True)
    (ROOT / "web" / "data.js").write_text(
        "window.__DATA__ = " + json.dumps(out, ensure_ascii=False) + ";", encoding="utf-8")

    print(f"数据日期 {out['as_of']}　股票 {len(out['stocks'])} 只　ETF {len(out['etfs'])} 只　持仓 {len(out['holdings'])} 条")
    for h in out["holdings"]:
        print("  持仓", h.get("name"), h.get("shares"), "股 · 建仓", h.get("start"), "· 持有", h.get("days"),
              "天 · 已收", h.get("got"), "· 年化", h.get("annual_div"), "· 下笔", h.get("next_date"))
    print("\n代码   名称        现价    PB    PE   换手%  股息%  ROE3   位置%  分数  池    星")
    for s in out["stocks"]:
        print(f'{s["code"]} {str(s.get("name","")):<8} {s.get("price") or "—":>7} '
              f'{s.get("pb") or "—":>6} {s.get("pe") or "—":>6} {s.get("turnover") or "—":>5} '
              f'{s.get("div_yield") or "—":>6} {s.get("roe3") or "—":>6} {s.get("position") or "—":>6} '
              f'{s["score"]:>5}  {s["pool"] or "-":<8} {"★" * s["stars"]}')
        print("        " + " | ".join(s["notes"]))
    print("\n评分未参与项（等补字段）：" + ", ".join(missing))


if __name__ == "__main__":
    main()