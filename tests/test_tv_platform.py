"""Portable local-only smoke checks. No installed models, codecs or network sources required."""
from contextlib import contextmanager
from functools import partial
from http.client import HTTPConnection
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from tv_demo import PROJECT_ROOT
from tv_demo.television import desktop, server
from tv_demo.television.agent import LocalAgent, ModelUnavailable
from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.live_stream import stream_command
from tv_demo.television.session import TVEnvironment


@contextmanager
def serving(root, *, personal_import=None, **kw):
    library = Catalog(root / "片库 folder", stations=STATIONS, personal_directory=personal_import)
    session = TVEnvironment(Television(library, root / "用户配置.json"), LocalAgent(None))
    with server.new_server(0, session, **kw) as http:
        worker = threading.Thread(target=partial(http.serve_forever, poll_interval=.05), daemon=True)
        worker.start()
        try:
            yield http
        finally:
            http.shutdown()
            worker.join(2)


def request(http, path, data=None, *, method=None, headers=None):
    conn = HTTPConnection(server.HOST, http.server_port, timeout=4)
    try:
        payload = json.dumps(data).encode() if data is not None else None
        conn.request(method or ("POST" if payload else "GET"), path, payload,
                     {"Content-Type": "application/json", **(headers or {})})
        r = conn.getresponse()
        return r.status, r.headers, r.read()
    finally:
        conn.close()


class PortableTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="SparkLabTV-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "客厅 TV 数据"
        self.home.mkdir()

    def test_launcher_from_foreign_directory_and_non_ascii_path(self):
        paths = PROJECT_ROOT / "scripts"
        if os.name == "nt":
            launcher = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", "call", str(paths / "start-tv.cmd")]
        else:
            launcher = ["/bin/sh", str(paths / "start-tv.sh")]
        run = subprocess.run([*launcher, "--no-model", "--doctor", "--home", str(self.home)],
                             capture_output=True, cwd=self.home, timeout=20, encoding="utf-8", errors="replace")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(desktop.target(), run.stdout)
        self.assertIn(self.home.name, run.stdout)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_extracted_entry_with_isolated_python(self):
        # Simulate the embeddable runtime: no site, PYTHONPATH or current directory.
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(PROJECT_ROOT / "tv_demo/__main__.py"),
             "tv", "--doctor", "--no-model", "--home", str(self.home)],
            capture_output=True, cwd=self.home, timeout=20, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.home.name, result.stdout)
        self.assertIn(desktop.target(), result.stdout)

    def test_platform_engine_layout_and_legacy_compatibility(self):
        for system, arch, folder, suffix in (
                ("windows", "AMD64", "windows-x64", ".exe"),
                ("linux", "x86_64", "linux-x64", ""),
                ("linux", "aarch64", "linux-arm64", ""),
                ("macos", "arm64", "macos-arm64", "")):
            with self.subTest(system=system), patch.object(desktop, "system_name", return_value=system), \
                    patch("platform.machine", return_value=arch), patch("shutil.which", return_value=None):
                self.assertEqual(desktop.target(), folder)
                root = self.home / folder
                old = root / "bin" / "llama" / ("llama-server" + suffix)
                specific = root / "bin" / folder / old.name
                for path in (old, specific):
                    path.parent.mkdir(parents=True)
                    path.touch()
                    path.chmod(0o755)
                    self.assertEqual(desktop.executable("llama-server", root), path)
                self.assertEqual(desktop.executable("llama-server", root, old), old)
                self.assertIsNone(desktop.executable("ffmpeg", root))
        with patch.dict(os.environ, {"SPARKLABTV_HOME": str(self.home)}):
            self.assertEqual(desktop.data_home(), self.home)

    def test_browser_window_and_no_display(self):
        with patch.object(desktop, "app_browser", return_value="Edge with spaces"), \
                patch.object(desktop, "has_display", return_value=True), \
                patch("subprocess.Popen") as launch, patch("webbrowser.open") as browser:
            self.assertTrue(desktop.open_tv("http://127.0.0.1:8767/", True))
            self.assertEqual(launch.call_args.args[0][:2],
                             ["Edge with spaces", "--app=http://127.0.0.1:8767/"])
            browser.assert_not_called()
            launch.side_effect = OSError()
            self.assertTrue(desktop.open_tv("http://127.0.0.1:8767/", True))
            browser.assert_called_once()
        with patch.object(desktop, "has_display", return_value=False), patch("webbrowser.open") as browser:
            self.assertFalse(desktop.open_tv("http://127.0.0.1:8767/", True))
            browser.assert_not_called()

    def test_owned_model_lifecycle_and_cpu(self):
        args = server.options(["--home", str(self.home), "--gpu-layers", "0"])
        args.weights.parent.mkdir()
        args.weights.touch()
        binary = self.home / "引擎" / "llama-server"
        with patch.object(desktop, "executable", return_value=binary), patch("subprocess.Popen") as start:
            process = start.return_value
            process.poll.return_value = None
            with server.running_model(args) as agent:
                self.assertTrue(agent.loading)
                cmd = start.call_args.args[0]
                self.assertEqual(cmd[0], str(binary))
                self.assertEqual(cmd[cmd.index("-m") + 1], str(args.weights))
                self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
                self.assertEqual(cmd[cmd.index("--port") + 1], str(agent.port))
                self.assertIn("--offline", cmd)
            process.terminate.assert_called_once()
            start.reset_mock()
            args.connect_port = 18765
            with server.running_model(args) as agent:
                self.assertEqual(agent.port, 18765)
                self.assertFalse(agent.loading)
            start.assert_not_called()
            process.terminate.assert_not_called()
            args.connect_port = None
            start.side_effect = OSError("incompatible architecture")
            with patch("sys.stdout", new=StringIO()), server.running_model(args) as agent:
                self.assertFalse(agent.online())

    def test_model_loading_is_distinct_from_offline(self):
        with patch("http.client.HTTPConnection") as client, patch("subprocess.Popen") as process:
            process.poll.return_value = None
            agent = LocalAgent(12345, process=process)
            response = client.return_value.getresponse.return_value
            response.status = 503
            with self.assertRaisesRegex(ModelUnavailable, "正在加载"):
                agent._request("/v1/models")
            self.assertTrue(agent.loading)
            response.status = 200
            response.read.return_value = json.dumps({"data": [{"id": agent.model}]}).encode()
            self.assertTrue(agent.online())
            self.assertFalse(agent.loading)
            client.return_value.request.side_effect = ConnectionRefusedError()
            self.assertFalse(agent.online())
            self.assertFalse(agent.loading)
            process.poll.return_value = 1
            self.assertFalse(LocalAgent(12345, process=process).loading)

    def test_remote_survives_missing_model_and_preferences_reload(self):
        args = server.options(["--no-model", "--home", str(self.home)])
        with patch("subprocess.Popen") as start, server.running_model(args) as agent:
            self.assertFalse(agent.online())
            start.assert_not_called()
        with serving(self.home) as http:
            model = json.loads(request(http, "/api/model")[2])
            self.assertFalse(model["online"] or model["loading"])
            status, _, body = request(http, "/api/agent", {"text": "调到最大"})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["trace"]["result"], "offline")
            status, _, body = request(http, "/api/remote", {"name": "set_volume", "args": {"level": 17}})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["state"]["volume"], 17)
        with serving(self.home) as other:
            self.assertEqual(json.loads(request(other, "/api/state")[2])["volume"], 17)

    def test_combined_library_import_opens_personal_destination_and_refreshes(self):
        destination = self.home / "media_sensitive"
        with serving(self.home, personal_import=destination) as http, patch.object(desktop, "open_media") as opened:
            info = json.loads(request(http, "/api/library")[2])
            self.assertTrue(info["platform"]["personal_import"])
            self.assertFalse(destination.exists())
            self.assertEqual(request(http, "/api/folder", {"source": "personal"})[0], 200)
            opened.assert_called_once_with(destination)
            self.assertTrue(destination.is_dir())
            self.assertEqual(request(http, "/api/folder", {"source": "personal", "path": ".."})[0], 400)
            self.assertEqual(request(http, "/api/folder", {})[0], 200)
            opened.assert_called_with(destination)
            (destination / "新片.mp4").write_bytes(b"local")
            (http.session.tv.catalog.directory / "spring.mp4").write_bytes(b"stock")
            library = json.loads(request(http, "/api/discover", {})[2])
            self.assertEqual([p["personal"] for p in library["programmes"]], [True, False])
            for item, body in zip(library["programmes"], (b"local", b"stock")):
                self.assertEqual(request(http, item["video"])[2], body)
        with serving(self.home) as http:
            self.assertEqual(request(http, "/api/folder", {"source": "personal"})[0], 400)

    def test_http_modules_metadata_and_folder(self):
        with serving(self.home) as http:
            self.assertTrue(server.already_running(http.server_port))
            self.assertEqual(json.loads(request(http, "/api/library?ping=1")[2]), {"app": "tv-local"})
            with patch("mimetypes.guess_type", return_value=("text/plain", None)):
                for script in server.WEB.glob("*.js"):
                    status, headers, data = request(http, "/" + script.name)
                    self.assertEqual(status, 200, script)
                    self.assertEqual(headers.get_content_type(), "text/javascript")
                    self.assertTrue(data)
            data = json.loads(request(http, "/api/library")[2])
            self.assertFalse(data["platform"]["ffmpeg"])
            self.assertEqual(data["platform"]["os"], desktop.system_name())
            with patch.object(desktop, "open_media") as folder:
                self.assertEqual(request(http, "/api/folder", {"path": "other"})[0], 400)
                self.assertEqual(request(http, "/api/folder", {}, headers={"Origin": "https://example.org"})[0], 403)
                self.assertEqual(request(http, "/api/folder", {})[0], 200)
                folder.assert_called_once_with(http.session.tv.catalog.directory)
            media = http.session.tv.catalog.directory / "蓝色 海洋.mp4"
            media.write_bytes(b"0123456789")
            data = json.loads(request(http, "/api/discover", {})[2])
            self.assertEqual(data["added"], 1)
            self.assertEqual(data["programmes"][0]["title"], media.stem)
            res = request(http, data["programmes"][0]["video"], headers={"Range": "bytes=2-4"})
            self.assertEqual((res[0], res[1].get_content_type(), res[2]), (206, "video/mp4", b"234"))

    def test_live_disallows_unknown_sources_and_releases_process(self):
        path = "/live/gstv/0.mp4"
        with serving(self.home, ffmpeg="local ffmpeg") as http, patch("subprocess.Popen") as start:
            self.assertEqual(request(http, path, method="HEAD")[0], 200)
            quick = "/live/gstv/0.fmp4"
            quick_reply = request(http, quick, method="HEAD")
            self.assertEqual((quick_reply[0], quick_reply[1].get_content_type()), (200, "video/mp4"))
            self.assertEqual(request(http, quick + "?url=https://example.org")[0], 404)
            self.assertEqual(request(http, "/live/ysp_1/0.fmp4")[0], 404)
            self.assertEqual(request(http, quick, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(request(http, path + "?url=https://example.org")[0], 404)
            self.assertEqual(request(http, "/live/ysp_1/0.mp4")[0], 404)
            self.assertEqual(request(http, path, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
            start.assert_not_called()
            self.assertFalse(http.streams._buffers)
            request(http, "/api/remote", {"name": "power_control", "args": {"action": "standby"}})
            self.assertEqual(request(http, quick, method="HEAD")[0], 409)
            request(http, "/api/remote", {"name": "power_control", "args": {"action": "on"}})
            child = start.return_value
            child.stdout = BytesIO(b"stream")
            child.poll.return_value = None
            status, headers, data = request(http, path)
            self.assertEqual((status, headers.get_content_type(), data), (200, "video/mp4", b"stream"))
            cmd = start.call_args.args[0]
            self.assertEqual(cmd[cmd.index("-i") + 1], next(x.streams[0] for x in STATIONS if x.id == "gstv"))
            self.assertIn("copy", cmd)
            self.assertNotIn("file", cmd[cmd.index("-protocol_whitelist") + 1])
            child.terminate.assert_called_once()
            self.assertTrue(child.stdout.closed)
            self.assertIn("libvpx", stream_command("ffmpeg", "unused", "webm"))
            request(http, "/api/remote", {"name": "toggle_wifi", "args": {"enabled": False}})
            self.assertEqual(request(http, path)[0], 409)
            self.assertEqual(request(http, quick)[0], 409)
            start.assert_called_once()
        with serving(self.home) as http:
            self.assertEqual(request(http, path)[0], 404)
            self.assertEqual(request(http, quick)[0], 404)

    def test_reload_keeps_service_and_last_window_closes_it(self):
        with serving(self.home, managed_window=True) as http:
            self.assertIsNone(http._exit_at)
            with http.window():
                with http.window():
                    self.assertEqual(http._windows, 2)
                self.assertIsNone(http._exit_at)
            self.assertGreater(http._exit_at, time.monotonic())
            with http.window():
                self.assertIsNone(http._exit_at)
            with http._window_lock:
                http._exit_at = time.monotonic() - 1
            limit = time.monotonic() + 3
            while http._exit_at and time.monotonic() < limit:
                time.sleep(.04)
            self.assertIsNone(http._exit_at)
