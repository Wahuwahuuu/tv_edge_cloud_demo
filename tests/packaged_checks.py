"""Run in the unzipped SparkLabTV directory using its interpreter and application."""
import argparse
from pathlib import Path
import runpy
import sys
import time
from tempfile import TemporaryDirectory


def model_test(home, engine, legacy):
    from tv_demo.television import server
    from tv_demo.television.catalog import Catalog
    from tv_demo.television.device import Television
    from tv_demo.television.session import Session

    args = server.options(["--home", str(home), "--engine", str(engine), "--gpu-layers", "0"])
    with server.running_model(args) as agent:
        deadline = time.monotonic() + 90
        while not agent.online():
            if time.monotonic() > deadline or not agent.loading:
                raise RuntimeError("The packaged model did not start")
            time.sleep(0.3)
        session = Session(Television(Catalog(home / "media")), agent)
        command = {"text": "把音量调到18", "mode": "pure"}
        if not legacy:
            command["scope"] = "auto"
        result = session.converse(command)
        if not result["ok"] or result["state"]["volume"] != 18 or result["trace"]["mode"] != "pure":
            raise RuntimeError("Unexpected model result for the volume command")
        print("Offline model command OK, volume = 18", flush=True)
        if not legacy:
            if result["receipt"] != {"executed": True, "completed": True, "code": "success"}:
                raise RuntimeError("No device acknowledgement")
            clock = session.converse({"text": "现在几点", "scope": "auto"})
            if (clock["trace"].get("info", {}).get("kind") != "clock" or clock["trace"]["changes"]
                    or clock["receipt"]["executed"] or clock["receipt"]["code"] != "answer"):
                raise RuntimeError("Expected a read-only clock answer")
            print("Default assistant route: device receipt and read-only local time OK", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--stream", type=Path)
    args = parser.parse_args()
    # -I -S excludes the checkout, PYTHONPATH and installed packages. Import
    # product code from the extracted bundle, keeping test fixtures outside it.
    root = Path.cwd().resolve()
    sys.path.insert(0, str(root))
    from tv_demo import PROJECT_ROOT
    from tv_demo.television import desktop
    if PROJECT_ROOT != root:
        raise RuntimeError("Wrong source tree for packaged acceptance")
    home = root / "outputs/television"
    runtime = home / "bin" / desktop.target()
    suffix = ".exe" if sys.platform == "win32" else ""
    print("Packaged entry", desktop.target(), sys.version.split()[0], flush=True)
    if args.model:
        model_test(home, runtime / ("llama-server" + suffix), args.legacy)
    if args.browser:
        suite = runpy.run_path(str(Path(__file__).with_name("platform_browser.py")))
        with TemporaryDirectory(prefix="tv-screen-") as temp:
            suite["check"](Path(temp))
    if args.stream:
        suite = runpy.run_path(str(Path(__file__).with_name("platform_stream.py")))
        with TemporaryDirectory(prefix="tv-decode-") as temp:
            suite["exercise"](args.stream, Path(temp), runtime / ("ffmpeg" + suffix))


if __name__ == "__main__":
    main()
