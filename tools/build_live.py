#!/usr/bin/env python3
"""Add Live Photo clips to a trip page built by build_trip.py.

Run after build_trip.py (which rewrites data/photos.json without clips):

  python3 tools/build_live.py --out docs/travels/emei-2026 \
      --photos travels-src/emei-2026/photos

For each published photo IMG_x.jpg that has a sibling IMG_x.MOV in --photos,
writes img/live/IMG_x.mp4 and adds "live": "img/live/IMG_x.mp4" to its entry
in data/photos.json. The page plays the clip, muted and looping, only when the
photo is opened full screen.

The iPhone clip is HEVC in Display P3, which most non-Safari browsers will not
play; it becomes H.264 in sRGB/BT.709, 900 px wide, no audio, no metadata
(-map_metadata -1, so no GPS), ~1 MB per 2 s clip. Existing MP4s are kept
unless --force. Needs ffmpeg with zscale.
"""
import argparse
import json
import os
import subprocess
import sys

VF = ("zscale=w={w}:h=-2:primariesin=smpte432:transferin=709:matrixin=170m:rangein=full"
      ":primaries=709:transfer=709:matrix=709:range=limited,format=yuv420p")


def encode(src, dst, width, crf):
    tmp = dst + ".part.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", src, "-map", "0:v:0", "-an", "-map_metadata", "-1",
           "-vf", VF.format(w=width), "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
           "-profile:v", "high", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-colorspace", "bt709", "-movflags", "+faststart", tmp]
    subprocess.run(cmd, check=True)
    os.replace(tmp, dst)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="trip page folder (holds data/photos.json)")
    ap.add_argument("--photos", required=True, help="folder with the iPhone .MOV clips")
    ap.add_argument("--width", type=int, default=900)
    ap.add_argument("--crf", type=int, default=28)
    ap.add_argument("--force", action="store_true", help="re-encode clips that already exist")
    a = ap.parse_args()

    movs = {os.path.splitext(n)[0]: os.path.join(a.photos, n)
            for n in os.listdir(a.photos) if n.lower().endswith(".mov")}
    live_dir = os.path.join(a.out, "img", "live")
    os.makedirs(live_dir, exist_ok=True)
    pj = os.path.join(a.out, "data", "photos.json")
    with open(pj) as f:
        photos = json.load(f)

    wanted, total = set(), 0
    for p in photos:
        stem = os.path.splitext(os.path.basename(p["file"]))[0]
        p.pop("live", None)
        if stem not in movs:
            print(f"no clip: {stem}")
            continue
        dst = os.path.join(live_dir, stem + ".mp4")
        wanted.add(stem + ".mp4")
        if a.force or not os.path.exists(dst):
            print(f"encoding {stem}", flush=True)
            encode(movs[stem], dst, a.width, a.crf)
        total += os.path.getsize(dst)
        p["live"] = f"img/live/{stem}.mp4"

    for n in os.listdir(live_dir):  # drop clips of photos no longer published
        if n not in wanted:
            os.remove(os.path.join(live_dir, n))
            print(f"removed stale clip: {n}")
    with open(pj, "w") as f:
        json.dump(photos, f, indent=1)
    print(f"clips: {len(wanted)} of {len(photos)} photos, {total / 1048576:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
