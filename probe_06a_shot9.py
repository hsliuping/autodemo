# -*- coding: utf-8 -*-
"""06A 镜69 选择器探针：抓 4xx 请求 + dump 记一笔表单控件 + 验证档位/置信度下拉。不保存。"""
import asyncio
import sys

sys.stdout.reconfigure(encoding="utf-8")
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:9156"


async def main():
    failed = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-proxy-server"])
        ctx = await browser.new_context(viewport={"width": 1920, "height": 1080})
        page = await ctx.new_page()
        page.on("response", lambda r: failed.append((r.status, r.url)) if r.status >= 400 else None)

        await page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        await page.wait_for_selector(".login-card", timeout=30000)
        await page.fill('input[placeholder="请输入用户名"]', "admin")
        await page.fill('input[placeholder="请输入密码"]', "admin123")
        await page.click('.agreement-check .el-checkbox')
        await page.click('.login-card button:has-text("登录")')
        await page.wait_for_selector(".version-badge", timeout=30000)
        try:
            btn = page.locator(".el-dialog button:has-text('稍后再说')")
            if await btn.count():
                await btn.first.click(timeout=3000)
        except Exception:
            pass

        await page.goto(f"{BASE}/stocks/000876", wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)
        await page.click('.el-tabs__item:has-text("我的研究")')
        await page.wait_for_timeout(5000)
        print("=== 进 tab 后 4xx ===")
        for s, u in failed:
            print(s, u[:160])

        await page.click('button:has-text("记一笔")')
        await page.wait_for_timeout(2000)
        await page.click('.el-radio-button__inner:has-text("乐观")')
        await page.wait_for_timeout(800)
        await page.click('.el-collapse-item__header:has-text("判断结构")')
        await page.wait_for_timeout(1500)

        print("\n=== 可见输入控件 ===")
        ctrls = await page.evaluate("""() => {
            const out = [];
            const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
            document.querySelectorAll('.el-drawer textarea, .el-drawer input, .el-dialog textarea, .el-dialog input').forEach((el, i) => {
                if (vis(el)) out.push(`${el.tagName}[${i}] ph=${el.placeholder || ''} val=${(el.value||'').slice(0,20)}`);
            });
            return out;
        }""")
        for c in ctrls:
            print(" ", c)

        print("\n=== 可见 el-select 顺序 ===")
        sels = page.locator(".el-select:visible")
        n = await sels.count()
        print("visible select count:", n)
        for i in range(n):
            txt = (await sels.nth(i).inner_text()).strip().replace("\n", " ")[:50]
            print(f"  select[{i}] = {txt}")

        print("\n=== 可见按钮 ===")
        btns = await page.evaluate("""() => [...document.querySelectorAll('.el-drawer button, .el-dialog button')]
            .filter(b => { const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
            .map(b => b.innerText.trim().replace(/\\s+/g,' ').slice(0,30)).filter(Boolean)""")
        for b in btns:
            print("  btn:", b)

        # 验证档位下拉（按 YAML 的 nth=0 全局 .el-select 口径）
        print("\n=== 全局 .el-select nth 口径 ===")
        all_sel = page.locator(".el-select")
        total = await all_sel.count()
        print("all select count (含隐藏):", total)
        for i in range(min(total, 8)):
            el = all_sel.nth(i)
            try:
                vis = await el.is_visible()
                txt = (await el.inner_text()).strip().replace("\n", " ")[:40]
                print(f"  nth={i} visible={vis} text={txt}")
            except Exception as e:
                print(f"  nth={i} ERR {str(e)[:80]}")

        # 点开档位
        try:
            await page.locator(".el-select").nth(0).click(timeout=5000)
            await page.wait_for_timeout(800)
            items = page.locator(".el-select-dropdown:visible .el-select-dropdown__item")
            cnt = await items.count()
            print("\n下拉1 选项数:", cnt)
            for i in range(cnt):
                print("  opt:", (await items.nth(i).inner_text()).strip()[:30])
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(500)
        except Exception as e:
            print("下拉1 FAIL:", str(e)[:200])

        print("\n=== 打开抽屉后新增 4xx ===")
        for s, u in failed:
            print(s, u[:160])

        await page.screenshot(path=r"C:\TradingAgentsCN\data\temp\probe06a_shot9.png", full_page=False)
        await browser.close()


asyncio.run(main())
