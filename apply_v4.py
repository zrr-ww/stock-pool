# -*- coding: utf-8 -*-
"""apply_v4.py —— 一键应用 v4：
   1) rules.json  换新（门槛 + 硬伤阈值 + DDM 参数）
   2) calc.py     重写（DDM 参考价 + 硬伤/软伤自动判 + 财务指标写进 notes）
   3) fetch.py    打补丁（roe_info 多抓 毛利率/净利率/负债率/经营现金流/每股收益/增速）
   4) tags.json   补 cycle / ind 标签
   5) 自动运行 calc.py
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# ---------- 0. 备份 ----------
for f in ("rules.json", "calc.py", "fetch.py", "tags.json"):
    p = ROOT / f
    if p.exists():
        b = p.with_name(p.name + ".bak")
        if not b.exists():
            shutil.copy2(p, b)
            print("  备份 ->", b.name)

# ---------- 1. rules.json ----------
RULES_TEXT = r'''{
  "_readme": "v4：门槛 股息≥4.5 / 连分≥5 / ROE≥10；参考价 DDM = D ÷ (R − g)，R=8%；硬伤自动判",
  "version": 4,
  "gate": { "div_yield_min": 4.5, "div_years_min": 5, "roe_min": 10.0 },
  "hard": { "np_growth_min": -10, "rev_growth_min": -10, "debt_max": 75 },
  "soft": { "payout_min": 30, "payout_max": 70, "ocf_cover_min": 1.0 },
  "position": { "window_days": 250, "low": 40, "high": 90 },
  "ref_price": { "R": 0.08, "g_default": 0.03, "g_cycle": 0.0, "hide_if_price_above_ref_pct": 50 },
  "score": {
    "weights": {
      "div_yield": 16, "div_growth": 16, "payout": 6, "roe": 11,
      "fcf": 6, "ocf_to_np": 6, "pb": 9, "pe": 7, "turnover": 4,
      "central_soe": 9, "industry": 10, "watch_zone": 5,
      "regional_bank": -8, "div_cut": -6, "leverage": -4, "profit_drop": -4, "no_growth": -6
    }
  },
  "stars": { "3": ["入池", "position<=40", "price<=ref_price"], "2": ["price<=ref_price"], "1": [] },
  "etf": { "display_only": true }
}
'''

# ---------- 2. calc.py ----------
CALC_TEXT = r'''# -*- coding: utf-8 -*-
"""calc.py —— 规则层 v4：raw.json + rules.json + holdings.txt → data.json / web/data.js"""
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


def gate_checks(s, tag):
    g = RULES["gate"]
    checks = [
        (s.get("div_yield") is not None and s["div_yield"] >= g["div_yield_min"],
         "股息 %s%%（需 ≥ %s%%）" % (s.get("div_yield"), g["div_yield_min"])),
        (s.get("div_years") is not None and s["div_years"] >= g["div_years_min"],
         "连续分红 %s 年（需 ≥ %s 年）" % (s.get("div_years"), g["div_years_min"])),
        (s.get("roe3") is not None and s["roe3"] >= g["roe_min"],
         "ROE %s%%（需 ≥ %s%%）" % (s.get("roe3"), g["roe_min"])),
    ]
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
    parts["watch_zone"] = None if pos is None else (5 if pos <= RULES["position"]["low"] else 0)
    got = sum(v for v in parts.values() if v is not None)
    mx = sum(RULES["score"]["weights"][k] for k, v in parts.items() if v is not None)
    score = round(100 * got / mx, 1) if mx else 0
    missing = [k for k in RULES["score"]["weights"] if k not in parts]
    return score, missing


def ref_price_of(s, tag):
    """参考价 = D ÷ (R − g)；R=8%；g：周期/分红下降→0，否则 3%
       D：今年已实施；若今年分红次数 < 去年（没分完/停分）→ 用去年全年"""
    cfg = RULES["ref_price"]
    r = cfg["R"]
    g = cfg["g_default"]
    by = s.get("div_by_year") or {}
    y = s.get("div_year") or 0
    cur = by.get(str(y)) or []
    prev = by.get(str(y - 1)) or []
    d_cur = round(sum(x["dps"] for x in cur), 4)
    d_prev = round(sum(x["dps"] for x in prev), 4)

    if any(str(t).startswith("cycle") for t in (tag or [])):
        g = cfg["g_cycle"]
    elif d_cur and d_prev and d_cur < d_prev:
        g = cfg["g_cycle"]

    if cur and prev and len(cur) < len(prev):
        d = d_prev
    else:
        d = d_cur or d_prev
    if not d:
        return None, None
    return round(d / (r - g), 2), ("DDM D%.3f÷(%.0f%%−%.0f%%)" % (d, r * 100, g * 100))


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
    agg = {}
    for h in read_holdings():
        a = agg.setdefault(h["code"], {"code": h["code"], "shares": 0.0, "cost_mv": 0.0, "start": None})
        a["shares"] += h["shares"]
        a["cost_mv"] += h["shares"] * (h["cost"] or 0)
        if h.get("start") and (a["start"] is None or h["start"] < a["start"]):
            a["start"] = h["start"]
    for a in agg.values():
        a["cost"] = round(a["cost_mv"] / a["shares"], 4) if a["shares"] else 0.0

    res = []
    for h in agg.values():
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

        annual = round(dps_ref * h["shares"], 2)
        row.update({
            "name": b.get("name"), "price": price,
            "div_yield": b.get("div_yield"),
            "mv": round(price * h["shares"], 2),
            "cost_mv": round(cost * h["shares"], 2),
            "pnl": round((price - cost) * h["shares"], 2),
            "pnl_pct": round((price - cost) / cost * 100, 2) if cost else None,
            "received": round(dps_year * h["shares"], 2),
            "got": got_sum, "days": days_out, "start": start_s,
            "dps_ref": dps_ref, "annual_div": annual,
            "yield_on_cost": round(annual / (cost * h["shares"]) * 100, 2) if cost and h["shares"] else None,
            "next_date": (("约" + str(nd.month) + "月") if nd else None),
            "next_iso": nd.isoformat() if nd else None,
        })
        res.append(row)
    return res


def main():
    out = {"as_of": RAW["fetched_at"][:10], "generated_at": RAW["fetched_at"],
           "stocks": [], "etfs": []}
    hard_cfg = RULES.get("hard", {})
    soft_cfg = RULES.get("soft", {})

    for code, d in RAW["stocks"].items():
        s = dict(d)
        if s.get("low") is not None:
            s["year_low"], s["year_high"] = s.pop("low"), s.pop("high")

        tag = TAGS.get(code, [])
        checks, veto = gate_checks(s, tag)
        ok = all(c[0] for c in checks) and not veto
        s["near"] = False

        score, missing = score_of(s)
        s["score"] = score

        # ---------- 硬伤 / 软伤（自动） ----------
        hard, soft = [], []
        eps = s.get("eps")
        if eps and eps > 0 and s.get("dps_year"):
            s["payout"] = round(s["dps_year"] / eps * 100, 1)
        if s.get("np_growth") is not None and s["np_growth"] < hard_cfg.get("np_growth_min", -10):
            hard.append("净利 %s%%（单年 −10%%+）" % s["np_growth"])
        if s.get("rev_growth") is not None and s["rev_growth"] < hard_cfg.get("rev_growth_min", -10):
            hard.append("营收 %s%%（单年 −10%%+）" % s["rev_growth"])
        is_bank = any(str(t) == "ind:银行" for t in (tag or []))
        if s.get("debt_ratio") is not None and (not is_bank) and s["debt_ratio"] > hard_cfg.get("debt_max", 75):
            hard.append("负债率 %s%% > 75%%" % s["debt_ratio"])
        if s.get("payout") is not None and (s["payout"] > soft_cfg.get("payout_max", 70)
                                            or s["payout"] < soft_cfg.get("payout_min", 30)):
            soft.append("分红率 %s%%" % s["payout"])
        if s.get("ocf_ps") and s.get("dps_year"):
            s["ocf_cover"] = round(s["ocf_ps"] / s["dps_year"], 2)
            if s["ocf_cover"] < soft_cfg.get("ocf_cover_min", 1.0):
                soft.append("经营现金流只够分红 %s 倍" % s["ocf_cover"])

        if hard:
            ok = False
        s["pool"] = "ok" if ok else None
        s["veto"] = list(veto) + hard

        notes = []
        if hard:
            notes.append("硬伤：" + "；".join(hard))
        if ok:
            notes.append("三条全中 + 质量分 %s → 达标（可买）" % score)
        else:
            fails = [m for okk, m in checks if not okk]
            if veto:
                notes.append("一票否决：" + "、".join(veto))
            if fails:
                notes.append("未过门槛：" + "；".join(fails))
            s["near"] = (len(fails) == 1 and not veto and not hard)

        ref, src = ref_price_of(s, tag)
        price = s.get("price")
        s["ref_price"], s["ref_src"] = ref, src
        if ref and price:
            if price <= ref:
                notes.append("现价已到参考价 ¥%s（%s）" % (ref, src))
            elif price <= ref * (1 + RULES["ref_price"]["hide_if_price_above_ref_pct"] / 100):
                notes.append("现价还没到参考价 ¥%s（%s），到达后可列入观察名单" % (ref, src))
            else:
                notes.append("离参考价 ¥%s 还远，先放着" % ref)

        extra = []
        if s.get("gross_margin") is not None:
            extra.append("毛利率 %s%%" % s["gross_margin"])
        if s.get("net_margin") is not None:
            extra.append("净利率 %s%%" % s["net_margin"])
        if s.get("debt_ratio") is not None:
            extra.append("负债率 %s%%" % s["debt_ratio"])
        if s.get("payout") is not None:
            extra.append("分红率 %s%%" % s["payout"])
        if s.get("ocf_cover") is not None:
            extra.append("现金流覆盖 %s 倍" % s["ocf_cover"])
        if s.get("np_growth") is not None:
            extra.append("净利增速 %s%%" % s["np_growth"])
        if extra:
            notes.append(" · ".join(extra))
        if soft:
            notes.append("软伤：" + "；".join(soft))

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

    print("\n数据日期 %s  股票 %d 只  ETF %d 只  持仓 %d 条" % (
        out["as_of"], len(out["stocks"]), len(out["etfs"]), len(out["holdings"])))
    print("\n代码   名称        现价    参考价  池   星")
    for s in out["stocks"]:
        print("  %s %-8s %7s  %7s  %-3s %s" % (
            s["code"], s.get("name", ""), s.get("price"), s.get("ref_price") or "—",
            "OK" if s["pool"] else "-", "★" * s["stars"]))
        for n in s["notes"]:
            print("        · " + n)


if __name__ == "__main__":
    main()
'''

# ---------- 3. fetch.py 补丁（roe_info 多抓财务字段） ----------
OLD_RET = '''    return {"roe3": round(float(s.mean()), 2),
            "roe_list": [round(float(x), 2) for x in s]}'''
NEW_RET = '''    out = {"roe3": round(float(s.mean()), 2),
           "roe_list": [round(float(x), 2) for x in s]}
    try:
        if len(ann):
            last = ann.iloc[-1]

            def _g(name):
                try:
                    return num(last[name])
                except Exception:
                    return None

            out["gross_margin"] = _g("销售毛利率(%)")
            out["net_margin"] = _g("销售净利率(%)")
            out["debt_ratio"] = _g("资产负债率(%)")
            out["ocf_ps"] = _g("每股经营性现金流(元)")
            out["eps"] = _g("摊薄每股收益(元)")
            out["np_growth"] = _g("净利润增长率(%)")
            out["rev_growth"] = _g("主营业务收入增长率(%)")
    except Exception:
        pass
    return out'''

# ---------- 写文件 ----------
(ROOT / "rules.json").write_text(RULES_TEXT, encoding="utf-8")
print("  写入 rules.json")
(ROOT / "calc.py").write_text(CALC_TEXT, encoding="utf-8")
print("  写入 calc.py")

fp = ROOT / "fetch.py"
if fp.exists():
    txt = fp.read_text(encoding="utf-8")
    if OLD_RET in txt:
        fp.write_text(txt.replace(OLD_RET, NEW_RET), encoding="utf-8")
        print("  fetch.py 打补丁 OK")
    elif "gross_margin" in txt:
        print("  fetch.py 已经打过补丁，跳过")
    else:
        print("  !! fetch.py 找不到锚点，未修改（把 fetch.py 发我看看）")
else:
    print("  !! 没有 fetch.py")

# ---------- tags.json 合并 ----------
tp = ROOT / "tags.json"
tg = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else {}


def add(code, *vals):
    a = tg.setdefault(code, [])
    for v in vals:
        if v not in a:
            a.append(v)


add("601088", "cycle")
add("600938", "cycle")
add("601857", "cycle")
add("601919", "cycle")
add("600036", "ind:银行")
add("601229", "ind:银行")
add("601318", "ind:保险")
add("600900", "ind:电力")
add("000333", "ind:家电")
add("000895", "ind:食品")
tp.write_text(json.dumps(tg, ensure_ascii=False, indent=2), encoding="utf-8")
print("  tags.json 已合并（cycle / ind 标签）")

# ---------- 4. 跑 calc ----------
print("\n=== 运行 calc.py ===")
subprocess.run([sys.executable, str(ROOT / "calc.py")], cwd=str(ROOT))
print("\n完成。接着执行： git add . && git commit -m \"v4: DDM参考价 + 财务字段 + 硬伤自动判\" && git push")