# -*- coding: utf-8 -*-
"""探测 06B DOM：601601 对账复盘弹窗 + 铃铛抽屉。用后即删。"""
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9156"
OUT = "D:/code/autodemo/build_demo"


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-proxy-server"])
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = ctx.new_page()

        def _route(route):
            if "127.0.0.1" in route.request.url:
                route.continue_()
            else:
                route.abort()

        page.route("**/*", _route)

        page.goto(BASE + "/login", wait_until="domcontentloaded")
        page.wait_for_selector(".login-card", timeout=20000)
        page.fill('input[placeholder="请输入用户名"]', "admin")
        page.fill('input[placeholder="请输入密码"]', "admin123")
        page.click(".agreement-check .el-checkbox")
        page.click('.login-card button:has-text("登录")')
        page.wait_for_timeout(2500)

        # 铃铛 DOM（先在 000876 页看 header）
        page.goto(BASE + "/stocks/000876", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        bells = page.locator("button")
        for i in range(bells.count()):
            try:
                if not bells.nth(i).is_visible():
                    continue
                cls = bells.nth(i).evaluate("e => e.className")
                if "bell" in cls.lower() or "badge" in cls.lower() or "notif" in cls.lower() or "header" in cls.lower():
                    print("bell cand [%d]:" % i, cls[:90])
            except Exception:
                pass
        page.screenshot(path=OUT + "/probe-bell.png", clip={"x": 1400, "y": 0, "width": 520, "height": 80})

        # 601601 对账复盘弹窗
        page.goto(BASE + "/stocks/601601", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        page.locator('.el-tabs__item:has-text("我的研究")').first.click()
        page.wait_for_timeout(3000)
        page.screenshot(path=OUT + "/probe-reconcile-1.png")
        rec = page.locator('button:has-text("对账复盘")')
        print("对账复盘 btn:", rec.count())
        if rec.count():
            rec.first.click()
            page.wait_for_timeout(2200)
            page.screenshot(path=OUT + "/probe-reconcile-2.png")
            labels = page.locator(".el-dialog label, .el-drawer label")
            print("labels:", [labels.nth(i).inner_text().strip()[:14] for i in range(min(labels.count(), 16))])
            rbs = page.locator(".el-radio-button__inner, .el-radio__label")
            print("radio:", [rbs.nth(i).inner_text().strip()[:14] for i in range(min(rbs.count(), 14))])
            btns2 = page.locator(".el-dialog button, .el-drawer button")
            print("dlg buttons:", [btns2.nth(i).inner_text().strip()[:14] for i in range(min(btns2.count(), 14))])
            sels2 = page.locator(".el-dialog .el-select, .el-drawer .el-select")
            print("dlg selects:", sels2.count())
            for i in range(min(sels2.count(), 6)):
                print("  dsel[%d] text=%r" % (i, sels2.nth(i).inner_text()[:22]))
            areas = page.locator(".el-dialog textarea, .el-drawer textarea")
            print("dlg textareas:", areas.count())
            for i in range(min(areas.count(), 6)):
                ph = areas.nth(i).evaluate("e => e.placeholder || ''")
                print("  ta[%d] ph=%r" % (i, ph[:40]))

        browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
