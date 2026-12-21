import json, re, os, sys, time
from datetime import datetime, timezone, timedelta
import requests

BJ = timezone(timedelta(hours=8))
HIST = "history.json"
DATA = "data.json"

def now_bj():
    return datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")

def fetch_snapshot():
    """抓 teld.cn 首页累计值，带重试；抓不到返回 None"""
    url = "https://www.teld.cn/"
    headers = {"User-Agent": "Mozilla/5.0"}
    for i in range(3):
        try:
            r = requests.get(url, headers=headers, timeout=25)
            r.raise_for_status()
            html = r.text
            # 按你原表口径提取：累计总充电量 / 运营终端数 / 覆盖城市 / 碳减排 / 节油量
            nums = [int(x.replace(",", "")) for x in re.findall(r">\s*([\d,]{6,})\s*<", html)]
            if len(nums) >= 5:
                return {
                    "采集时间": now_bj(),
                    "累计总充电量": nums[0],
                    "运营终端数": nums[1],
                    "覆盖城市": nums[2],
                    "累计碳减排": nums[3],
                    "累计节油量": nums[4],
                }
        except Exception as e:
            print(f"[retry {i+1}] {e}", file=sys.stderr)
            time.sleep(5)
    return None

def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default

def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)

def main():
    snaps = load(HIST, [])
    new = fetch_snapshot()

    if not new:
        print("抓取失败，保留原数据不追加")
        return 0   # 正常退出，不写脏数据

    # 去重：累计值未变则视为无效快照
    if snaps and new["累计总充电量"] == snaps[-1]["累计总充电量"]:
        print("累计值未变化，跳过")
        return 0

    # 本小时增量 = 本次累计 - 上次累计
    if snaps:
        new["本小时充电量"] = new["累计总充电量"] - snaps[-1]["累计总充电量"]
    else:
        new["本小时充电量"] = None   # 首次仅建基线

    snaps.append(new)
    save(HIST, snaps)

    # ---- 汇总（与你原表口径一致）----
    def agg(keyfn):
        d = {}
        for i in range(1, len(snaps)):
            v = snaps[i].get("本小时充电量") or 0
            k = keyfn(datetime.strptime(snaps[i]["采集时间"], "%Y-%m-%d %H:%M:%S"))
            d[k] = d.get(k, 0) + v
        return d

    by_day  = agg(lambda t: t.strftime("%Y-%m-%d"))
    by_week = agg(lambda t: (t - timedelta(days=t.weekday())).strftime("%Y-%m-%d"))
    by_mon  = agg(lambda t: t.strftime("%Y-%m"))

    term = new["运营终端数"]
    payload = {
        "最后采集时间": new["采集时间"],
        "概览": {
            "累计总充电量": new["累计总充电量"],
            "运营终端数": term,
            "覆盖城市": new["覆盖城市"],
            "累计碳减排": new["累计碳减排"],
            "累计节油量": new["累计节油量"],
        },
        "快照": snaps,
        "日": [{"日期": k, "日充电量": v, "日均单桩": round(v/term, 2)} for k, v in sorted(by_day.items())],
        "周": [{"周起始日": k, "周充电量": v, "日均单桩": round(v/term, 2)} for k, v in sorted(by_week.items())],
        "月": [{"月份": k, "月充电量": v, "日均单桩": round(v/term, 2)} for k, v in sorted(by_mon.items())],
    }
    save(DATA, payload)
    print(f"OK 采集={new['采集时间']} 增量={new['本小时充电量']}")
    return 0

if __name__ == "__main__":
    sys.exit(main())