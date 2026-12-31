"""v1.1.9 回归测试：密码框单眼睛修复、自定义已保存账号下拉与保存账号按钮遮罩、界面动画与性能优化。"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import web_app  # noqa: E402

CSS = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")


def test_password_eye_single():
    assert HTML.count('id="togglePwd"') == 1
    assert 'aria-label="显示密码"' in HTML and 'aria-pressed="false"' in HTML
    # 隐藏 WebView2/Chromium 原生密码显示与清除按钮，只保留自定义眼睛
    assert re.search(r'input\[type="password"\]::-ms-reveal,\s*input\[type="password"\]::-ms-clear\s*\{\s*display:\s*none;', CSS)
    assert "::-webkit-credentials-auto-fill-button" in CSS and "::-webkit-strong-password-auto-fill-button" in CSS
    assert "隐藏密码" in JS and "显示密码" in JS and "aria-pressed" in JS
    assert "inp.focus();" in JS
    print("[PASS] 密码框：隐藏原生眼睛按钮，仅保留 1 个自定义按钮，并带 aria 状态与焦点保持")


def test_saved_account_dropdown_custom():
    # 不再使用原生 select，改为带不透明遮罩与阴影的自定义下拉
    assert 'id="savedAccountSelect"' not in HTML
    for key in ('id="savedAccountWrap"', 'id="savedAccountBtn"', 'id="savedAccountMenu"', 'aria-haspopup="listbox"'):
        assert key in HTML, key
    assert "chevron: '<path" in JS
    assert "function toggleSavedAccountsMenu" in JS and "function closeSavedAccountsMenu" in JS
    assert "savedAccountMenu" in JS and "select-option" in JS
    assert "wrap.contains(e.target)" in JS and "Escape" in JS and "ArrowDown" in JS
    # 下拉面板遮罩：使用 --menu-bg 不透明背景 + 阴影 + 层级
    assert "--menu-bg:" in CSS and "background: var(--menu-bg)" in CSS
    assert ".select-wrap.open .select-menu { display: flex; }" in CSS
    assert "z-index: 70" in CSS and "box-shadow: 0 20px 48px -16px" in CSS
    # 主题色方案：让其余原生 select / 滚动条跟随深色或浅色，不再白底白字
    assert "color-scheme: dark;" in CSS and "color-scheme: light;" in CSS
    assert "select.input option { background: var(--menu-bg); color: var(--text); }" in CSS
    print("[PASS] 已保存账号下拉：自定义列表替代原生 select，带不透明遮罩/阴影/键盘与外部点击关闭")


def test_save_account_button_has_backing():
    assert 'class="btn btn-outline btn-sm" id="saveAccountBtn"' in HTML
    block = CSS[CSS.index(".switch-row .btn {"):CSS.index(".switch-row .btn {") + 400]
    assert "background: var(--glass-2)" in block and "border: 1px solid var(--stroke)" in block and "box-shadow" in block
    print("[PASS] 保存账号按钮：改用带底色/描边/内高光的按钮样式，不再是无遮罩的纯文字")


def test_ui_animation_and_perf_optimizations():
    # 背景光斑不再使用高开销的大半径 filter blur，改为径向渐变
    assert "filter: blur(110px)" not in CSS
    assert "radial-gradient(circle at 50% 50%, var(--blob, var(--accent))" in CSS
    assert "body.anim-paused" in CSS
    # 窗口隐藏时暂停动画、跳过倒计时，恢复时刷新
    assert "document.body.classList.toggle('anim-paused'" in JS
    assert "if (document.hidden) return;" in JS
    assert "setInterval(tick, 500)" in JS and "setInterval(tick, 300)" not in JS
    assert "el._lastText === text" in JS
    assert "setInterval(() => { if (!document.hidden) loadDaemon(); }, 30000)" in JS
    # 毛玻璃层数与模糊半径已收敛（同一行可含 -webkit- 前缀，按声明行统计）
    assert sum(1 for line in CSS.splitlines() if "backdrop-filter: blur(" in line) <= 7
    assert "blur(26px)" not in CSS and "blur(30px)" not in CSS
    # 减少动态效果偏好下关闭装饰性动画
    assert ".blob, .status-dot.good, .pulse-ring { animation: none !important; }" in CSS
    # 输入框与保存账号等细节
    assert "font-variant-numeric: tabular-nums" in CSS
    assert "function renderSavedAccounts" in JS and "savedAccountsSig" in JS
    print("[PASS] 界面/动画/性能：光斑去模糊改渐变、毛玻璃收敛、隐藏暂停动画、tick 合并写入并降频、备份轮询降频")


def test_version_and_assets_consistency():
    assert web_app.APP_VERSION == "1.2.0"
    assert "v1.2.0" in HTML and "'1.2.0'" in JS
    from app import daemon
    assert daemon.VERSION == "1.2.0"
    print("[PASS] 版本号一致：web_app / daemon / 前端 均为 1.2.0")


if __name__ == "__main__":
    test_password_eye_single()
    test_saved_account_dropdown_custom()
    test_save_account_button_has_backing()
    test_ui_animation_and_perf_optimizations()
    test_version_and_assets_consistency()
    print("ALL V1.1.9 TESTS PASSED")
