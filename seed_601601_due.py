# -*- coding: utf-8 -*-
"""video-06 造数：601601 到期研究日志（假设复核日=昨天）。用后即删。"""
import json
import sys

import requests

BASE = "http://127.0.0.1:4756"


def main():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"username": "admin", "password": "admin123"}, timeout=20)
    token = r.json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    payload = {
        "stock_code": "601601",
        "stock_name": "中国太保",
        "judgment": "optimistic",
        "thesis": "中国太保 NBV 增速拐点验证：代理人队伍企稳叠加储蓄险需求回升",
        "basis": "录制测试：中国太保 2026 中报 NBV 同比转正，代理人规模环比企稳；储蓄型产品需求回暖支撑新单增长。数据日期 2026-08-30，来源公司中报。",
        "hypothesis": "我认为中国太保 NBV 将连续两个报告期保持正增长，因为代理人队伍企稳与储蓄险需求回升；若下一个报告期 NBV 增速再度转负，则原判断需要修正。",
        "hypothesis_due_date": "2026-12-18",
        "driver_layer": "value",
        "judgment_type": "value",
        "analysis_depth": "深度",
        "confidence": "medium",
        "invalidation_conditions": [],
        "trigger_conditions": [],
        "information_gaps": [],
    }
    r = s.post(f"{BASE}/api/pro/research-journal", json=payload, headers=h, timeout=20)
    print("create:", r.status_code)
    body = r.json()
    print(json.dumps(body, ensure_ascii=False)[:400])
    eid = (body.get("data") or {}).get("id") or (body.get("data") or {}).get("entry_id")
    print("entry_id:", eid)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
