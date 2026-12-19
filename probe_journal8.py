# -*- coding: utf-8 -*-
"""06B 镜 10-16 DOM 终探。用后即删。"""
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
    pg.wait_for_selector(".version-badge")
    # 1) dashboard: 铃铛 + 今日待办 + 一键去复盘
    pg.goto(BASE + "/dashboard", wait_until="domcontentloaded")
    pg.wait_for_timeout(3000)
    bell = pg.eval_on_selector_all(
        '.el-badge, [class*="bell"], [aria-label]',
        """els => els.filter(e => e.offsetParent !== null).slice(0, 8).map(e => ({
            tag: e.tagName, cls: (e.className||'').toString().slice(0,50),
            txt: (e.textContent||'').trim().slice(0,10),
            aria: e.getAttribute('aria-label') || ''
        }))"""
    )
    OUT.append(("bell", bell))
    todo = pg.eval_on_selector_all(
        'button',
        """els => els.filter(e => e.offsetParent !== null && /复盘|待办|去复核/.test(e.textContent)).map(e => (e.textContent||'').trim().slice(0,20))"""
    )
    OUT.append(("todo_buttons", todo))
    pg.screenshot(path="build_demo/probe-b1-dash.png")
    # 2) 601601 对账弹窗
    pg.goto(BASE + "/stocks/601601", wait_until="domcontentloaded")
    pg.wait_for_timeout(3000)
    pg.locator('.el-tabs__item:has-text("我的研究")').first.click()
    pg.wait_for_timeout(2000)
    # 对账复盘按钮
    rec = pg.locator('button:has-text("对账复盘")')
    OUT.append(("reconcile_buttons", rec.count()))
    rec.first.click()
    pg.wait_for_timeout(2500)
    dlg = pg.locator('.el-dialog:visible')
    OUT.append(("dialog_count", dlg.count()))
    labels = pg.eval_on_selector_all(
        '.el-dialog:visible .el-form-item__label, .el-dialog:visible .card-title, .el-dialog:visible h3, .el-dialog:visible .el-divider__text',
        """els => els.map(e => (e.textContent||'').trim().slice(0,24)).filter(t => t)"""
    )
    OUT.append(("dialog_labels", labels[:25]))
    radios = pg.eval_on_selector_all(
        '.el-dialog:visible .el-radio, .el-dialog:visible .el-radio-button, .el-dialog:visible .el-checkbox, .el-dialog:visible .el-select, .el-dialog:visible .el-switch',
        """els => els.filter(e => e.offsetParent !== null).map(e => ({
            cls: (e.className||'').toString().slice(0,40),
            txt: (e.textContent||'').trim().slice(0,22)
        }))"""
    )
    OUT.append(("dialog_controls", radios[:30]))
    tas = pg.eval_on_selector_all(
        '.el-dialog:visible textarea',
        """els => els.map(e => ({ph: e.placeholder || '', vis: e.offsetParent !== null}))"""
    )
    OUT.append(("dialog_textareas", tas))
    btns = pg.eval_on_selector_all(
        '.el-dialog:visible button',
        """els => els.filter(e => e.offsetParent !== null).map(e => (e.textContent||'').trim().slice(0,14)).filter(t => t)"""
    )
    OUT.append(("dialog_buttons", btns))
    pg.screenshot(path="build_demo/probe-b2-dialog.png")
    b.close()

print(json.dumps(OUT, ensure_ascii=False, indent=1))
