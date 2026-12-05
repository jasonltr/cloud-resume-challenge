#!/usr/bin/env python3
"""Build a static travel page's data from Garmin GPX tracks and iPhone photos.

Two modes:

  # 1. Inspect: EXIF check + clock-offset analysis. Writes nothing.
  python tools/build_trip.py --out docs/travels/emei-2026 \
      --gpx day1.gpx --gpx day2.gpx --photos ~/emei-photos --report

  # 2. Build: writes data/route.geojson, data/photos.json, img/full, img/thumb.
  python tools/build_trip.py --out docs/travels/emei-2026 \
      --gpx day1.gpx --gpx day2.gpx --photos ~/emei-photos --offset-sec 0

Needs: pillow, pillow-heif (only when --photos is given).

Privacy: each track has --trim-m metres cut from both ends (override per day
with --trim DAY:START_M:END_M, e.g. --trim 2:500:0 keeps a public summit end),
published images are re-encoded with no EXIF at all, and the build refuses to
publish a photo whose GPS lies within a trimmed end unless it is --snap'ped onto
the trimmed route (or left out).

Curate with --picks FILE: one IMG number or filename per line, '#' comments.
"""
import argparse
import json
import math
import os
import shutil
import statistics
import sys
import xml.etree.ElementTree as ET
from bisect import bisect_left
from datetime import datetime, timedelta, timezone

NS = {"g": "http://www.topografix.com/GPX/1/1"}
PHOTO_EXT = {".heic", ".heif", ".jpg", ".jpeg", ".png"}


# --------------------------------------------------------------------- geo
def haversine(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def parse_gpx(path):
    """Return [(epoch_s, lat, lon, ele)] sorted by time."""
    root = ET.parse(path).getroot()
    pts = []
    for tp in root.iterfind(".//g:trkpt", NS):
        t = tp.find("g:time", NS)
        if t is None:
            continue
        e = tp.find("g:ele", NS)
        ts = datetime.fromisoformat(t.text.replace("Z", "+00:00")).timestamp()
        pts.append((ts, float(tp.get("lat")), float(tp.get("lon")),
                    float(e.text) if e is not None else None))
    pts.sort()
    return pts


def cumulative(pts):
    d, out = 0.0, [0.0]
    for a, b in zip(pts, pts[1:]):
        d += haversine(a[1], a[2], b[1], b[2])
        out.append(d)
    return out


def trim(pts, start_m, end_m):
    cum = cumulative(pts)
    total = cum[-1]
    i = bisect_left(cum, start_m)
    j = bisect_left(cum, total - end_m) - 1 if end_m > 0 else len(pts) - 1
    if j <= i:
        raise SystemExit(f"track too short to trim {start_m} + {end_m} m")
    return pts[i:j + 1], cum[i], total - cum[j]


def gain(pts, threshold=3.0):
    """Elevation gain with hysteresis, so GPS noise doesn't count as climbing."""
    up, ref = 0.0, None
    for p in pts:
        if p[3] is None:
            continue
        if ref is None:
            ref = p[3]
        elif p[3] - ref >= threshold:
            up += p[3] - ref
            ref = p[3]
        elif ref - p[3] >= threshold:
            ref = p[3]
    return up


def interpolate(pts, ts):
    times = [p[0] for p in pts]
    i = bisect_left(times, ts)
    if i == 0:
        return pts[0][1], pts[0][2]
    if i >= len(pts):
        return pts[-1][1], pts[-1][2]
    a, b = pts[i - 1], pts[i]
    f = (ts - a[0]) / (b[0] - a[0]) if b[0] != a[0] else 0
    return a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2])


# ------------------------------------------------------------------ photos
def open_image(path):
    from PIL import Image
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    return Image.open(path)


def dms(v, ref):
    d, m, s = (float(x) for x in v)
    x = d + m / 60 + s / 3600
    return -x if ref in ("S", "W") else x


def read_exif(path, default_tz_h):
    im = open_image(path)
    ex = im.getexif()
    ifd = ex.get_ifd(0x8769)
    gps = ex.get_ifd(0x8825)
    info = {"path": path, "name": os.path.basename(path),
            "has_gps": False, "has_dto": False, "has_offset": False,
            "lat": None, "lon": None, "utc": None, "tz_assumed": False}
    try:
        if gps and 2 in gps and 4 in gps:
            info["lat"] = dms(gps[2], gps.get(1, "N"))
            info["lon"] = dms(gps[4], gps.get(3, "E"))
            info["has_gps"] = True
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    dto = ifd.get(36867) or ex.get(306)
    off = ifd.get(36881)
    if dto:
        info["has_dto"] = bool(ifd.get(36867))
        naive = datetime.strptime(dto.strip(), "%Y:%m:%d %H:%M:%S")
        if off:
            info["has_offset"] = True
            sign = -1 if off.startswith("-") else 1
            hh, mm = off.lstrip("+-").split(":")
            tz = timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))
        else:
            tz = timezone(timedelta(hours=default_tz_h))
            info["tz_assumed"] = True
        info["utc"] = naive.replace(tzinfo=tz).timestamp()
    return info


def nearest_point(pts, lat, lon):
    best = min(pts, key=lambda p: haversine(lat, lon, p[1], p[2]))
    return best, haversine(lat, lon, best[1], best[2])


def fmt(ts, tz_h):
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=tz_h))).strftime("%m-%d %H:%M:%S")


def save_web(im, dest, long_edge, quality, max_bytes=None):
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((long_edge, long_edge))
    # No exif= argument: Pillow writes the pixels only, so GPS/EXIF is dropped.
    while True:
        im.save(dest, "JPEG", quality=quality, optimize=True, progressive=True)
        if not max_bytes or os.path.getsize(dest) <= max_bytes or quality <= 60:
            return im.size
        quality -= 4


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--gpx", action="append", required=True, help="one per day, in order")
    ap.add_argument("--photos")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--offset-sec", type=float, help="seconds to ADD to photo clocks (required to build photos)")
    ap.add_argument("--trim-m", type=float, default=400)
    ap.add_argument("--tz-hours", type=float, default=8, help="trip local UTC offset")
    ap.add_argument("--trim", action="append", default=[], metavar="DAY:START_M:END_M",
                    help="per-day trim override, e.g. 1:0:500")
    ap.add_argument("--exclude", action="append", default=[], help="photo filename to leave out")
    ap.add_argument("--picks", help="file listing the photos to publish (IMG numbers or filenames)")
    ap.add_argument("--snap", action="append", default=[],
                    help="photo filename to pin on the nearest point of the trimmed route instead of its GPS")
    a = ap.parse_args()
    trims = {}
    for t in a.trim:
        dn, m0, m1 = t.split(":")
        trims[int(dn)] = (float(m0), float(m1))

    days = [parse_gpx(p) for p in a.gpx]
    all_pts = sorted(p for d in days for p in d)
    tz = timezone(timedelta(hours=a.tz_hours))

    photos = []
    if a.photos:
        files = sorted(f for f in os.listdir(a.photos) if os.path.splitext(f)[1].lower() in PHOTO_EXT)
        photos = [read_exif(os.path.join(a.photos, f), a.tz_hours) for f in files]
        photos = [p for p in photos if p["name"] not in a.exclude]
        if a.picks:
            want = set()
            for line in open(a.picks):
                tok = line.split("#")[0].strip()
                if tok:
                    want.add(tok.upper() if not tok.isdigit() else tok)
            match = lambda n: n.upper() in want or os.path.splitext(n)[0].split("_")[-1] in want
            have = {os.path.splitext(p["name"])[0].split("_")[-1] for p in photos} | {p["name"].upper() for p in photos}
            missing = want - have
            if missing:
                sys.exit(f"--picks lists photos that were not found: {sorted(missing)}")
            photos = [p for p in photos if match(p["name"])]

    if a.report:
        report(days, all_pts, photos, a)
        return

    if photos and a.offset_sec is None:
        sys.exit("--offset-sec is required when building with photos (run --report first)")

    os.makedirs(os.path.join(a.out, "data"), exist_ok=True)

    # ---- trim each day
    trimmed, cuts, private_ends = [], [], []
    for n, d in enumerate(days, 1):
        m0, m1 = trims.get(n, (a.trim_m, a.trim_m))
        t, cut0, cut1 = trim(d, m0, m1)
        trimmed.append(t)
        cuts.append((cut0, cut1))
        if m0 > 0:
            private_ends.append((d[0][1], d[0][2], m0, f"day {n} start"))
        if m1 > 0:
            private_ends.append((d[-1][1], d[-1][2], m1, f"day {n} end"))
    all_trim = sorted(p for d in trimmed for p in d)
    dates = [datetime.fromtimestamp(d[0][0], tz).date() for d in days]

    # ---- place photos (before writing the route: photos extend each day's timeline)
    placed, skipped = [], []
    for p in sorted(photos, key=lambda p: p["utc"] or 0):
        if p["utc"] is None:
            skipped.append((p["name"], "no capture time"))
            continue
        ts = p["utc"] + a.offset_sec
        in_track = next((i + 1 for i, d in enumerate(days) if d[0][0] <= ts <= d[-1][0]), None)
        same_date = next((i + 1 for i, dt in enumerate(dates) if datetime.fromtimestamp(ts, tz).date() == dt), None)
        day = in_track or same_date
        if p["has_gps"] and p["name"] in a.snap:
            best, _ = nearest_point(all_trim, p["lat"], p["lon"])
            lat, lon, est = best[1], best[2], True
        elif p["has_gps"]:
            lat, lon, est = p["lat"], p["lon"], False
            for elat, elon, r, label in private_ends:
                dist = haversine(lat, lon, elat, elon)
                if dist < r:
                    sys.exit(f"{p['name']} is {dist:.0f} m from the trimmed {label}: "
                             f"--snap it onto the route or leave it out")
        elif in_track:
            # Interpolate on the trimmed track so estimates never land in the trimmed zone.
            lat, lon = interpolate(all_trim, ts)
            est = True
        else:
            skipped.append((p["name"], "no GPS and outside the track times"))
            continue
        placed.append((p, ts, lat, lon, est, day))

    # ---- route; each day's timeline spans the track plus that day's photos
    feats = []
    for n, (t, (cut0, cut1)) in enumerate(zip(trimmed, cuts), 1):
        cum = cumulative(t)
        start_local = datetime.fromtimestamp(t[0][0], tz)
        pts_ts = [ts for (_, ts, _, _, _, day) in placed if day == n]
        span = [min([t[0][0]] + [x - 120 for x in pts_ts]), max([t[-1][0]] + [x + 120 for x in pts_ts])]
        feats.append({
            "type": "Feature",
            "properties": {
                "day": n,
                "date": start_local.strftime("%Y-%m-%d"),
                "times": [int(p[0]) for p in t],
                "dist": [round(c) for c in cum],
                "distance_m": round(cum[-1]),
                "gain_m": round(gain(t)),
                "trimmed_start_m": round(cut0),
                "trimmed_end_m": round(cut1),
                "timeline": [int(span[0]), int(span[1])],
            },
            "geometry": {"type": "LineString",
                         "coordinates": [[round(p[2], 6), round(p[1], 6), round(p[3] or 0, 1)] for p in t]},
        })
        print(f"day {n} {start_local:%Y-%m-%d}: {len(t)} pts, {cum[-1]/1000:.2f} km, "
              f"+{gain(t):.0f} m, trimmed {cut0:.0f} m start / {cut1:.0f} m end, "
              f"timeline {fmt(span[0], a.tz_hours)} → {fmt(span[1], a.tz_hours)}")
    with open(os.path.join(a.out, "data", "route.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "tz_offset_hours": a.tz_hours, "features": feats},
                  f, separators=(",", ":"))

    # ---- web images (no EXIF)
    out = []
    if photos:
        full_dir, thumb_dir = os.path.join(a.out, "img", "full"), os.path.join(a.out, "img", "thumb")
        for d in (full_dir, thumb_dir):
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)
        for p, ts, lat, lon, est, day in placed:
            stem = os.path.splitext(p["name"])[0]
            w, h = save_web(open_image(p["path"]), os.path.join(full_dir, stem + ".jpg"), 1600, 82, max_bytes=400_000)
            save_web(open_image(p["path"]), os.path.join(thumb_dir, stem + ".jpg"), 320, 75)
            out.append({
                "file": f"img/full/{stem}.jpg", "thumb": f"img/thumb/{stem}.jpg",
                "time_utc": datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z"),
                "time_local": datetime.fromtimestamp(ts, tz).isoformat(),
                "ts": int(ts), "lat": round(lat, 5), "lon": round(lon, 5),
                "estimated": est, "day": day, "w": w, "h": h,
            })
        for name, why in skipped:
            print(f"left out: {name} ({why})")
        est = [o["file"] for o in out if o["estimated"]]
        print(f"photos: {len(out)} published, {len(est)} estimated/snapped, {len(skipped)} left out")
        for e in est:
            print(f"  estimated/snapped: {e}")
    with open(os.path.join(a.out, "data", "photos.json"), "w") as f:
        json.dump(out, f, indent=1)


def report(days, all_pts, photos, a):
    print("== Tracks")
    for n, d in enumerate(days, 1):
        print(f"  day {n}: {fmt(d[0][0], a.tz_hours)} → {fmt(d[-1][0], a.tz_hours)} local, "
              f"{len(d)} pts, {cumulative(d)[-1]/1000:.2f} km")
    if not photos:
        print("no photos given")
        return

    print(f"\n== EXIF check ({len(photos)} photos)")
    print(f"  {'file':<22} {'GPS':<4} {'DTO':<4} {'Offset':<7} local time")
    for p in photos:
        yn = lambda b: "yes" if b else "NO"
        print(f"  {p['name']:<22} {yn(p['has_gps']):<4} {yn(p['has_dto']):<4} {yn(p['has_offset']):<7} "
              f"{fmt(p['utc'], a.tz_hours)}{'  (UTC+%g assumed)' % a.tz_hours if p['tz_assumed'] else ''}")
    n_gps = sum(p["has_gps"] for p in photos)
    print(f"  → {n_gps}/{len(photos)} with GPS, {sum(p['has_dto'] for p in photos)} with DateTimeOriginal, "
          f"{sum(p['has_offset'] for p in photos)} with OffsetTimeOriginal")
    if n_gps == 0:
        print("  !! No photo has GPS. They were probably exported without location data "
              "(Telegram/WhatsApp strip it; use AirDrop, iCloud or a cable).")

    # Only photos taken while a track was recording, matched against that track's points within
    # ±SEARCH s of the photo time. A global nearest-point search matches photos taken after the
    # track ended (or on a path walked twice) to the wrong pass and skews the median badly.
    SEARCH = 1800
    print(f"\n== Clock offset (photos inside track times; closest point within ±{SEARCH//60} min → compare times)")
    print(f"  {'file':<22} {'photo time':<15} {'track time':<15} {'Δ track−photo':>14} {'dist':>7}")
    deltas = []
    for p in photos:
        if not (p["has_gps"] and p["utc"]):
            continue
        d = next((d for d in days if d[0][0] - SEARCH <= p["utc"] <= d[-1][0] + SEARCH), None)
        win = [q for q in d if abs(q[0] - p["utc"]) <= SEARCH] if d else []
        if not win:
            continue
        best, dist = nearest_point(win, p["lat"], p["lon"])
        delta = best[0] - p["utc"]
        on = dist <= 50
        if on:
            deltas.append(delta)
        print(f"  {p['name']:<22} {fmt(p['utc'], a.tz_hours):<15} {fmt(best[0], a.tz_hours):<15} "
              f"{delta:>+13.0f}s {dist:>6.0f}m{'' if on else '  (off route, ignored)'}")
    if deltas:
        med = statistics.median(deltas)
        spread = statistics.median(abs(d - med) for d in deltas)
        print(f"  median Δ {med:+.0f}s ({med/60:+.1f} min), typical spread ±{spread:.0f}s over {len(deltas)} photos")
        print("  Note: on a route you walk back over, the closest point can be the wrong pass.")

    print(f"\n== Privacy: photos within {a.trim_m:.0f} m of a track start/end (hotel/home?)")
    ends = [(d[0][1], d[0][2]) for d in days] + [(d[-1][1], d[-1][2]) for d in days]
    hits = [p for p in photos if p["has_gps"] and
            min(haversine(p["lat"], p["lon"], *e) for e in ends) < a.trim_m]
    for p in hits:
        print(f"  {p['name']}")
    if not hits:
        print("  none")

    outside = [p["name"] for p in photos if p["utc"] and not any(d[0][0] <= p["utc"] <= d[-1][0] for d in days)]
    print(f"\n== Photos outside the track times (before offset): {len(outside)}")
    for n in outside:
        print(f"  {n}")


if __name__ == "__main__":
    main()
