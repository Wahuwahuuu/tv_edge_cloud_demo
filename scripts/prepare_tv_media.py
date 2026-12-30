"""Build the optional, local TV programme library. No downloads without --fetch."""
from __future__ import annotations

import argparse
import array
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import wave

ROOT = Path(__file__).resolve().parents[1] / "outputs" / "television"
COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"
FILMS = {
    "spring": "a/a5/Spring_-_Blender_Open_Movie.webm",
    "bunny": "8/88/Big_Buck_Bunny_alt.webm",
    "charge": "transcoded/7/7a/Charge_-_Blender_Open_Movie-full_movie.webm/"
              "Charge_-_Blender_Open_Movie-full_movie.webm.1080p.vp9.webm",
}
# Camera footage from Mixkit's Free License collection. Each reel gets its own score.
REELS = {
    "alps": [4396, 4132, 100415],
    "coast": [1042, 1163, 1127],
    "tokyo": [4451, 4231, 4109],
    "hoops": [44468, 44448],
    "earth": [4033, 4148, 1610],
    "reef": [100813, 100812, 100814],
    "snow": [3338, 3363],
    "stage": [483, 472],
    "pitch": [43501, 43499],
    "night": [49846, 49878],
    "pets": [1779, 1550, 1778],
    "keys": [43776, 41682, 3279],
    "falls": [2359, 539],
}
ASSET_PATHS = {
    100415: "active_storage/video_items/100415/1724198576/100415-video-1080.mp4",
    100812: "8xupt02njtmgtp35siszann1k5hm",
    100813: "tzwmz69lhykoioexhdzasder2p73",
    100814: "b97ynluhm8sgs184dgwbhd28w05p",
}
COVERS = {"spring": 232, "charge": 82, "bunny": 111, "tokyo": 6, "coast": 32, "snow": 7,
          "pets": 3, "keys": 6, "falls": 4,
          "pitch": 3, "stage": 4, "earth": 6, "reef": 4, "hoops": 2, "night": 10, "alps": 3}


def source(key):
    if key in FILMS:
        return key + ".webm", COMMONS + FILMS[key]
    name = f"{key}.mp4"
    resolution = 720 if key in (4033, 4148, 1779, 1550, 1778, 43776, 41682, 3279, 2359, 539) else 1080
    path = ASSET_PATHS.get(key, f"videos/{key}/{key}-{resolution}.mp4")
    return name, "https://assets.mixkit.co/" + path


def get_clip(key, work, fetch):
    name, url = source(key)
    file = work / name
    if not file.exists() and fetch:
        print("Fetching", name, flush=True)
        with urllib.request.urlopen(url, timeout=120) as res, tempfile.NamedTemporaryFile(
            dir=work, delete=False
        ) as out:
            shutil.copyfileobj(res, out)
        Path(out.name).replace(file)
    if not file.is_file():
        raise FileNotFoundError(f"Missing {name}. Supply it in {work} or use --fetch.")
    return str(file)


def score(file, index):
    """An original four-bar chord and bass loop. No music service or sample pack."""
    rate = 24000
    beat = 60 / (74, 106, 88, 112, 62, 76, 92, 122, 118, 84, 101, 72, 60)[index]
    scale = (0, 2, 3, 5, 7, 8, 10)
    notes = (0, 5, 2, 6) if index % 2 else (5, 6, 0, 2)
    samples = array.array("h")
    for bar, base in enumerate(notes):
        def freq(n):
            i = base + n
            return 110 * 2 ** ((index % 6 + scale[i % 7]) / 12 + i // 7)
        w = [math.tau * freq(n) for n in (0, 2, 4, 6)]
        for i in range(round(4 * beat * rate)):
            t = i / rate
            tick = int(2*t / beat)
            local = t % (beat / 2)
            env = min(1, t * 7, (4*beat-t) * 5)
            pad = sum(math.sin(v*t) for v in w) * env
            pluck = math.sin(w[(tick + bar + index) % 4] * 2 * local)
            pluck *= math.exp(-10*local) * min(1, local * 150, (beat/2-local)*90)
            s = t % beat
            drum = math.sin(300*s + 8*(1-math.exp(-55*s))) * math.exp(-14*s)
            samples.append(int(1150*pad + 3000*pluck + (2800 if index in (1, 3, 7, 8) else 700)*drum))
    with wave.open(str(file), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(samples.tobytes())


def duration(ffmpeg, file):
    result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(file)], capture_output=True, text=True)
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", result.stderr)
    if not match:
        raise ValueError(f"Cannot read duration of {file.name}")
    return round(sum(float(t)*v for t, v in zip(match.groups(), (3600, 60, 1))), 2)


def build(key, args, work, media):
    def run(*argv):
        subprocess.run([args.ffmpeg, "-nostdin", "-y", "-loglevel", "error", *map(str, argv)], check=True)
    movie = media / (key + ".mp4")
    if not movie.exists() or args.rebuild:
        out = work / (key + ".new.mp4")
        if key in FILMS:
            inputs = ["-threads", "3", "-i", get_clip(key, work, args.fetch), "-vf",
                      "scale='min(1664,iw)':-2,setsar=1"]
        else:
            parts, graph = [], []
            for i, n in enumerate(REELS[key]):
                parts.extend(["-threads", "2", "-i", get_clip(n, work, args.fetch)])
                graph.append(f"[{i}:v]scale=1280:720:force_original_aspect_ratio=increase,"
                             f"crop=1280:720,setsar=1,fps=25,format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
            audio = work / (key + ".wav")
            score(audio, list(REELS).index(key))
            count = len(REELS[key])
            graph.append("".join(f"[v{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[v]")
            inputs = parts + ["-stream_loop", "-1", "-i", audio, "-filter_complex", ";".join(graph),
                              "-map", "[v]", "-map", f"{count}:a", "-shortest"]
        codec = ["-c:v", "h264_videotoolbox", "-b:v", "2900k"] if args.metal else [
            "-c:v", "libx264", "-preset", "fast", "-crf", "21"]
        run(*inputs, *codec, "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", out)
        out.replace(movie)
    seconds = duration(args.ffmpeg, movie)
    cover = media / (key + ".jpg")
    if not cover.is_file() or args.rebuild or args.covers:
        run("-ss", min(seconds/1.05, COVERS[key]), "-i", movie, "-frames:v", 1, "-q:v", 2, cover)
    print(key, seconds, flush=True)
    metadata = media / (key + ".json")
    data = json.loads(metadata.read_text(encoding="utf-8")) if metadata.exists() else {}
    data["seconds"] = seconds
    metadata.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default=os.environ.get("FFMPEG", "ffmpeg"))
    parser.add_argument("--fetch", action="store_true", help="Download missing public video sources")
    parser.add_argument("--metal", action="store_true", help="Use macOS H.264 hardware encoder")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--covers", action="store_true", help="Refresh cover frames only")
    parser.add_argument("--only", nargs="+", choices=list(COVERS))
    args = parser.parse_args()
    work, media = ROOT / "work", ROOT / "media"
    for directory in (work, media):
        directory.mkdir(parents=True, exist_ok=True)
    for key in args.only or COVERS:
        build(key, args, work, media)


if __name__ == "__main__":
    main()
