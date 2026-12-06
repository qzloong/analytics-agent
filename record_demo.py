"""录制演示 GIF：驱动 Edge 打开聊天页，提问，逐帧截图，交给 ffmpeg 合成 GIF。

这是 W8 收口的机械脚本，不进作品集核心叙事，但保留可复现。
"""

from pathlib import Path
import subprocess
import time

from playwright.sync_api import sync_playwright

BASE = Path(__file__).parent
FRAMES = BASE / "demo_frames"
OUT = BASE / "demo.gif"
QUESTION = "业务一组和业务二组2026年各月发布卡片数的变化趋势是什么？"


def main():
    FRAMES.mkdir(exist_ok=True)
    # 清理旧帧
    for f in FRAMES.glob("*.png"):
        f.unlink()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 820}, device_scale_factor=1)
        page.goto("http://127.0.0.1:8000/", timeout=20000)
        page.wait_for_selector("#question", timeout=10000)

        # 阶段1：空页面停留 1 秒（观众看清界面）
        page.screenshot(path=str(FRAMES / "f001.png"))
        page.screenshot(path=str(FRAMES / "f002.png"))

        # 阶段2：逐字输入问题，模拟真人打字
        qbox = page.locator("#question")
        qbox.click()
        typed = ""
        for i, ch in enumerate(QUESTION):
            typed += ch
            qbox.fill(typed)
            if i % 4 == 0:  # 每4字截一帧，避免帧数爆炸
                page.screenshot(path=str(FRAMES / f"f{3 + i // 4:03d}.png"))
        page.screenshot(path=str(FRAMES / "f020.png"))

        # 阶段3：点发送
        page.locator("#send").click()
        page.screenshot(path=str(FRAMES / "f021.png"))  # "正在检索..."思考态

        # 阶段4：等待回答出现（结论区块），轮询最多 60 秒
        page.wait_for_selector(".conclusion", timeout=60000)
        # 等图表渲染稳定
        page.wait_for_timeout(2000)
        # 滚到聊天区顶部：让结论+表格+图完整入镜（ask() 默认滚到底，会截不到结论）
        page.locator("#chat").evaluate("el => el.scrollTop = 0")
        page.wait_for_timeout(400)
        page.screenshot(path=str(FRAMES / "f022.png"))
        # 再往下滑一点，让图表主体居中
        page.locator("#chat").evaluate("el => el.scrollTop = 120")
        page.wait_for_timeout(400)
        page.screenshot(path=str(FRAMES / "f023.png"))
        page.screenshot(path=str(FRAMES / "f024.png"))
        browser.close()

    frames = sorted(FRAMES.glob("*.png"))
    print(f"截图完成：{len(frames)} 帧")

    # 用 ffmpeg 合成 GIF：每帧 0.5 秒，输入打字过程，输出调色板保证质量
    cmd = [
        "ffmpeg", "-y",
        "-framerate", "2",
        "-i", str(FRAMES / "f%03d.png"),
        "-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
        "-loop", "0",
        str(OUT),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"GIF 完成：{OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
