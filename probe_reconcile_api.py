# -*- coding: utf-8 -*-
"""对账 API 真实错误探测。用后即删。"""
import json
import requests

BASE = "http://127.0.0.1:4756"
s = requests.Session()
r = s.post(BASE + "/api/auth/login", json={"username": "admin", "password": "admin123"}, timeout=10)
print("login:", r.status_code, str(r.json())[:120] if r.headers.get("content-type","").startswith("application/json") else r.text[:120])
tok = r.json().get("data", {}).get("access_token", "")
s.headers["Authorization"] = "Bearer " + tok

r = s.get(BASE + "/api/pro/research-journal", params={"stock_code": "601601"}, timeout=10)
print("list:", r.status_code)
items = r.json().get("data", {}).get("items", [])
print("count:", len(items))
if not items:
    raise SystemExit
eid = items[0]["id"]
print("entry:", eid, items[0].get("judgment_type"), items[0].get("thesis", "")[:30])

r = s.post(BASE + f"/api/pro/research-journal/{eid}/reconcile", json={}, timeout=15)
print("reconcile:", r.status_code, r.text[:400])

r = s.get(BASE + f"/api/pro/research-journal/{eid}/reviews", timeout=10)
print("reviews:", r.status_code, r.text[:300])
