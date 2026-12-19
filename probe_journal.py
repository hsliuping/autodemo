# -*- coding: utf-8 -*-
"""探测个股详情页「我的研究」tab 记一笔表单结构。用后即删。"""
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9156"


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
        page.wait_for_selector(".login-card", timeout=15000)
        page.fill('input[placeholder="请输入用户名"]', "admin")
        page.fill('input[placeholder="请输入密码"]', "admin123")
        page.click(".agreement-check .el-checkbox")
        page.click('.login-card button:has-text("登录")')
        page.wait_for_timeout(2500)
        btn = page.locator(".el-dialog button", has_text="稍后再说")
        if btn.count() > 0:
            btn.first.click()
            page.wait_for_timeout(400)

        page.goto(BASE + "/stocks/000876", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        tab = page.locator('.el-tabs__item:has-text("我的研究")')
        print("mine tab count:", tab.count())
        if tab.count():
            tab.first.click()
            page.wait_for_timeout(2500)
        page.screenshot(path="D:/code/autodemo/build_demo/probe-journal-1.png")
        panel = page.locator(".research-journal-panel, [class*=journal]")
        print("journal panel blocks:", panel.count())

        add_btn = page.locator('button:has-text("记一笔")')
        print("记一笔 count:", add_btn.count())
        if add_btn.count():
            add_btn.first.click()
            page.wait_for_timeout(1500)
            page.screenshot(path="D:/code/autodemo/build_demo/probe-journal-2.png")
            # 表单控件
            inputs = page.locator(".el-dialog input, .el-dialog textarea, .el-drawer input, .el-drawer textarea")
            n = inputs.count()
            print("form controls:", n)
            for i in range(min(n, 25)):
                el = inputs.nth(i)
                ph = el.evaluate("e => e.placeholder || e.getAttribute('placeholder') || ''")
                typ = el.evaluate("e => e.tagName + '|' + (e.type || '')")
                print("  [%d] %s ph=%r" % (i, typ, ph[:60]))
            # radio 按钮
            radios = page.locator('.el-radio-button__inner, .el-radio__label')
            print("radio labels:", [radios.nth(i).inner_text() for i in range(min(radios.count(), 8))])
            # collapse 头
            heads = page.locator(".el-collapse-item__header")
            print("collapse headers:", [heads.nth(i).inner_text() for i in range(heads.count())])
            # 按钮
            btns = page.locator(".el-dialog button, .el-drawer button")
            print("buttons:", [btns.nth(i).inner_text().strip() for i in range(min(btns.count(), 15))])

        browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
