"""Build the optional, local TV programme library. No downloads without --fetch."""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import sys
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tv_demo.television import desktop
from tv_demo.evaluation.library import catalog_for, check_standard

ROOT = desktop.data_home()
COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"
FILMS = {
    "spring": "a/a5/Spring_-_Blender_Open_Movie.webm",
    "bunny": "8/88/Big_Buck_Bunny_alt.webm",
    "charge": "transcoded/7/7a/Charge_-_Blender_Open_Movie-full_movie.webm/"
              "Charge_-_Blender_Open_Movie-full_movie.webm.1080p.vp9.webm",
    "sintel": "f/f1/Sintel_movie_4K.webm",
    "wing": "3/38/WING_IT%21_-_Blender_Open_Movie-full_movie.webm",
    "coffee": "3/3f/Coffee_Run_-_Blender_Open_Movie-full_movie.webm",
    "lama": "3/3d/Caminandes_-_Short_Movie.ogv",
    "lama2": "8/8b/Caminandes%2C_Gran_Dillama_-_Blender_Foundation.webm",
    "lama3": "a/ab/Caminandes_3_-_Llamigos_-_Blender_Animated_Short.webm",
    "steel": "transcoded/1/10/Tears_of_Steel_in_4k_-_Official_Blender_Foundation_release.webm/"
             "Tears_of_Steel_in_4k_-_Official_Blender_Foundation_release.webm.720p.vp9.webm",
    "cosmos": "transcoded/3/36/Cosmos_Laundromat_-_First_Cycle_-_Official_Blender_Foundation_release.webm/"
              "Cosmos_Laundromat_-_First_Cycle_-_Official_Blender_Foundation_release.webm.720p.vp9.webm",
    "dream": "transcoded/a/a2/Elephants_Dream_%282006%29.webm/"
             "Elephants_Dream_%282006%29.webm.720p.vp9.webm",
    "glass": "transcoded/0/02/Glass_Half_-_Blender_Open_Movie-full_movie.webm/"
             "Glass_Half_-_Blender_Open_Movie-full_movie.webm.1080p.vp9.webm",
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
    "shanghai": [31089, 31066, 31061, 31063],
    "china": [28611, 28699, 36314],
    "paris": [4145, 4348, 4353, 31652],
    "london": [4079, 4263, 4150, 4457],
    "iceland": [31683, 8014, 48402, 8086],
    "italy": [4167, 11039, 4161, 4646],
    "elephants": [11062, 3668, 10998, 11088],
    "wild": [11054, 11146, 6766, 7077],
    "birds": [19179, 11007, 15209, 17978],
    "shore": [48525, 51500, 15169],
    "rain": [6890, 22729, 6806],
    "lava": [49568, 49572, 49571, 4426],
    "dunes": [4149, 4285, 47724, 46061],
    "sharks": [4406, 22048, 12392, 22045],
    "wok": [40524, 49231, 47555],
    "barista": [4992, 41865, 236, 41859],
    "sushi": [46007, 46008, 32522, 32518],
    "tennis": [869, 877, 880, 23025],
    "skate": [1366, 34382, 1364, 34389],
    "bike": [40863, 40867, 40868, 48514],
    "dance": [33899, 452, 33906, 51295],
    "ballet": [40058, 40054, 3645, 3639],
    "hike": [49337, 49333, 1218, 572],
    "baking": [50038, 50037, 29330, 21927],
    "brunch": [10434, 43925, 42910],
    "tea": [46017, 9267, 25377],
    "sunny": [2168, 1191, 44496],
}
MOON = "https://assets.science.nasa.gov/content/dam/science/cds/svs/a000000/a003800/a003874/tour_720p30.mp4"
COVERS = {**dict.fromkeys(REELS, 4),
          "spring": 232, "charge": 82, "bunny": 111, "tokyo": 6, "coast": 32, "snow": 7,
          "pets": 3, "keys": 6, "falls": 4,
          "pitch": 3, "stage": 4, "earth": 6, "reef": 4, "hoops": 2, "night": 10, "alps": 3,
          "sintel": 200, "wing": 149, "coffee": 52, "lama": 72, "lama2": 25, "lama3": 35,
          "glass": 72, "steel": 424, "cosmos": 270, "dream": 124, "luna": 264, "ballet": 8}


def source(key):
    if key == "luna":
        return "luna.mp4", MOON
    if key in FILMS:
        return key + Path(FILMS[key]).suffix, COMMONS + FILMS[key]
    # Mixkit User Terms §9 prohibit scripted bulk downloads of stock footage.
    return f"{key}.mp4", None


def get_clip(key, work, fetch):
    name, url = source(key)
    file = work / name
    if not file.is_file() and url is None:
        raise FileNotFoundError(f"请按 docs/节目来源.md 确认许可，将素材 {key} 保存到 {file}")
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
    """Original chord and bass loops. No music service or sample pack."""
    rate = 24000
    tempos = (74, 106, 88, 112, 62, 76, 92, 122, 118, 84, 101, 72, 60,
              94, 86, 77, 91, 57, 81, 63, 84, 64, 76, 55, 96, 68, 58, 99, 82, 78,
              122, 110, 113, 119, 74, 85, 95, 71, 60, 65, 44)
    beat = 60 / tempos[index]
    scale = (0, 2, 3, 5, 7, 8, 10)
    notes = (0, 5, 2, 6) if index % 2 else (5, 6, 0, 2)
    if index >= 13:
        patterns = [(0, 4, 5, 3), (5, 3, 0, 4), (3, 4, 2, 5), (0, 2, 3, 5)]
        notes = patterns[index % 4] + patterns[(index + 1) % 4]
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
            bass = 2800 if index in (1, 3, 7, 8) or beat < .58 else 700
            if index >= 13 and beat > .85:
                # Long tones and soft attacks on the nature and astronomy reels.
                pluck *= .23
                pad = pad * (1 + .2 * math.sin(math.tau*t / beat)) + math.sin(.5*w[0]*t)*env
                bass = 0
            samples.append(int(1150*pad + 3000*pluck + bass*drum))
    with wave.open(str(file), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(samples.tobytes())


def duration(ffmpeg, file):
    result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(file)], capture_output=True,
                            encoding="utf-8", errors="replace")
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", result.stderr)
    if not match:
        raise ValueError(f"Cannot read duration of {file.name}")
    return round(sum(float(t)*v for t, v in zip(match.groups(), (3600, 60, 1))), 2)


def check_catalog(ffmpeg, media):
    """Compare the finished files with both the TV's local metadata and the evaluation table."""
    with catalog_for(media, False) as catalog:
        check_standard(catalog)
        for key, item in catalog.items.items():
            actual = duration(ffmpeg, media / (key + ".mp4"))
            if actual != round(item.seconds, 2):
                raise ValueError(f"{key} 成片 {actual} 秒，与本机和评测元数据不一致")
        print(f"已核对 {len(catalog.items)} 部成片、本机元数据和评测时长表。")


def build(key, args, work, media):
    def run(*argv):
        subprocess.run([args.ffmpeg, "-nostdin", "-y", "-loglevel", "error", *map(str, argv)], check=True)
    movie = media / (key + ".mp4")
    if not movie.exists() or args.rebuild:
        out = work / (key + ".new.mp4")
        if key == "luna":
            audio = work / "luna.wav"
            score(audio, len(REELS))
            inputs = ["-i", get_clip(key, work, args.fetch), "-stream_loop", "-1", "-i", audio,
                      "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
        elif key in FILMS:
            inputs = ["-threads", "3", "-i", get_clip(key, work, args.fetch), "-vf",
                      "scale='min(1664,iw)':-2,setsar=1"]
        else:
            parts, graph = [], []
            length = 0
            for i, n in enumerate(REELS[key]):
                clip = get_clip(n, work, args.fetch)
                length += duration(args.ffmpeg, Path(clip))
                parts.extend(["-threads", "2", "-i", clip])
                graph.append(f"[{i}:v]scale=1280:720:force_original_aspect_ratio=increase,"
                             f"crop=1280:720,setsar=1,fps=25,format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
            audio = work / (key + ".wav")
            score(audio, list(REELS).index(key))
            count = len(REELS[key])
            graph.append("".join(f"[v{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[v]")
            # Limit the looping soundtrack at its input. An unbounded audio stream
            # can fill the mux queue while a later segment is still decoding.
            inputs = parts + ["-stream_loop", "-1", "-t", length, "-i", audio,
                              "-filter_complex", ";".join(graph), "-map", "[v]", "-map", f"{count}:a",
                              "-af", f"afade=t=out:st={max(0, length-1)}:d=1"]
        codec = ["-c:v", "h264_videotoolbox", "-b:v", "2900k"] if args.metal else [
            "-c:v", "libx264", "-preset", "fast", "-crf", "21"]
        run(*inputs, "-t", "180", *codec, "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", out)
        out.replace(movie)
    seconds = duration(args.ffmpeg, movie)
    cover = media / (key + ".jpg")
    if not cover.is_file() or args.rebuild or args.covers:
        run("-ss", max(0, min(seconds-.1, COVERS[key])), "-i", movie, "-frames:v", 1, "-q:v", 2, cover)
    print(key, seconds, flush=True)
    metadata = media / (key + ".json")
    data = json.loads(metadata.read_text(encoding="utf-8")) if metadata.exists() else {}
    data["seconds"] = seconds
    metadata.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default=os.environ.get("FFMPEG"))
    parser.add_argument("--work", type=Path, default=ROOT / "work", help="Local source cache")
    parser.add_argument("--fetch", action="store_true", help="Download missing open movies and the NASA video")
    parser.add_argument("--metal", action="store_true", help="Use macOS H.264 hardware encoder")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--covers", action="store_true", help="Refresh cover frames only")
    parser.add_argument("--only", nargs="+", choices=list(COVERS))
    parser.add_argument("--check-catalog", action="store_true", help="只核对完整成片、同名 JSON 和评测时长表")
    args = parser.parse_args()
    args.ffmpeg = desktop.executable("ffmpeg", ROOT, args.ffmpeg)
    if not args.ffmpeg:
        parser.error("缺少 FFmpeg，请传 --ffmpeg 或放在项目的 bin 目录下。")
    if args.metal and sys.platform != "darwin":
        parser.error("--metal 仅适用于 macOS。其他平台请使用默认编码器。")
    work, media = args.work, ROOT / "media"
    if args.check_catalog:
        if args.fetch or args.rebuild or args.covers or args.only:
            parser.error("--check-catalog 不能与下载、生成或选片参数合用")
        try:
            return check_catalog(args.ffmpeg, media)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    for directory in (work, media):
        directory.mkdir(parents=True, exist_ok=True)
    for key in args.only or COVERS:
        build(key, args, work, media)


if __name__ == "__main__":
    main()
