"""Exercise the actual ZIP builder with tiny disposable media, weights and runtimes."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import build_live_tools, package_tv as package, prepare_tv_media, release_tv as release
from tests import release_candidate
from tv_demo.television.catalog import Catalog, LINEUP, PROGRAMMES
from tv_demo.television.server import WEB_ASSETS


VERSION = "v0.2.0-rc.1"
DATA = "SparkLabTV/outputs/television/"


def write(path, payload=b"fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tv-release-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "演示 电视"
        self.out = self.root / "releases"
        self.model = self.home / "models" / (release.MODEL + ".gguf")
        write(self.model)
        sample = {".json": b'{"seconds": 15.0, "title":"private"}',
                  ".mp4": b"0000ftypisom", ".jpg": b"\xff\xd8\xff"}
        for file, _ in package.media_files(self.home, PROGRAMMES):
            write(file, sample[file.suffix])
        for target in package.LAUNCHERS:
            for file, _ in package.runtime_files(self.home, target):
                write(file)
        def native_build(app, arch, version):
            self.assertEqual(arch, "arm64")
            self.assertEqual(version, "0.2.0")
            for rel in package.APP_FILES:
                write(app / "Contents" / rel)

        for stub in (patch.object(release, "MODEL_SHA256", hashlib.sha256(b"fixture").hexdigest()),
                     patch.object(release.build_tv_app, "build_macos", native_build)):
            stub.start()
            self.addCleanup(stub.stop)

    def build(self, targets=package.LAUNCHERS, version=VERSION):
        with redirect_stdout(StringIO()):
            return release.build(self.home, self.out, version, targets)

    def test_assets_are_platform_specific_and_add_up_to_the_full_catalogue(self):
        for extra in ("runtime/stations.json", "runtime/preferences.json", "logs/llama.log",
                      "media/personal.mp4", "models/personal.gguf", "bin/llama/personal.dylib",
                      "bin/windows-x64/python/personal.zip", "bin/windows-x64/python/personal.exe",
                      "bin/linux-x64/libggml-personal.so", ".env"):
            write(self.home / extra, b"private")
        dest = self.build()
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], VERSION)
        digest_lines = (dest / "SHA256SUMS.txt").read_text().splitlines()
        self.assertEqual(len(digest_lines), 6)
        for line in digest_lines:
            digest, file = line.split("  ")
            self.assertEqual(hashlib.sha256((dest / file).read_bytes()).hexdigest(), digest)
        self.assertEqual({a["target"] for a in manifest["assets"]}, set(package.LAUNCHERS) | {"media-extra"})
        for asset in manifest["assets"]:
            path = dest / asset["file"]
            self.assertEqual(path.stat().st_size, asset["bytes"])
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), asset["sha256"])
            self.assertIn(VERSION, path.name)
        with ZipFile(next(dest.glob("*-media-extra.zip"))) as extra:
            self.assertEqual(set(extra.namelist()), {f"{release.EXTRA_DIR}/{key}.{suffix}"
                             for key in release.EXTRA for suffix in ("mp4", "jpg", "json")})
            extra.extractall(self.root)
        starters = set(manifest["starter"])
        self.assertFalse(starters.intersection(manifest["extra"]))
        self.assertEqual(starters.union(manifest["extra"]), set(PROGRAMMES))
        self.assertEqual((len(starters), len(manifest["extra"])), (29, 25))
        for target, (launcher, _, _) in package.LAUNCHERS.items():
            with self.subTest(target=target), ZipFile(next(dest.glob(f"*-{target}.zip"))) as app:
                names = set(app.namelist())
                self.assertEqual(len(names), len(app.infolist()))
                web = "SparkLabTV/tv_demo/television/web/"
                self.assertEqual({p for p in names if p.startswith(web)}, {web + f for f in WEB_ASSETS})
                self.assertIn("SparkLabTV/docs/助手联网.md", names)
                self.assertNotIn("SparkLabTV/tv_demo/television/channel_review.py", names)
                for module in ("assistant", "weather", "tools", "observation", "receipt", "trajectory"):
                    self.assertIn(f"SparkLabTV/tv_demo/television/{module}.py", names)
                self.assertEqual({s for s in names if s.count("/") == 1},
                                 {"SparkLabTV/" + launcher, "SparkLabTV/先读我.txt"})
                self.assertEqual({s.split("/")[4] for s in names if s.startswith(DATA + "bin/")}, {target})
                self.assertEqual(DATA + "SparkLabTV.app/Contents/MacOS/SparkLabTV" in names,
                                 target == "macos-arm64")
                self.assertEqual("SparkLabTV/scripts/start-tv.cmd" in names, target == "windows-x64")
                self.assertEqual("SparkLabTV/scripts/start-tv.sh" in names, target != "windows-x64")
                self.assertEqual("SparkLabTV/scripts/启动电视.command" in names, target == "macos-arm64")
                self.assertIn(DATA + f"models/{release.MODEL}.gguf", names)
                self.assertFalse(any(any(x in s for x in ("personal", "preferences.json", "stations.json",
                                                           ".env", "logs/", "evaluation/", ".git/")) for s in names))
                self.assertEqual({s for s in names if s.startswith(DATA + "media/")},
                                 {DATA + f"media/{key}.{ext}" for key in starters for ext in ("mp4", "jpg", "json")})
                self.assertEqual(json.loads(app.read(DATA + "media/spring.json")), {"seconds": 15.0})
                if target == "windows-x64":
                    self.assertIn(DATA + "bin/windows-x64/python/python.exe", names)
                    self.assertIn(DATA + "bin/windows-x64/optional/vc_redist.x64.exe", names)
                    for cmd in ("Windows.cmd", "scripts/start-tv.cmd"):
                        data = app.read("SparkLabTV/" + cmd)
                        self.assertIn(b"\r\n", data)
                        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
                else:
                    for entry in ("SparkLabTV/" + launcher, DATA + f"bin/{target}/llama-server",
                                  DATA + f"bin/{target}/ffmpeg"):
                        self.assertEqual(app.getinfo(entry).external_attr >> 16 & 0o777, 0o755)
                app.extractall(self.root / target)
            media = self.root / target / DATA / "media"
            base = Catalog(media)
            self.assertEqual(set(base.channels), set(LINEUP))
            self.assertTrue(all(len(row.lineup) >= 2 for row in base.channels.values()))
            self.assertEqual({p.genre for p in base.items.values()}, {p[1] for p in PROGRAMMES.values()})
            for p in (self.root / release.EXTRA_DIR).iterdir():
                with (media / p.name).open("xb") as dst:
                    dst.write(p.read_bytes())
            full = Catalog(media)
            self.assertEqual(set(full.items), set(PROGRAMMES))
            self.assertEqual({k: v.lineup for k, v in full.channels.items()}, LINEUP)
            self.assertTrue(all(p.seconds > 0 and p.cover for p in full.items.values()))

    def prepare_live_files(self):
        tools = self.home / "release-tools"
        for target in package.LAUNCHERS:
            binary = "ffmpeg.exe" if target == "windows-x64" else "ffmpeg"
            for file in (binary, *build_live_tools.LICENSES):
                write(tools / "runtime" / target / file, b"live")
        return tools

    def test_stable_package_requires_source_and_omits_the_standalone_vc_installer(self):
        tools = self.prepare_live_files()
        with self.assertRaises(FileNotFoundError):
            self.build(version="v0.2.0")
        source = tools / "source" / "source.tar.xz"
        write(source, b"wrong")
        digest = hashlib.sha256(b"official").hexdigest()
        with patch.object(build_live_tools, "SOURCES", {source.name: ("https://example.org", digest)}):
            with self.assertRaisesRegex(ValueError, "Wrong source archive"):
                self.build(version="v0.2.0")
            write(source, b"official")
            dest = self.build(version="v0.2.0")
        readme = (dest / "RELEASE.md").read_text(encoding="utf-8")
        self.assertNotIn("候选包", readme)
        self.assertNotIn("尚未发布", readme)
        self.assertIn("/releases/download/v0.2.0/", readme)
        for topic in ("影院首页", "屏幕遥控器", "直播", "20 秒", "天气", "纯模型", "开发者模式", "播放器回执"):
            self.assertIn(topic, readme)
        for target in package.LAUNCHERS:
            with ZipFile(next(dest.glob(f"*-{target}.zip"))) as app:
                self.assertFalse(any(s.endswith("vc_redist.x64.exe") for s in app.namelist()))
                self.assertEqual(app.read("SparkLabTV/docs/sources/source.tar.xz"), b"official")
                self.assertIn("SparkLabTV/docs/sources/build_live_tools.py", app.namelist())
                self.assertNotIn("审查", app.read("SparkLabTV/先读我.txt").decode())
                directory = DATA + f"bin/{target}/"
                self.assertIn(digest, app.read(directory + "SOURCES.txt").decode())
                self.assertEqual(app.read(directory + "LICENSE-FFmpeg.txt"), b"live")
                self.assertEqual(app.read(directory + ("ffmpeg.exe" if target == "windows-x64" else "ffmpeg")), b"live")
        with ZipFile(next(dest.glob("*-media-extra.zip"))) as extra:
            self.assertEqual(len(extra.namelist()), 3 * len(release.EXTRA) + 1)
            self.assertIn("Mixkit", extra.read(release.EXTRA_DIR + "/节目来源.md").decode())

    def test_rebuild_from_verified_public_assets_matches_candidate_bytes(self):
        tools = self.prepare_live_files()
        write(tools / "source/source.tar.xz", b"source")
        digest = hashlib.sha256(b"source").hexdigest()
        target = "windows-x64"
        with patch.object(build_live_tools, "SOURCES", {"source.tar.xz": ("https://example.org", digest)}):
            output = self.build([target], "v0.2.0")
            inputs = json.loads((output / "manifest.json").read_text(encoding="utf-8"))["assets"]
            sums = {item["target"]: item["sha256"] for item in inputs}
            spec = self.root / "versions.json"
            spec.write_text(json.dumps({"version": "v0.2.0", "resources": "v0.2.0",
                                        "candidate_sha256": sums, "resource_sha256": sums}), encoding="utf-8")
            with patch.object(release_candidate, "SPEC", spec), redirect_stdout(StringIO()):
                release_candidate.rebuild(output, self.root / "verified", target)
                write(next(output.glob("*-media-extra.zip")), b"corrupt")
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    release_candidate.rebuild(output, self.root / "bad", target)
                self.assertFalse((self.root / "bad").exists())

    def test_single_platform_does_not_need_other_runtimes_or_overwrite(self):
        (self.home / "bin/windows-x64/llama.dll").rename(self.home / "missing.dll")
        with self.assertRaises(FileNotFoundError):
            self.build()
        dest = self.build(["linux-x64"])
        self.assertEqual(len(list(dest.glob("*.zip"))), 2)
        original = (dest / "SHA256SUMS.txt").read_bytes()
        with self.assertRaises(FileExistsError):
            self.build(["linux-x64"])
        self.assertEqual((dest / "SHA256SUMS.txt").read_bytes(), original)

    def test_untrusted_version_or_changed_weights_are_rejected_before_writing(self):
        for version in ("../v1.2.3", "v1.2.3/other", "latest", "."):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "版本"):
                self.build(version=version)
        write(self.model, b"wrong weights")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.build()
        self.assertFalse(self.out.exists())

    def test_bad_media_cannot_silently_break_a_channel(self):
        for payload in (b"{}", b'{"seconds": 0}', b'{"seconds": true}', b'{"seconds": NaN}', b'[]'):
            write(self.home / "media/earth.json", payload)
            with self.assertRaisesRegex(ValueError, "时长"):
                self.build()
        self.assertFalse(self.out.exists())

    def test_mislabeled_media_or_cover_is_rejected(self):
        for name, message in (("spring.mp4", "MP4"), ("sintel.jpg", "JPEG")):
            path = self.home / "media" / name
            original = path.read_bytes()
            write(path, b"download error")
            with self.assertRaisesRegex(ValueError, message):
                self.build()
            write(path, original)

    def test_size_limit_is_exclusive_and_failed_builds_stay_hidden(self):
        release.check_size("test", 2**31 - 1)
        with self.assertRaisesRegex(ValueError, "2 GiB"):
            release.check_size("test", 2**31)
        # Stored inputs fit, but the ZIP with software and headers does not.
        with patch.object(release, "ASSET_LIMIT", 1024), self.assertRaisesRegex(ValueError, "2 GiB"):
            self.build(["linux-x64"])
        self.assertEqual(list(self.out.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "Windows symlinks require additional privileges")
    def test_library_symlinks_are_flattened_only_inside_the_engine_directory(self):
        library = self.home / "bin/llama/libggml.1.dylib"
        backing = library.with_name("libggml.1.2.0.dylib")
        library.rename(backing)
        library.symlink_to(backing.name)
        dest = self.build(["macos-arm64"])
        with ZipFile(next(dest.glob("*-macos-arm64.zip"))) as app:
            self.assertEqual(app.read(DATA + "bin/macos-arm64/" + library.name), b"fixture")
        backing.rename(self.root / "private")
        backing.symlink_to(self.root / "private")
        with self.assertRaisesRegex(ValueError, "目录外"):
            self.build(["macos-arm64"], "v0.2.0-rc.2")

    def test_reels_require_local_clips_even_with_fetch(self):
        with patch("urllib.request.urlopen") as fetch:
            with self.assertRaises(FileNotFoundError):
                prepare_tv_media.get_clip(4396, self.home, True)
            clip = self.home / "4396.mp4"
            write(clip)
            self.assertEqual(prepare_tv_media.get_clip(4396, self.home, True), str(clip))
            fetch.assert_not_called()
        self.assertTrue(prepare_tv_media.source("spring")[1].startswith("https://upload.wikimedia.org/"))
        self.assertTrue(prepare_tv_media.source("luna")[1].startswith("https://assets.science.nasa.gov/"))

    def test_app_zip_starts_without_the_source_checkout(self):
        target = self.root / "app.zip"
        with redirect_stdout(StringIO()):
            package.pack(target, self.home, full=False)
        with ZipFile(target) as archive:
            archive.extractall(self.root)
        # Launch only the shipped modules. The checkout must not mask missing imports.
        entry = self.root / "SparkLabTV/tv_demo/__main__.py"
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(entry), "tv", "--doctor",
             "--no-model", "--live-format", "hls", "--home", str(self.home)],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.home.name, result.stdout)

    def test_legacy_bundles_remain_available(self):
        for full in (True, False):
            target = self.root / f"portable-{full}.zip"
            with redirect_stdout(StringIO()):
                package.pack(target, self.home, full)
            with ZipFile(target) as archive:
                self.assertTrue(all("SparkLabTV/" + name in archive.namelist()
                                    for name, _, _ in package.LAUNCHERS.values()))
                self.assertEqual(sum(path.endswith(".mp4") for path in archive.namelist()), 54 if full else 0)
                self.assertEqual(any(path.startswith(DATA) for path in archive.namelist()), full)
