# -*- coding: utf-8 -*-
"""apply_v9.py —— 分红数据源换成新浪（含 中期/特别分派），东财兜底"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
fp = ROOT / "fetch.py"

b = fp.with_name("fetch.py.bak6")
if fp.exists() and not b.exists():
    shutil.copy2(fp, b)

t = fp.read_text(encoding="utf-8")

NEW_DIV = '''def _div_sina(code):
    """新浪 分红配股（含 中期 / 特别分派）→ [{"ex": Timestamp, "dps": 每股}]"""
    url = "http://vip.stock.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/%s.phtml" % code
    r = requests.get(url, headers=_UA, timeout=20)
    r.encoding = "gb18030"
    out = []
    for tt in pd.read_html(r.text):
        df = tt.copy()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = ["_".join([str(x) for x in c if str(x) != "nan"]) for c in df.columns]
        else:
            df.columns = [str(c) for c in df.columns]
        c_ex = next((c for c in df.columns if "除权除息日" in c), None)
        c_px = next((c for c in df.columns if "派息" in c), None)
        c_st = next((c for c in df.columns if "进度" in c), None)
        if not c_ex or not c_px:
            continue
        for _, row in df.iterrows():
            if c_st and "实施" not in str(row.get(c_st, "")):
                continue
            ex = pd.to_datetime(row.get(c_ex), errors="coerce")
            v = num(row.get(c_px))
            if pd.isna(ex) or not v or v <= 0:
                continue
            out.append({"ex": ex, "dps": round(v / 10.0, 4)})
    return out


def div_info(code, price):
    """本自然年已实施分红 → 当年股息率 + 历年分红明细（新浪为主，东财兜底）"""
    recs = []
    try:
        recs = _div_sina(code)
    except Exception as e:
        print("      [warn] 新浪分红失败", code, e)

    if not recs:
        try:
            df = ak.stock_fhps_detail_em(symbol=code)
            if df is not None and not df.empty and "现金分红-现金分红比例" in df.columns:
                exs = pd.to_datetime(col(df, "除权除息日"), errors="coerce")
                for (_, rr), ex in zip(df.iterrows(), exs):
                    v = num(rr.get("现金分红-现金分红比例"))
                    if pd.isna(ex) or not v or v <= 0:
                        continue
                    recs.append({"ex": ex, "dps": round(v / 10.0, 4)})
        except Exception as e:
            print("      [warn] 东财分红失败", code, e)

    if not recs:
        return {}

    paid = pd.DataFrame(recs)
    paid["ex"] = pd.to_datetime(paid["ex"], errors="coerce")
    paid = paid.dropna(subset=["ex"]).sort_values("ex")
    today = pd.Timestamp(date.today())
    paid = paid[paid["ex"] <= today]
    if paid.empty:
        return {}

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

    ys = sorted(set(int(x) for x in paid["ex"].dt.year))
    n = 0
    if ys:
        n = 1
        for i in range(len(ys) - 1, 0, -1):
            if ys[i] - ys[i - 1] == 1:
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
            "last_div_year": ys[-1] if ys else None}'''

i = t.find("def div_info(code, price):")
j = t.find("# ---------- 4. ROE")
if "_div_sina" in t:
    print("fetch.py 已改过，跳过")
elif i > 0 and j > i:
    t = t[:i] + NEW_DIV + "\n\n\n" + t[j:]
    fp.write_text(t, encoding="utf-8")
    print("fetch.py 分红段 OK")
else:
    print("!! fetch.py 找不到锚点")

print("\n=== 试跑：云南白药 的当年分红 ===")
subprocess.run([sys.executable, "-c",
                "import fetch; d = fetch.div_info('000538', 58.54); "
                "print('次数', d.get('div_count_year'), '| 每股', d.get('dps_year'), "
                "'| 股息率', d.get('div_yield'), '% | 连续', d.get('div_years'), '年'); "
                "print(d.get('div_by_year'))"], cwd=str(ROOT))

print("\n下一步：git add . && git commit -m \"v9: 分红数据源换新浪（含特别分派）\" && git push")