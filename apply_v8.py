# -*- coding: utf-8 -*-
"""apply_v8.py —— 规则页换 v4 通用版 + 指标格子按 v4 上色"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
ip = WEB / "index.html"

b = ip.with_name("index.html.bak5")
if ip.exists() and not b.exists():
    shutil.copy2(ip, b)

h = ip.read_text(encoding="utf-8")

# ---------- 1) 整块替换 tab-rule ----------
NEW_RULE = '''<div class="tabbody" id="tab-rule" hidden>
  <div class="tip">规则 v4（通用版）· 阈值/参数在 <code>rules.json</code>，标签在 <code>tags.json</code>。</div>

  <h3>① 达标门槛（三条全中）</h3>
  <p><b>股息率 ≥ 4.5%</b>（当年已实施每股分红 ÷ 现价）</p>
  <p><b>连续分红 ≥ 5 年</b></p>
  <p><b>ROE ≥ 10%</b>（近 3 年平均）</p>

  <h3>② 一票否决（硬伤，自动）</h3>
  <p>净利单年 −10% 以上 ｜ 营收单年 −10% 以上 ｜ 负债率 &gt; 75%（银行/保险/证券豁免）</p>
  <p>手打标签 <code>veto:xxx</code>：ST、立案、审计非标、大额减持、高质押、强周期顶部</p>

  <h3>③ 软伤（可入选，但标注）</h3>
  <p>分红率 &gt; 70% 或 &lt; 30% ｜ 经营现金流覆盖 &lt; 1 倍（金融豁免）</p>

  <h3>④ 参考价（DDM）= D ÷ (R − g)</h3>
  <table>
    <tr><th>参数</th><th>取值</th></tr>
    <tr><td>R 要求年化回报</td><td>8%</td></tr>
    <tr><td>g 增长</td><td>3%；周期股 / 今年分红少于去年 → 0</td></tr>
    <tr><td>D 每股分红</td><td>今年已实施；今年次数 &lt; 去年 → 用去年全年</td></tr>
  </table>
  <p>现价 ≤ 参考价 → 可买；现价 &gt; 参考价 → 等（不再二次打折）</p>

  <h3>⑤ 指标格子底色</h3>
  <table>
    <tr><th>指标</th><th>绿（达标）</th><th>橙（差一点）</th><th>红（不达标）</th></tr>
    <tr><td>股息(当年)</td><td class="g">≥4.5%</td><td class="o">≥4.0%</td><td class="r">&lt;4.0%</td></tr>
    <tr><td>ROE3</td><td class="g">≥10%</td><td class="o">≥8%</td><td class="r">&lt;8%</td></tr>
    <tr><td>连分年</td><td class="g">≥5</td><td class="o">≥3</td><td class="r">&lt;3</td></tr>
    <tr><td>位置</td><td class="g">≤40%</td><td class="o">≤60%</td><td class="r">&gt;60%</td></tr>
  </table>
  <p>PB / PE / 换手 / 质量分 只显示、不上色（不是门槛）</p>

  <h3>⑥ 左边条 / 标签</h3>
  <p>绿「入池」= 三条全中 ｜ 橙「差 1 项」｜ 灰「未达标」；有硬伤 → 直接未达标</p>

  <h3>⑦ 星级</h3>
  <p><b>★★★</b> 达标 + 位置≤40% + 到价</p>
  <p><b>★★</b> 达标 +（位置≤40% 或 到价）</p>
  <p><b>★</b> 达标 ｜ <b>☆</b> 未达标</p>

  <h3>⑧ ETF</h3>
  <p>参考价 = D ÷ 目标股息率（A股红利 5% ｜ 港股通 8%）</p>
  <p>三档买点 = 250 日区间 60% / 40% / 20% 分位</p>
  <p>卖出：每份 +8%；跟踪指数股息率 &lt; 4% 清仓</p>

  <h3>⑨ 仓位 / 资金</h3>
  <p>目标：主力红利 ETF 40% ｜ 红利个股 15%×2 ｜ 港股通 ETF 10% ｜ 成长 ETF 10% ｜ 现金 10%</p>
  <p>每月追加 4000；现金 ≥10%；总回撤 −30% 停加仓；年度再平衡（偏离 &gt;5pp）</p>

  <h3>⑩ 口径</h3>
  <p>股息率 = 当年已实施 ÷ 现价（不是 TTM）｜ 位置 = 250 日 ｜ ROE = 近 3 年均</p>
  <p>持仓「年度分红测算」= 去年全年 × 股数</p>
</div>

'''

i = h.find('<div class="tabbody" id="tab-rule" hidden>')
j = h.find('<div class="tabbody" id="tab-pool" hidden>')
if "规则 v4" in h:
    print("规则页已经换过了，跳过")
elif i > 0 and j > i:
    h = h[:i] + NEW_RULE + h[j:]
    print("规则页 OK")
else:
    print("!! 找不到 tab-rule 区块")

# ---------- 2) 卡片指标格子按 v4 上色 ----------
OLD_TILES = '''      tile("PB", f(s.pb), c3(s.pb, function(v){return v<=1;}, function(v){return v<=1.2;})) +
      tile("PE", f(s.pe), c3(s.pe, function(v){return v<=15;}, function(v){return v<=18;})) +
      tile("股息(当年)", f(s.div_yield) + "%", c3(s.div_yield, function(v){return v>=5;}, function(v){return v>=4.2;})) +
      tile("ROE3", f(s.roe3, 1) + "%", c3(s.roe3, function(v){return v>=12;}, function(v){return v>=10;})) +
      tile("位置", f(s.position, 0) + "%", c3(s.position, function(v){return v<=40;}, function(v){return v<=60;})) +
      tile("换手", f(s.turnover) + "%", c3(s.turnover, function(v){return v<=1;}, function(v){return v<=1.5;})) +
      tile("连分年", s.div_years == null ? "—" : s.div_years, c3(s.div_years, function(v){return v>=5;}, function(v){return v>=3;})) +
      tile("质量分", f(s.score, 0), c3(s.score, function(v){return v>=60;}, function(v){return v>=50;})) +'''

NEW_TILES = '''      tile("PB", f(s.pb), "") +
      tile("PE", f(s.pe), "") +
      tile("股息(当年)", f(s.div_yield) + "%", c3(s.div_yield, function(v){return v>=4.5;}, function(v){return v>=4.0;})) +
      tile("ROE3", f(s.roe3, 1) + "%", c3(s.roe3, function(v){return v>=10;}, function(v){return v>=8;})) +
      tile("位置", f(s.position, 0) + "%", c3(s.position, function(v){return v<=40;}, function(v){return v<=60;})) +
      tile("换手", f(s.turnover) + "%", "") +
      tile("连分年", s.div_years == null ? "—" : s.div_years, c3(s.div_years, function(v){return v>=5;}, function(v){return v>=3;})) +
      tile("质量分", f(s.score, 0), "") +'''

if "v>=4.5" in h:
    print("指标格子已经改过，跳过")
elif OLD_TILES in h:
    h = h.replace(OLD_TILES, NEW_TILES, 1)
    print("指标格子 OK")
else:
    print("!! 指标格子锚点没找到")

ip.write_text(h, encoding="utf-8")

print("\n下一步：git add . && git commit -m \"v8: 规则页换 v4 通用版\" && git push")