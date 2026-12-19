# -*- coding: utf-8 -*-
"""探测 06A/06B 关键 DOM：档位 select、依据引用、触发条件行、对账弹窗、铃铛。用后即删。"""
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
        page.wait_for_timeout(2500)
        page.locator('button:has-text("记一笔")').first.click()
        page.wait_for_timeout(1500)
        cnt = page.locator(':text("研究档位")').count()
        print('研究档位 text count:', cnt)
        if cnt:
            anc = page.locator(':text("研究档位")').first.evaluate("e => { let x = e; for (let i=0;i<4;i++) { if (x.parentElement) x = x.parentElement; } return x.className; }")
            print('研究档位 ancestor class:', anc)
        else:
            labels = page.locator("label, .el-form-item__label")
            for i in range(labels.count()):
                t = labels.nth(i).inner_text().strip()
                if t:
                    print("  label[%d]: %r" % (i, t[:20]))

        # 1. 档位 el-select 结构
        sel = page.locator('.el-select').first
        print("first select text:", sel.inner_text()[:40])
        sel.click()
        page.wait_for_timeout(900)
        opts = page.locator(".el-select-dropdown__item")
        print("popper options:", [opts.nth(i).inner_text().strip() for i in range(min(opts.count(), 6))])
        page.keyboard.press("Escape")  # 探测用，正式 YAML 不用
        page.wait_for_timeout(500)

        # 2. 展开判断结构 → 依据引用区
        page.locator('.el-collapse-item__header:has-text("判断结构")').first.click()
        page.wait_for_timeout(1000)
        add_metric = page.locator('button:has-text("+ 添加指标")')
        print("添加指标 btn:", add_metric.count())
        if add_metric.count():
            add_metric.first.click()
            page.wait_for_timeout(800)
            row_inputs = page.locator('textarea[placeholder^="一句话说明本次研究"] ~ * input, .basis-refs input, [class*=basis] input')
            print("basis ref inputs:", row_inputs.count())
            inputs3 = page.locator("input, textarea")
            for i in range(inputs3.count()):
                el = inputs3.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    ph = el.evaluate("e => e.placeholder || ''")
                    if ph:
                        print("  vis ph:", ph[:60])
                except Exception:
                    pass
        page.screenshot(path=OUT + "/probe-journal-6.png")

        # 3. 触发条件 +添加
        add_btn = page.locator('button:has-text("+ 添加")')
        print('+添加 btn count:', add_btn.count())
        if add_btn.count() >= 1:
            add_btn.last.click()
            page.wait_for_timeout(900)
            page.screenshot(path=OUT + "/probe-journal-7.png")
            sels = page.locator(".el-select")
            print("select count:", sels.count())
            for i in range(sels.count()):
                try:
                    if sels.nth(i).is_visible():
                        print("  sel[%d] text=%r" % (i, sels.nth(i).inner_text()[:30]))
                except Exception:
                    pass

        # 4. 601601 对账复盘弹窗
        page.goto(BASE + "/stocks/601601", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        page.locator('.el-tabs__item:has-text("我的研究")').first.click()
        page.wait_for_timeout(2500)
        page.screenshot(path=OUT + "/probe-reconcile-1.png")
        rec = page.locator('button:has-text("对账复盘")')
        print("对账复盘 btn:", rec.count())
        if rec.count():
            rec.first.click()
            page.wait_for_timeout(2000)
            page.screenshot(path=OUT + "/probe-reconcile-2.png")
            dlg = page.locator(".el-dialog, .el-drawer")
            print("dlg count:", dlg.count())
            labels = page.locator(".el-dialog label, .el-drawer label")
            print("labels:", [labels.nth(i).inner_text().strip()[:14] for i in range(min(labels.count(), 14))])
            rbs = page.locator(".el-radio-button__inner, .el-radio__label")
            print("radio:", [rbs.nth(i).inner_text().strip()[:12] for i in range(min(rbs.count(), 12))])
            btns2 = page.locator(".el-dialog button, .el-drawer button")
            print("dlg buttons:", [btns2.nth(i).inner_text().strip()[:12] for i in range(min(btns2.count(), 12))])
            sels2 = page.locator(".el-dialog .el-select, .el-drawer .el-select")
            print("dlg selects:", sels2.count())
            for i in range(min(sels2.count(), 6)):
                print("  dsel[%d] text=%r" % (i, sels2.nth(i).inner_text()[:24]))

        # 5. 铃铛 DOM
        page.keyboard.press("Escape")
        page.goto(BASE + "/stocks/000876", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        bell = page.locator(".header-actions button, .el-badge button, header button")
        print("header buttons:", bell.count())
        for i in range(min(bell.count(), 6)):
            cls = bell.nth(i).evaluate("e => e.className")
            print("  [%d]" % i, cls[:80])
        page.screenshot(path=OUT + "/probe-bell.png")

        browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
