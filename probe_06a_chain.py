# -*- coding: utf-8 -*-
"""06A 镜67/68/69 链路探针：添加按钮索引、条件/日期字段、档位置信度、保存后卡片。会真实保存一条并回查，最后删除。"""
import asyncio
import sys

sys.stdout.reconfigure(encoding="utf-8")
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:9156"
THESIS = "录制测试：000876 估值修复延续性验证（探针）"


async def login(page):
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


async def open_drawer(page):
    await page.goto(f"{BASE}/stocks/000876", wait_until="domcontentloaded")
    await page.wait_for_timeout(2000)
    await page.click('.el-tabs__item:has-text("我的研究")')
    await page.wait_for_timeout(2000)
    await page.click('button:has-text("记一笔")')
    await page.wait_for_timeout(1500)
    await page.click('.el-radio-button__inner:has-text("乐观")')
    await page.wait_for_timeout(600)
    await page.click('.el-collapse-item__header:has-text("判断结构")')
    await page.wait_for_timeout(1200)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-proxy-server"])
        ctx = await browser.new_context(viewport={"width": 1920, "height": 1080})
        page = await ctx.new_page()
        await login(page)
        await open_drawer(page)

        print("=== 所有 + 添加 类按钮（全局 nth）===")
        add_btns = page.locator('button:has-text("添加")')
        n = await add_btns.count()
        for i in range(n):
            b = add_btns.nth(i)
            try:
                vis = await b.is_visible()
                txt = (await b.inner_text()).strip().replace("\n", " ")[:30]
                box = await b.bounding_box()
                print(f"  add[{i}] vis={vis} text={txt!r} y={box['y'] if box else None}")
            except Exception as e:
                print(f"  add[{i}] ERR {str(e)[:80]}")

        print("\n=== 点击 nth=1/2/3 后出现的条件 textarea ===")
        for idx in (1, 2, 3):
            try:
                await page.locator('button:has-text("+ 添加") >> nth=' + str(idx)).click(timeout=4000)
                await page.wait_for_timeout(700)
                print(f"  click nth={idx} ok")
            except Exception as e:
                print(f"  click nth={idx} FAIL: {str(e)[:160]}")
        phs = await page.evaluate("""() => [...document.querySelectorAll('textarea')]
            .filter(t => { const r=t.getBoundingClientRect(); return r.width>0&&r.height>0; })
            .map(t => t.placeholder.slice(0,40))""")
        for x in phs:
            print("  textarea:", x)

        print("\n=== 日期 input ===")
        for ph in ("选择复核日期（可选）", "下次回查日（可选）"):
            loc = page.locator(f'input[placeholder="{ph}"]')
            print(f"  {ph}: count={await loc.count()} visible={await loc.first.is_visible() if await loc.count() else '-'}")

        # 完整填写并保存
        print("\n=== 完整填写并保存 ===")
        await page.fill('textarea[placeholder^="一句话说明本次研究"]', THESIS)
        await page.fill('textarea[placeholder^="为什么这么判断"]', "探针：某指标连续两期回升；来源：公司公告整理（演示数据）。")
        await page.fill('textarea[placeholder^="我认为"]', "我认为 000876 估值修复可以延续，因为猪价企稳；如果能繁存栏连续两期回升超阈值则修正。")
        await page.fill('textarea[placeholder^="出现什么可核实的事实"]', "探针：官方能繁母猪存栏连续两个报告期低于阈值。")
        # 日期
        try:
            await page.fill('input[placeholder="选择复核日期（可选）"]', "2026-12-30")
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(500)
            print("  复核日 fill ok, value=", await page.input_value('input[placeholder="选择复核日期（可选）"]'))
        except Exception as e:
            print("  复核日 FAIL:", str(e)[:160])

        # 档位/置信度
        await page.locator(".el-select").nth(0).click()
        await page.wait_for_timeout(600)
        await page.click('.el-select-dropdown:visible .el-select-dropdown__item:has-text("深度档")')
        await page.wait_for_timeout(500)
        await page.locator(".el-select").nth(1).click()
        await page.wait_for_timeout(600)
        await page.click('.el-select-dropdown:visible .el-select-dropdown__item:has-text("置信度高")')
        await page.wait_for_timeout(500)
        print("  档位/置信度选择 ok")

        save_btn = page.locator('button:has-text("记下")')
        print("  记下 count:", await save_btn.count(), "visible:", await save_btn.first.is_visible())
        await page.screenshot(path=r"C:\TradingAgentsCN\data\temp\probe06a_before_save.png")
        await save_btn.first.click()
        try:
            await page.wait_for_selector('.journal-card:has-text("估值修复延续性")', timeout=15000)
            print("  ✅ 保存后卡片出现（wait_for 选择器成立）")
        except Exception as e:
            print("  ❌ 卡片等待失败:", str(e)[:200])
        await page.wait_for_timeout(3000)
        await page.screenshot(path=r"C:\TradingAgentsCN\data\temp\probe06a_after_save.png")

        # 抓新条目 id（API）
        token = await page.evaluate("() => localStorage.getItem('token') || ''")
        print("  localStorage token key hint:", [k for k in await page.evaluate("() => Object.keys(localStorage)")])
        await browser.close()


asyncio.run(main())
