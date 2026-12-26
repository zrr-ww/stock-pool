# -*- coding: utf-8 -*-
"""apply_v5.py —— 修 3 处：
   1) 银行/保险/证券 豁免 负债率 硬伤
   2) 银行/保险/证券 豁免 现金流覆盖 软伤
   3) 毛利率 字段名兜底（销售毛利率 -> 主营业务利润率）
"""
from pathlib import Path
import subprocess, sys

ROOT = Path(__file__).resolve().parent

# ---- calc.py ----
cp = ROOT / "calc.py"
t = cp.read_text(encoding="utf-8")
n = 0

if 'is_bank = any(str(t) == "ind:银行" for t in (tag or []))' in t:
    t = t.replace('is_bank = any(str(t) == "ind:银行" for t in (tag or []))',
                  'is_fin = any(str(t) in ("ind:银行", "ind:保险", "ind:证券") for t in (tag or []))')
    n += 1

if "(not is_bank) and s[\"debt_ratio\"]" in t:
    t = t.replace("(not is_bank) and s[\"debt_ratio\"]", "(not is_fin) and s[\"debt_ratio\"]")
    n += 1

if 'if s["ocf_cover"] < soft_cfg.get("ocf_cover_min", 1.0):' in t:
    t = t.replace('if s["ocf_cover"] < soft_cfg.get("ocf_cover_min", 1.0):',
                  'if (not is_fin) and s["ocf_cover"] < soft_cfg.get("ocf_cover_min", 1.0):')
    n += 1

cp.write_text(t, encoding="utf-8")
print("calc.py 改了 %d 处" % n)

# ---- fetch.py（毛利率兜底）----
fp = ROOT / "fetch.py"
f = fp.read_text(encoding="utf-8")
old = 'out["gross_margin"] = _g("销售毛利率(%)")'
new = 'out["gross_margin"] = _g("销售毛利率(%)") or _g("主营业务利润率(%)")'
if old in f:
    f = f.replace(old, new)
    fp.write_text(f, encoding="utf-8")
    print("fetch.py 毛利率兜底 OK")
else:
    print("fetch.py 没找到毛利率那一行（跳过）")

print("\n=== 运行 calc.py ===")
subprocess.run([sys.executable, str(ROOT / "calc.py")], cwd=str(ROOT))
print("\n下一步： git add . && git commit -m \"v5: 金融股豁免 + 毛利率兜底\" && git push")