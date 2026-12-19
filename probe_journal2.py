# -*- coding: utf-8 -*-
"""探测记一笔完整表单（滚动到底+判断结构+触发条件）。用后即删。"""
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

        page.goto(BASE + "/stocks/000876", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        page.locator('.el-tabs__item:has-text("我的研究")').first.click()
        page.wait_for_timeout(3000)

        page.locator('button:has-text("记一笔")').first.click()
        page.wait_for_timeout(2000)
        # 选乐观
        page.locator('.el-radio-button__inner:has-text("乐观")').first.click()
        page.wait_for_timeout(500)
        page.locator('textarea[placeholder^="为什么这么判断"]').first.fill("能繁母猪产能连续 3 个月去化，官方口径 2026-10 为 4039 万头。")
        page.wait_for_timeout(300)
        page.locator('textarea[placeholder^="我认为 X"]').first.fill("猪价 2027 年上半年回到 18 元/kg 以上；若能繁母猪回升 2 个季度则我错了。")
        page.wait_for_timeout(500)
        page.screenshot(path=OUT + "/probe-journal-3.png", full_page=False)
        # 滚到面板底部
        page.locator('textarea[placeholder^="我认为 X"]').first.evaluate("e => e.scrollIntoView({block:'center'})")
        page.wait_for_timeout(500)
        page.screenshot(path=OUT + "/probe-journal-4.png")
        # 页面级控件清单
        inputs = page.locator("input, textarea")
        n = inputs.count()
        print("page form controls:", n)
        for i in range(n):
            el = inputs.nth(i)
            try:
                vis = el.is_visible()
            except Exception:
                vis = False
            if not vis:
                continue
            ph = el.evaluate("e => e.placeholder || e.getAttribute('placeholder') || ''")
            tag = el.evaluate("e => e.tagName")
            print("  [%d] %s ph=%r" % (i, tag, ph[:70]))
        heads = page.locator(".el-collapse-item__header")
        print("collapse:", [heads.nth(i).inner_text() for i in range(heads.count())])
        # 展开判断结构
        page.locator('.el-collapse-item__header:has-text("判断结构")').first.click()
        page.wait_for_timeout(1200)
        page.locator('textarea[placeholder^="我认为 X"]').first.evaluate("e => e.scrollIntoView({block:'center'})")
        page.wait_for_timeout(400)
        page.screenshot(path=OUT + "/probe-journal-5.png")
        inputs2 = page.locator("input, textarea")
        n2 = inputs2.count()
        print("after expand controls visible:")
        for i in range(n2):
            el = inputs2.nth(i)
            try:
                vis = el.is_visible()
            except Exception:
                vis = False
            if not vis:
                continue
            ph = el.evaluate("e => e.placeholder || e.getAttribute('placeholder') || ''")
            tag = el.evaluate("e => e.tagName")
            print("  [%d] %s ph=%r" % (i, tag, ph[:70]))
        # 全部可见按钮
        btns = page.locator("button")
        seen = []
        for i in range(btns.count()):
            try:
                if not btns.nth(i).is_visible():
                    continue
                t = btns.nth(i).inner_text().strip()
                if t and t not in seen:
                    seen.append(t)
            except Exception:
                pass
        print("visible buttons:", seen)
        browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
