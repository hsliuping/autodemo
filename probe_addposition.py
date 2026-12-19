# -*- coding: utf-8 -*-
"""探测添加持仓弹窗提交流程：诊断 video-05 镜 52 失败原因。用后即删。"""
import json
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9156"
FF = "D:/code/autodemo/.venv/Lib/site-packages/ffmpeg/binaries/bin/ffmpeg.exe"

results = []


def log(msg):
    print(msg, flush=True)
    results.append(msg)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-proxy-server"])
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = ctx.new_page()

        # 阻断外链（fonts.googleapis.com DNS 污染会挂 DCL）
        def _route(route):
            if "127.0.0.1" in route.request.url:
                route.continue_()
            else:
                route.abort()

        page.route("**/*", _route)

        api_calls = []

        def on_response(resp):
            if "/api/portfolio/positions" in resp.url:
                try:
                    body = resp.text()[:500]
                except Exception:
                    body = "<no body>"
                api_calls.append((resp.status, resp.request.method, resp.url, body))

        page.on("response", on_response)

        # 登录
        page.goto(BASE + "/login", wait_until="domcontentloaded")
        page.wait_for_selector(".login-card", timeout=15000)
        page.fill('input[placeholder="请输入用户名"]', "admin")
        page.fill('input[placeholder="请输入密码"]', "admin123")
        page.click(".agreement-check .el-checkbox")
        page.click('.login-card button:has-text("登录")')
        page.wait_for_selector(".version-badge", timeout=15000)
        page.wait_for_timeout(2000)
        btn = page.locator(".el-dialog button", has_text="稍后再说")
        if btn.count() > 0:
            btn.first.click()
            page.wait_for_timeout(500)

        # 打开组合页
        page.goto(BASE + "/portfolio", wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        log("table count after portfolio: %d" % page.locator(".el-table").count())

        # 打开添加持仓弹窗
        page.click('button:has-text("添加持仓")')
        page.wait_for_selector(".el-dialog", timeout=10000)
        page.wait_for_timeout(1000)

        # 代码
        code_input = page.locator('input[placeholder="如: 600519、510300、AAPL"]')
        code_input.fill("600036")
        page.wait_for_timeout(2500)
        # 名称 input 值（股票名称字段）
        name_val = page.eval_on_selector(
            '.el-dialog .el-form-item:has-text("股票名称") input',
            "el => el.value",
        ) if page.locator('.el-dialog .el-form-item:has-text("股票名称") input').count() else "<none>"
        log("name auto-filled: %r" % name_val)

        # 数量 / 成本
        page.fill('.el-dialog .el-form-item:has-text("持仓数量") input', "1000")
        page.fill('.el-dialog .el-form-item:has-text("成本价") input', "42.00")
        page.wait_for_timeout(500)

        # 日期
        date_sel = 'input[placeholder="必填，用于校验成本价"]'
        page.fill(date_sel, "2026-12-01")
        page.wait_for_timeout(300)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1000)
        date_val = page.eval_on_selector(date_sel, "el => el.value")
        log("date input value after Enter: %r" % date_val)
        log("date panel visible: %s" % page.locator(".el-picker-panel:visible").count())

        # 点 header 关面板，再提交
        page.click(".el-dialog__header")
        page.wait_for_timeout(500)
        page.click('.el-dialog__footer button:has-text("添加")')
        page.wait_for_timeout(3000)

        log("dialog still open: %s" % page.locator(".el-dialog:visible").count())
        errs = page.locator(".el-form-item__error")
        for i in range(errs.count()):
            log("form error[%d]: %s" % (i, errs.nth(i).inner_text()))
        msg_errs = page.locator(".el-message--error")
        for i in range(msg_errs.count()):
            log("message error[%d]: %s" % (i, msg_errs.nth(i).inner_text()))
        msg_ok = page.locator(".el-message--success")
        for i in range(msg_ok.count()):
            log("message success[%d]: %s" % (i, msg_ok.nth(i).inner_text()))

        rows = page.locator(".el-table__row")
        log("table rows now: %d" % rows.count())
        for i in range(rows.count()):
            log("row[%d]: %s" % (i, rows.nth(i).inner_text().replace("\n", " | ")[:120]))

        shot = "D:/code/autodemo/build_demo/probe-addposition.png"
        page.screenshot(path=shot, full_page=False)
        log("screenshot: %s" % shot)

        for c in api_calls:
            log("API %s %s -> %s body=%s" % c)

        # 成功提交则删除该测试持仓（镜 2 build 会现场再添加一遍）
        for status, method, url, body in api_calls:
            if method == "POST" and status == 200:
                import re
                m = re.search(r'"id":"([a-f0-9]+)"', body)
                if m:
                    pid = m.group(1)
                    token = page.evaluate("localStorage.getItem('token') || localStorage.getItem('access_token') || ''")
                    del_resp = page.evaluate(
                        """async ([pid, token]) => {
                            const r = await fetch('/api/portfolio/positions/' + pid, {
                                method: 'DELETE',
                                headers: {'Authorization': 'Bearer ' + token}
                            });
                            return r.status + ' ' + (await r.text()).slice(0, 200);
                        }""",
                        [pid, token],
                    )
                    log("DELETE %s -> %s" % (pid, del_resp))
                break

        browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
