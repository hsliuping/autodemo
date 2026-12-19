# -*- coding: utf-8 -*-
"""06A 镜 7/8/9 DOM 终探。用后即删。"""
import json
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9156"
OUT = []

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1600, "height": 900})
    pg.goto(BASE + "/login", wait_until="domcontentloaded")
    pg.wait_for_selector(".login-card")
    pg.fill('input[placeholder="请输入用户名"]', "admin")
    pg.fill('input[placeholder="请输入密码"]', "admin123")
    pg.click('.agreement-check .el-checkbox')
    pg.click('.login-card button:has-text("登录")')
    pg.wait_for_timeout(3000)
    pg.goto(BASE + "/stocks/000876", wait_until="domcontentloaded")
    pg.wait_for_timeout(4000)
    # 切到我的研究 tab
    tab = pg.locator('.el-tabs__item:has-text("我的研究")')
    if tab.count() == 0:
        tab = pg.locator('[role="tab"]:has-text("我的研究")')
    tab.first.click()
    pg.wait_for_timeout(2000)
    # 点记一笔
    pg.locator('button:has-text("记一笔")').first.click()
    pg.wait_for_timeout(1500)
    # 展开判断结构
    pg.locator('.el-collapse-item__header:has-text("判断结构")').first.click()
    pg.wait_for_timeout(1200)
    # 点 4 个「+ 添加」
    adds = pg.locator('button:has-text("+ 添加")')
    n = adds.count()
    OUT.append(("add_buttons", n))
    for i in range(min(n, 4)):
        try:
            adds.nth(i).click()
            pg.wait_for_timeout(700)
        except Exception as e:
            OUT.append((f"add{i}_err", str(e)[:80]))
    # dump 新增行的字段
    fields = pg.eval_on_selector_all(
        'textarea, input[type="text"], input[placeholder]',
        """els => els.filter(e => e.offsetParent !== null).map(e => ({
            tag: e.tagName, ph: e.placeholder || '',
            cls: (e.className||'').slice(0,40),
            val: (e.value||'').slice(0,20)
        }))"""
    )
    OUT.append(("fields", fields))
    # check_mode / 核对方式 radio
    radios = pg.eval_on_selector_all(
        '.el-radio, .el-radio-button, .el-checkbox, .el-switch',
        """els => els.filter(e => e.offsetParent !== null).map(e => ({
            cls: (e.className||'').slice(0,50),
            txt: (e.textContent||'').trim().slice(0,20)
        }))"""
    )
    OUT.append(("radios", radios))
    # 下拉框（档位/置信度）
    sels = pg.locator('.el-select').count()
    OUT.append(("selects", sels))
    pg.screenshot(path="build_demo/probe-a1-form.png")
    # 档位下拉（第 0 个）
    try:
        pg.locator('.el-select').nth(0).click()
        pg.wait_for_timeout(900)
        opts = pg.eval_on_selector_all(
            '.el-select-dropdown__item',
            """els => els.filter(e => e.offsetParent !== null).map(e => (e.textContent||'').trim().slice(0,15))"""
        )
        OUT.append(("dropdown0_opts", opts))
        pg.screenshot(path="build_demo/probe-a2-dd0.png")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(400)
    except Exception as e:
        OUT.append(("dd0_err", str(e)[:100]))
    try:
        pg.locator('.el-select').nth(1).click()
        pg.wait_for_timeout(900)
        opts1 = pg.eval_on_selector_all(
            '.el-select-dropdown__item',
            """els => els.filter(e => e.offsetParent !== null).map(e => (e.textContent||'').trim().slice(0,15))"""
        )
        OUT.append(("dropdown1_opts", opts1))
        pg.screenshot(path="build_demo/probe-a3-dd1.png")
        pg.keyboard.press("Escape")
    except Exception as e:
        OUT.append(("dd1_err", str(e)[:100]))
    # 保存按钮
    btns = pg.eval_on_selector_all(
        'button', """els => els.filter(e => e.offsetParent !== null).map(e => (e.textContent||'').trim().slice(0,12)).filter(t => t)"""
    )
    OUT.append(("buttons", btns))
    pg.screenshot(path="build_demo/probe-a4-full.png")
    b.close()

print(json.dumps(OUT, ensure_ascii=False, indent=1))
