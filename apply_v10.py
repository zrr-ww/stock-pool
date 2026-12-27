# -*- coding: utf-8 -*-
"""apply_v10.py —— 新浪分红改用 BeautifulSoup 解析"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
fp = ROOT / "fetch.py"

b = fp.with_name("fetch.py.bak7")
if fp.exists() and not b.exists():
    shutil.copy2(fp, b)

t = fp.read_text(encoding="utf-8")

NEW = '''def _div_sina(code):
    """新浪 分红配股（含 中期 / 特别分派）→ [{"ex": Timestamp, "dps": 每股}]"""
    from bs4 import BeautifulSoup
    url = "http://vip.stock.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/%s.phtml" % code
    r = requests.get(url, headers=_UA, timeout=20)
    r.encoding = "gb18030"
    try:
        soup = BeautifulSoup(r.text, "lxml")
    except Exception:
        soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for tb in soup.find_all("table"):
        if "除权除息日" not in tb.get_text():
            continue
        for tr in tb.find_all("tr"):
            tds = [td.get_text(strip=True) for td in tr.find_all("td")]
            if len(tds) < 6:
                continue
            k = next((i for i, x in enumerate(tds) if "实施" in x), None)
            if k is None or k == 0 or k + 1 >= len(tds):
                continue
            v = num(tds[k - 1])
            ex = pd.to_datetime(tds[k + 1], errors="coerce")
            if pd.isna(ex) or not v or v <= 0:
                continue
            out.append({"ex": ex, "dps": round(v / 10.0, 4)})
    return out


'''

i = t.find("def _div_sina(code):")
j = t.find("def div_info(code, price):")
if "BeautifulSoup" in t:
    print("fetch.py 已经改过，跳过")
elif i > 0 and j > i:
    t = t[:i] + NEW + t[j:]
    fp.write_text(t, encoding="utf-8")
    print("fetch.py _div_sina OK")
else:
    print("!! fetch.py 找不到 _div_sina 锚点")

print("\n=== 试跑：云南白药 ===")
subprocess.run([sys.executable, "-c",
                "import fetch; d = fetch.div_info('000538', 58.54); "
                "print('次数', d.get('div_count_year'), '| 每股', d.get('dps_year'), "
                "'| 股息率', d.get('div_yield'), '% | 连续', d.get('div_years'), '年'); "
                "print(d.get('div_by_year'))"], cwd=str(ROOT))

print("\n下一步：git add . && git commit -m \"v10: 新浪分红用bs4解析\" && git push")