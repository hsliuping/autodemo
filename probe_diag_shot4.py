"""诊断镜 4：切 tab 后 2 秒点记一笔，dump 论题可见性。"""
import asyncio, sys
sys.stdout.reconfigure(encoding='utf-8')
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:9156"

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-proxy-server"])
        ctx = await browser.new_context(viewport={"width": 1920, "height": 1080})
        page = await ctx.new_page()
        # 登录
        await page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        await page.wait_for_selector(".login-card", timeout=30000)
        await page.fill('input[placeholder="请输入用户名"]', "admin")
        await page.fill('input[placeholder="请输入密码"]', "admin123")
        await page.click('.agreement-check .el-checkbox')
        await page.click('.login-card button:has-text("登录")')
        await page.wait_for_selector(".version-badge", timeout=30000)
        print("login ok")
        # 复现镜 4 序列
        await page.goto(f"{BASE}/stocks/000876", wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)
        await page.click('.el-tabs__item:has-text("我的研究")')
        await page.wait_for_timeout(2000)
        # 记一笔按钮状态
        btn = page.locator('button:has-text("记一笔")').first
        print("记一笔 count:", await page.locator('button:has-text("记一笔")').count())
        try:
            await btn.click(timeout=8000)
            print("click 记一笔 ok")
        except Exception as e:
            print("click 记一笔 FAIL:", str(e)[:200])
            await page.screenshot(path="probe_diag_1.png")
            await browser.close(); return
        await page.wait_for_timeout(2500)
        await page.screenshot(path="probe_diag_2.png", full_page=False)
        # 论题可见性
        ta = page.locator('textarea[placeholder^="一句话说明本次研究"]').first
        print("论题 count:", await ta.count())
        if await ta.count():
            vis = await ta.is_visible()
            box = await ta.bounding_box()
            print("论题 visible:", vis, "box:", box)
            # 检查祖先链 display
            info = await page.evaluate("""() => {
                const ta = document.querySelector('textarea[placeholder^="一句话说明本次研究"]');
                if (!ta) return 'none';
                let el = ta; const chain = [];
                while (el && chain.length < 12) {
                    const cs = getComputedStyle(el);
                    chain.push(`${el.tagName}.${(el.className||'').toString().slice(0,40)} disp=${cs.display} vis=${cs.visibility} h=${el.getBoundingClientRect().height|0}`);
                    el = el.parentElement;
                }
                return chain;
            }""")
            print("祖先链:")
            for line in info: print("  ", line)
        # drawer 状态
        dw = await page.evaluate("""() => {
            const drawers = [...document.querySelectorAll('.el-drawer, .el-overlay')];
            return drawers.map(d => `${d.className.slice(0,60)} disp=${getComputedStyle(d).display} vis=${getComputedStyle(d).visibility}`);
        }""")
        for d in dw: print("drawer:", d)
        await page.wait_for_timeout(6000)
        await page.screenshot(path="probe_diag_3.png")
        await browser.close()

asyncio.run(main())
