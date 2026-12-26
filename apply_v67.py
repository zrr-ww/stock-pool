# -*- coding: utf-8 -*-
"""apply_v67.py —— 一次做完：
   v6: ETF 参考价 + 三档买点 + 卖出/费率
   v7: 持仓 计划占比 / 当前占比 / 超低配 + 总资产与现金
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"

for p in (ROOT / "rules.json", ROOT / "calc.py", WEB / "index.html"):
    if p.exists():
        b = p.with_name(p.name + ".bak4")
        if not b.exists():
            shutil.copy2(p, b)

# ============ 1) rules.json ============
rp = ROOT / "rules.json"
R = json.loads(rp.read_text(encoding="utf-8"))
R["etf"] = {
    "display_only": True,
    "target_yield": 0.05,
    "targets": {
        "515080": {"target_yield": 0.05, "fee": 0.20},
        "513530": {"target_yield": 0.08, "fee": 0.60}
    }
}
R["total_assets"] = R.get("total_assets") or 31582
R["target_weights"] = R.get("target_weights") or {"515080": 40, "601229": 15, "000895": 15, "513530": 10}
rp.write_text(json.dumps(R, ensure_ascii=False, indent=2), encoding="utf-8")
print("rules.json OK（etf / total_assets / target_weights）")

# ============ 2) calc.py ============
cp = ROOT / "calc.py"
t = cp.read_text(encoding="utf-8")

OLD_ETF = '''    for code, d in RAW["etfs"].items():
        d = dict(d)
        if d.get("low") is not None:
            d["year_low"], d["year_high"] = d.pop("low"), d.pop("high")
        out["etfs"].append(d)'''

NEW_ETF = '''    ef = RULES.get("etf", {}) or {}
    for code, d in RAW["etfs"].items():
        d = dict(d)
        if d.get("low") is not None:
            d["year_low"], d["year_high"] = d.pop("low"), d.pop("high")
        cfg = (ef.get("targets", {}) or {}).get(code, {})
        ty = cfg.get("target_yield") or ef.get("target_yield", 0.05)
        dps = d.get("dps_year") or 0
        ref = round(dps / ty, 3) if dps else None
        d["ref_price"] = ref
        lowv, highv = d.get("year_low"), d.get("year_high")
        buys = []
        if lowv is not None and highv is not None and highv > lowv:
            for pct in (60, 40, 20):
                buys.append(round(lowv + (highv - lowv) * pct / 100.0, 3))
        d["buy_levels"] = buys
        notes = []
        if ref:
            notes.append("参考价 ¥%s（D%s ÷ %.0f%%）" % (ref, dps, ty * 100))
        if buys:
            notes.append("三档买点 %s（分位 60/40/20）" % " / ".join([str(x) for x in buys]))
        notes.append("卖出：每份 +8%；指数股息率 <4% 清仓")
        if cfg.get("fee") is not None:
            notes.append("费率 %s%%" % cfg["fee"])
        d["notes"] = notes
        out["etfs"].append(d)
'''

if "buy_levels" in t:
    print("calc.py ETF 段已改过，跳过")
elif OLD_ETF in t:
    t = t.replace(OLD_ETF, NEW_ETF)
    print("calc.py ETF 段 OK")
else:
    print("!! calc.py ETF 段找不到锚点")

ANCHOR = '    out["holdings"] = build_holdings(out["stocks"], out["etfs"])'
ADD = ANCHOR + '''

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
        out["cash"] = round(total - sum((h.get("mv") or 0) for h in out["holdings"]), 2)'''

if 'h["weight"]' in t:
    print("calc.py 占比段已改过，跳过")
elif ANCHOR in t:
    t = t.replace(ANCHOR, ADD, 1)
    print("calc.py 占比段 OK")
else:
    print("!! calc.py 占比段找不到锚点")

cp.write_text(t, encoding="utf-8")

# ============ 3) index.html ============
ip = WEB / "index.html"
h = ip.read_text(encoding="utf-8")

OLD_JS = '''function etfCard(e){
  return '<div class="card ok">' +
    '<div class="top"><div><span class="name">' + (e.name || "") + '</span><span class="code">' + e.code + '</span></div>' +
    '<div><span class="px">¥' + f(e.price) + '</span></div></div>' +
    '<div class="kv">' +
      tile("股息(当年)", f(e.div_yield) + "%", c3(e.div_yield, function(v){return v>=5;}, function(v){return v>=4.2;})) +
      tile("位置", f(e.position, 0) + "%", c3(e.position, function(v){return v<=40;}, function(v){return v<=60;})) +
      tile("规模(亿)", f((e.mktcap || 0) / 1e8, 0), "") +
      tile("涨跌", f(e.pct) + "%", "") +
    '</div>' + divBlock(e) + '</div>';
}'''

NEW_JS = '''function etfCard(e){
  var ns = (e.notes || []).map(function(n){ return '<div class="note">· ' + n + '</div>'; }).join("");
  var rc = (e.ref_price == null) ? "" : (e.price <= e.ref_price ? "ok" : "no");
  return '<div class="card ok">' +
    '<div class="top"><div><span class="name">' + (e.name || "") + '</span><span class="code">' + e.code + '</span></div>' +
    '<div><span class="px">¥' + f(e.price) + '</span></div></div>' +
    '<div class="kv">' +
      tile("股息(当年)", f(e.div_yield) + "%", c3(e.div_yield, function(v){return v>=5;}, function(v){return v>=4.2;})) +
      tile("位置", f(e.position, 0) + "%", c3(e.position, function(v){return v<=40;}, function(v){return v<=60;})) +
      tile("规模(亿)", f((e.mktcap || 0) / 1e8, 0), "") +
      tile("参考价", e.ref_price == null ? "—" : "¥" + f(e.ref_price, 3), rc) +
    '</div>' + ns + divBlock(e) + '</div>';
}'''

if "e.ref_price" in h:
    print("index.html etfCard 已改过，跳过")
elif OLD_JS in h:
    h = h.replace(OLD_JS, NEW_JS)
    print("index.html etfCard OK")
else:
    print("!! index.html etfCard 找不到锚点")

OLD_T = 'sec("◆ ETF 观察", "只展示 · 不打分", D.etfs || [], etfCard)'
NEW_T = 'sec("◆ ETF 观察", "股息率锚 · 三档买点", D.etfs || [], etfCard)'
if OLD_T in h:
    h = h.replace(OLD_T, NEW_T)
    print("index.html ETF 标题 OK")

A1 = """    '<div class="hmeta">建仓 ' + (h.start || "—") + ' · 已持有 ' + (h.days == null ? "—" : h.days + " 天") + '</div>' +"""
B1 = A1 + """
    (h.target == null ? "" :
      '<div class="hmeta">计划 ' + h.target + '% ｜ 当前 ' + f(h.weight, 1) + '%' +
      (h.weight_diff == null ? "" : '（' + (h.weight_diff > 0 ? '超配 +' : '低配 ') + f(h.weight_diff, 1) + '%）') + '</div>') +"""
if "计划 ' + h.target" in h:
    print("index.html 持仓卡已改过，跳过")
elif A1 in h:
    h = h.replace(A1, B1, 1)
    print("index.html 持仓卡 OK")
else:
    print("!! index.html 持仓卡找不到锚点")

A2 = """      '<div class="hmeta">今年已收 ¥' + f(rec, 2) + ' · 综合息率 ' + f(cmv ? ann / cmv * 100 : 0) + '%</div>' +"""
B2 = A2 + """
      (D.total_assets ? '<div class="hmeta">总资产 ¥' + f(D.total_assets, 0) + ' · 现金 ¥' + f(D.cash || 0, 0) + '（' + f((D.cash || 0) / D.total_assets * 100) + '%）</div>' : '') +"""
if "总资产 ¥" in h:
    print("index.html 汇总条已改过，跳过")
elif A2 in h:
    h = h.replace(A2, B2, 1)
    print("index.html 汇总条 OK")
else:
    print("!! index.html 汇总条找不到锚点")

ip.write_text(h, encoding="utf-8")

# ============ 4) 跑 calc ============
print("\n=== 运行 calc.py ===")
subprocess.run([sys.executable, str(ROOT / "calc.py")], cwd=str(ROOT))
print("\n下一步：git add . && git commit -m \"v6+v7: ETF参考价/三档 + 持仓占比\" && git push")