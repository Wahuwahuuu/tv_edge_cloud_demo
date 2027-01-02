"""Bootstrap the local TV service with external models, media and settings."""
import os
from pathlib import Path
import signal
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
HOME = Path(sys.argv[1])
os.environ["SPARKLABTV_HOME"] = str(HOME)
sys.path.insert(0, str(ROOT))
from tv_demo.television import server


def policy_args():
    """Local opt-in at process launch only. The browser cannot import arbitrary code."""
    adapter = os.environ.get("SPARKLABTV_ADAPTER")
    if adapter:
        directory = os.environ.get("SPARKLABTV_ADAPTER_DIR")
        if directory:
            sys.path.append(str(Path(directory).expanduser().resolve(strict=True)))
        return ["--adapter", adapter]
    return ["--strategy", os.environ.get("SPARKLABTV_STRATEGY", "app")]


def follow_window():
    # A pipe owned by the application also closes if the window process crashes.
    os.read(0, 1)
    closed.set()
    while signal.getsignal(signal.SIGTERM) != server.exit_server:
        time.sleep(0.04)
    os.kill(os.getpid(), signal.SIGTERM)


if __name__ == "__main__":
    closed = threading.Event()
    threading.Thread(target=follow_window, daemon=True).start()
    if not closed.is_set():
        binaries = ROOT / "bin" / "macos-arm64"
        server.main(["--home", str(HOME), "--no-open", "--port", "0",
                     "--engine", str(binaries / "llama-server"),
                     "--ffmpeg", str(binaries / "ffmpeg"), *policy_args()])
