"""Optional local browser acceptance. Uses only a temporary database."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import uvicorn
from playwright.sync_api import sync_playwright
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from portal import console


def check(folder):
    server=uvicorn.Server(uvicorn.Config(console(folder/"temp.db"),host="127.0.0.1",
                                       port=0,log_level="error"))
    thread=threading.Thread(target=server.run,daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.1)
        url="http://127.0.0.1:"+str(server.servers[0].sockets[0].getsockname()[1])
        with sync_playwright() as pw:
            import os
            b=pw.chromium.launch(channel="msedge" if os.name=="nt" else None)
            p=b.new_page()
            p.set_default_timeout(10000)
            errors=[]
            p.on("pageerror",lambda e: errors.append(str(e)))
            p.route("**/*",lambda r:r.continue_() if r.request.url.startswith(url+"/") else r.abort())

            p.goto(url)
            p.wait_for_selector("#devices [data-a=storage]")

            def click(a):
                p.locator(f'button[data-a="{a}"]:visible').first.click()
            click("new")
            p.fill("[name=title]","风雪夜")
            assert p.locator("#form [name]").count()==2
            p.fill("[name=description]","冬夜的列车")
            p.click("#form button.primary")
            click("import")
            p.wait_for_selector("dialog[open]")
            assert not p.locator('dialog [name=preset]').count()
            p.fill("[name=text]","第一章 雪落\n远处传来火车的声音。\n第二章 天明\n晨光。")
            click("plan")
            p.locator("#outline").filter(has_text="共 2 镜").wait_for()
            p.click("#form button.primary")
            p.wait_for_selector("#steps button.active")
            for step in (0,2,4,5):
                p.click(f'.station[data-id="{step}"]')
                click("config")
                key="rounds"
                p.fill(f'dialog [name="{key}"]',"12")
                with p.expect_response(lambda r:"/settings/" in r.url) as reply:
                    p.click("#form button.primary")
                assert reply.value.ok,reply.value.text()
                p.wait_for_selector("dialog",state="hidden")
                click("config")
                assert p.input_value(f'dialog [name="{key}"]')=="12"
                p.uncheck('dialog [name="limit_rounds"]')
                assert p.is_visible("#round-warning")
                p.click("#form button.primary")
                p.wait_for_selector("dialog",state="hidden")
                click("config")
                assert not p.is_checked('dialog [name="limit_rounds"]')
                click("close")
            p.click('.station[data-id="2"]')
            click("workflow")
            assert p.locator("dialog input[type=file]").count()==1
            assert not errors,errors
            b.close()
    finally:
        server.should_exit=True
        thread.join(timeout=5)


if __name__=="__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("browser checks passed")
