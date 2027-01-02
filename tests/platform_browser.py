"""Official TV frontend against a disposable TV, with no live or model access.

Run python -B -m tests.platform_browser --serve for a local interactive check.
On CI the same page runs in the runner's headless Chromium with a clean profile.
"""
from __future__ import annotations

import argparse
from functools import partial
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from threading import Event, Thread

from tv_demo.television import desktop, server
from tv_demo.television.agent import LocalAgent
from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.session import TVEnvironment


class FixtureHandler(server.Handler):
    def do_GET(self):
        if self.path == "/check":
            return self._file(Path(__file__).with_name("platform_screen.html"))
        super().do_GET()

    def do_POST(self):
        if self.path not in ("/fixture", "/personal-fixture", "/artwork-fixture", "/result"):
            return super().do_POST()
        length = int(self.headers.get("Content-Length", 0))
        if not self._local_request() or not 0 < length <= 1024 * 1024:
            return self.send_error(400)
        payload = self.rfile.read(length)
        if self.path == "/fixture":
            folder = self.session.tv.catalog.directory
            (folder / "测试信号.webm").write_bytes(payload)
            (folder / "测试信号.json").write_text('{"seconds":2.16,"genre":"电影"}', encoding="utf-8")
            # Two cards ensure focus cannot pass by picking the only title.
            (folder / "测试信号 2.webm").write_bytes(payload)
            (folder / "测试信号 2.json").write_text('{"seconds":2.16,"genre":"电影"}', encoding="utf-8")
            (folder / "测试信号损坏.webm").write_bytes(b"invalid webm")
            for episode in ("第一季/第001集", "第一季/E02", "Season 2 - 归途/S02E01"):
                target = folder / "电视剧" / "连续信号" / episode
                target.parent.mkdir(parents=True, exist_ok=True)
                target.with_suffix(".webm").write_bytes(payload)
                target.with_suffix(".json").write_text('{"seconds":2.16}', encoding="utf-8")
            long_show = folder / "电视剧" / "长篇信号"
            long_show.mkdir(parents=True, exist_ok=True)
            for episode in range(100, 0, -1):
                (long_show / f"{episode}.webm").write_bytes(payload)
            return self._json({"ok": True})
        if self.path == "/personal-fixture":
            catalog = self.session.tv.catalog
            clip = (catalog.directory / "测试信号.webm").read_bytes()
            for root, names in (
                (catalog.directory, ("spring", "shanghai", "wild")),
                (catalog.personal_directory, ("电影/自用短片", "纪录片/自用自然",
                                              "动画片/自用动画/E01", "动画片/自用动画/E02")),
            ):
                for name in names:
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.with_suffix(".webm").write_bytes(clip)
                    target.with_suffix(".json").write_text('{"seconds":2.16}', encoding="utf-8")
            (catalog.directory / "shanghai.png").write_bytes(payload)
            titles = catalog.personal_directory / ".titles"
            titles.mkdir(exist_ok=True, parents=True)
            (titles / "spring.png").write_bytes(payload)
            return self._json({"ok": True})
        if self.path == "/artwork-fixture":
            catalog = self.session.tv.catalog
            for part in ("poster", "fanart", "clearlogo"):
                (catalog.personal_directory / f"纪录片/自用自然-{part}.png").write_bytes(payload)
                (catalog.personal_directory / f"动画片/自用动画/{part}.png").write_bytes(payload)
            return self._json({"ok": True})
        self.server.result = json.loads(payload)
        self._json({"ok": True})
        self.server.done.set()


def browser_path():
    for name in ("google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if mac.is_file():
        return str(mac)
    return desktop.app_browser()


def check(root, serve=False):
    tv = Television(Catalog(root / "节目", stations=STATIONS, personal_directory=root / "media_sensitive",
                            artwork_dir=root / "runtime/artwork"),
                    root / "设置.json")
    tv.wifi_enabled = False  # No TV station traffic, including muted previews.
    session = TVEnvironment(tv, LocalAgent(None))
    process = None
    with server.new_server(0, session) as http:
        http.RequestHandlerClass = partial(FixtureHandler, session=session)
        http.done = Event()
        url = f"http://127.0.0.1:{http.server_port}/check"
        Thread(target=http.serve_forever, daemon=True).start()
        try:
            if serve:
                print(url, flush=True)
            else:
                browser = browser_path()
                if not browser:
                    raise RuntimeError("No installed Chromium browser")
                print("Browser:", Path(browser).name, flush=True)
                # Windows may keep Chromium helper files locked for a moment
                # after the browser exits. Let the disposable runner reap them.
                profile = root / "profile"
                if os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true":
                    profile = Path(mkdtemp(prefix="tv-profile-", dir=os.environ["RUNNER_TEMP"]))
                process = subprocess.Popen([
                    browser, "--headless", "--no-first-run", "--no-default-browser-check",
                    "--disable-background-networking", "--disable-sync", "--mute-audio",
                    "--window-size=1280,720", "--user-data-dir=" + str(profile), url,
                ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not http.done.wait(180 if serve else 55):
                raise TimeoutError("Browser did not return a result")
            result = http.result
            print(desktop.target(), "·", " / ".join(result["checks"]), flush=True)
            if result["error"] or len(result["checks"]) != 106:
                raise AssertionError(result["error"] or "Incomplete UI check")
            if json.loads(tv.preferences.read_text(encoding="utf-8"))["volume"] != 37:
                raise AssertionError("Preference did not persist")
            print("SparkLabTV browser smoke passed.")
        finally:
            if process:
                server.stop_process(process)
            http.shutdown()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--serve", action="store_true")
    args = p.parse_args()
    with TemporaryDirectory(prefix="sparklabtv-browser-") as root:
        check(Path(root), args.serve)


if __name__ == "__main__":
    main()
