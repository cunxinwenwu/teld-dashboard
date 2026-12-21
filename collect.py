# -*- coding: utf-8 -*-
"""特来电采集 - GitHub Actions 版（Playwright 替代 agent-browser.cmd）"""
import json, os
from datetime import datetime, timedelta
from playwright.sync_api import sync_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(BASE, "history.json")
DATA = os.path.join(BASE, "data.json")
URL = "https://www.teld.cn/"

JS_CAPTURE = r"""
() => {
  const body = document.body ? document.body.innerText : '';
  // 策略1：原 .one-info 结构（本地有效时优先）
  const out = {};
  const blocks = [...document.querySelectorAll('.one-info')];
  const map = [['总充电量','charge'],['运营终端','terminal'],['覆盖城市','city'],['碳减排','carbon'],['节油量','oil']];
  blocks.forEach(x => {
    const t = x.innerText || '';
    const mid = x.querySelector('.middle');
    const m = mid ? (mid.innerText.match(/[0-9,]+/)||[]) : [];
    const val = m.length ? Number(m[0].replace(/,/g,'')) : null;
    map.forEach(([kw,k])=>{ if(t.includes(kw)) out[k]=val; });
  });
  // 策略2：全页文本，返回数字+上下文，交给Python按量级/关键词判定
  const nums = (body.match(/\d[\d,]{3,}/g)||[]).slice(0,60);
  return JSON.stringify({structured: out, bodyNums: nums, bodyLen: body.length, bodyHead: body.slice(0,800)});
}
"""

def fetch_snapshot(retries=3):
    import re
    last = None
    for i in range(retries):
        try:
            with sync_playwright() as p:
                b = p.chromium.launch(
                    headless=True,
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-gpu"]
                )
                pg = b.new_page(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                    viewport={"width":1440,"height":900}
                )
                pg.goto(URL, wait_until="networkidle", timeout=60000)
                pg.wait_for_timeout(3000)
                raw = pg.evaluate(JS_CAPTURE)
                # 留证：截图+HTML，失败可下载看
                try:
                    pg.screenshot(path="debug.png", full_page=True)
                    open("debug.html","w",encoding="utf-8").write(pg.content())
                except Exception:
                    pass
                b.close()

            d = json.loads(raw) if isinstance(raw,str) else raw
            structured = d.get("structured", {})
            nums = [int(x.replace(",","")) for x in d.get("bodyNums", [])]
            print(f"DEBUG bodyLen={d.get('bodyLen')} structured={structured}")
            print(f"DEBUG bodyNums={nums[:30]}")
            print(f"DEBUG bodyHead={d.get('bodyHead','')[:400]}")

            # 优先用结构化结果
            charge = structured.get("charge")
            terminal = structured.get("terminal")
            city = structured.get("city")
            carbon = structured.get("carbon")
            oil = structured.get("oil")

            # 结构化缺失 → 按量级从全页数字里挑
            big   = [n for n in nums if n >= 1_0000_0000]        # 亿级→充电量
            mid   = [n for n in nums if 10_0000 <= n < 1_0000_0000]  # 十万~千万→终端
            small = [n for n in nums if 100 <= n < 10000]        # 百~千→城市
            if charge is None and big:   charge = max(big)
            if terminal is None and mid: terminal = max(mid)
            if city is None and small:   city = max(small)

            if charge is None:
                raise RuntimeError(f"仍拿不到charge: structured={structured} nums={nums[:30]}")

            return {
                "charge": charge,
                "terminal": terminal,
                "city": city,
                "carbon": carbon,
                "oil": oil,
                "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        except Exception as e:
            last = e
            print(f"[retry {i+1}] {type(e).__name__}: {e}")
    raise RuntimeError(f"采集失败（重试{retries}次）: {last}")

def load(p, d):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d

def save(p, o):
    json.dump(o, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def main():
    snaps = load(HIST, [])
    new = fetch_snapshot()

    # 去重：同一小时只留最新
    hour_key = new["captured_at"][:13]
    if snaps and snaps[-1]["captured_at"][:13] == hour_key:
        snaps[-1] = new
    else:
        # 本小时增量 = 本次累计 - 上次累计
        new["increment"] = (round(new["charge"] - snaps[-1]["charge"])
                            if snaps else None)
        snaps.append(new)
    save(HIST, snaps)

    # ---- 聚合（与你原表口径一致）----
    valid = [s for s in snaps if s.get("increment") is not None]
    def agg(fmt):
        d = {}
        for s in valid:
            dt = datetime.strptime(s["captured_at"], "%Y-%m-%d %H:%M:%S")
            k = fmt(dt)
            d[k] = d.get(k, 0) + s["increment"]
        return d
    term = new["terminal"] or 1
    day = agg(lambda t: t.strftime("%Y-%m-%d"))
    wk  = agg(lambda t: (t - timedelta(days=t.weekday())).strftime("%Y-%m-%d"))
    mo  = agg(lambda t: t.strftime("%Y-%m"))

    payload = {
        "最后采集时间": new["captured_at"],
        "概览": {"累计总充电量": new["charge"], "运营终端数": new["terminal"],
                "覆盖城市": new["city"], "累计碳减排": new["carbon"], "累计节油量": new["oil"]},
        "快照": snaps,
        "日": [{"日期":k,"日充电量":v,"日均单桩":round(v/term,2)} for k,v in sorted(day.items())],
        "周": [{"周起始日":k,"周充电量":v,"日均单桩":round(v/term,2)} for k,v in sorted(wk.items())],
        "月": [{"月份":k,"月充电量":v,"日均单桩":round(v/term,2)} for k,v in sorted(mo.items())],
    }
    save(DATA, payload)
    print(f"OK 采集={new['captured_at']} 增量={new.get('increment')} 快照数={len(snaps)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
