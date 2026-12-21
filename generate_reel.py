#!/usr/bin/env python3
"""
Error Fares India (@errorfaresindia) — Automated 15s Portrait Reel Creator & Meta Publisher
Fetches live deals from https://errorfares.pages.dev/api/v1/deals.bin (14-byte wire format),
renders an animated 1080x1920 editorial boarding-pass Reel with FFmpeg, generates dedicated
Facebook & Instagram captions, and publishes via the Official Meta Graph API.
"""

import argparse
import datetime
import json
import math
import os
import struct
import subprocess
import sys
import time
import urllib.parse
import wave
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

SITE_URL = "https://errorfares.pages.dev"
BRAND_NAME = "ERROR FARES INDIA"
IG_HANDLE = "@errorfaresindia"
GRAPH_API = "https://graph.facebook.com/v21.0"
POSTED_DB = Path("posted_deals.json")
OUT_DIR = Path("out_reel")

CITY_NAMES = {
    "BLR": "Bengaluru", "MAA": "Chennai", "HYD": "Hyderabad",
    "DEL": "New Delhi", "BOM": "Mumbai", "CCU": "Kolkata", "COK": "Kochi",
    "BKK": "Bangkok", "DMK": "Bangkok (DMK)", "HKT": "Phuket",
    "NRT": "Tokyo (Narita)", "HND": "Tokyo (Haneda)", "KIX": "Osaka, Japan",
    "DPS": "Bali", "KUL": "Kuala Lumpur", "CMB": "Colombo",
    "SIN": "Singapore", "HAN": "Hanoi", "SGN": "Ho Chi Minh City",
}

EPOCH_2025 = datetime.date(2025, 1, 1)


def find_font(candidates):
    for p in candidates:
        if os.path.exists(p):
            return p
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


FONT_SERIF_BOLD = find_font([
    "/usr/share/fonts/truetype/remy-style-packs/CormorantGaramond-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
])
FONT_SANS_BOLD = find_font([
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
])
FONT_SANS_REG = find_font([
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
])


def epoch_days_to_date(days: int) -> datetime.date:
    # Matches flight_deals_app.html epochDaysToIso (days since 2025-01-01 or 1970-01-01)
    if days > 15000:
        return datetime.date(1970, 1, 1) + datetime.timedelta(days=days)
    return EPOCH_2025 + datetime.timedelta(days=days)


def fetch_live_deals():
    d_res = requests.get(f"{SITE_URL}/api/v1/dictionary.json", timeout=20)
    d_res.raise_for_status()
    dct = d_res.json()
    airports = dct.get("airports", [])
    carriers = dct.get("carriers", [])
    baselines = dct.get("baselines", {})

    b_res = requests.get(f"{SITE_URL}/api/v1/deals.bin?limit=500", timeout=20)
    b_res.raise_for_status()
    buf = b_res.content
    stride = 14 if len(buf) % 14 == 0 else 12
    n = len(buf) // stride

    deals = []
    for i in range(n):
        off = i * stride
        orig = airports[buf[off]] if buf[off] < len(airports) else "BLR"
        entry = airports[buf[off + 1]] if buf[off + 1] < len(airports) else "BKK"
        exit_c = airports[buf[off + 2]] if buf[off + 2] < len(airports) else entry
        dep_days = struct.unpack_from(">H", buf, off + 3)[0]
        stay_nights = buf[off + 5]
        c_out = carriers[buf[off + 6]] if buf[off + 6] < len(carriers) else "Multiple Airlines"
        c_in = carriers[buf[off + 7]] if buf[off + 7] < len(carriers) else c_out
        flags = buf[off + 8]
        price_2pax = struct.unpack_from(">H", buf, off + 9)[0] * 100
        disc_int = buf[off + 11]

        is_ow = stay_nights == 0
        is_oj = (not is_ow) and (bool((flags >> 5) & 1) or (entry != exit_c))
        bag_code = (flags >> 3) & 0x03

        dep_dt = epoch_days_to_date(dep_days)
        ret_dt = dep_dt if is_ow else dep_dt + datetime.timedelta(days=stay_nights)

        if is_ow:
            route = f"{orig}->{entry}"
            b_out = baselines.get(f"{orig}-{entry}", {})
            b_in = baselines.get(f"{entry}-{orig}", {})
            med_2pax = b_out.get("out_ow") or b_in.get("in_ow") or int(price_2pax / max(0.15, 1 - disc_int / 100))
        elif is_oj:
            route = f"{orig}-{entry}/{exit_c}"
            m1 = baselines.get(f"{orig}-{entry}", {}).get("median", 80000)
            m2 = baselines.get(f"{orig}-{exit_c}", {}).get("median", 80000)
            med_2pax = (m1 + m2) // 2
        else:
            route = f"{orig}-{entry}"
            med_2pax = baselines.get(route, {}).get("median") or int(price_2pax / max(0.15, 1 - disc_int / 100))

        price_pp = price_2pax // 2
        regular_pp = max(price_pp + 1000, med_2pax // 2)
        savings_pp = max(0, regular_pp - price_pp)
        trip_type = "ONE-WAY DEAL" if is_ow else ("OPEN-JAW DEAL" if is_oj else "ROUND-TRIP DEAL")
        if disc_int >= 40:
            trip_type = "ONE-WAY ERROR FARE" if is_ow else "ERROR FARE ALERT"

        date_str = dep_dt.strftime("%d %b %Y") if is_ow else f"{dep_dt.strftime('%d %b')} – {ret_dt.strftime('%d %b %Y')}"
        airline = c_out if (is_ow or c_out == c_in) else f"{c_out} / {c_in}"
        if len(airline) > 26:
            airline = c_out[:24]

        bag_add_pp = 2500 if is_ow else 5000
        baggage = "Checked bag included" if bag_code == 2 else f"Cabin bag · ~₹{price_pp + bag_add_pp:,} w/ 20kg"

        if is_ow:
            q = f"One way flights from {orig} to {entry} on {dep_dt.isoformat()}"
        else:
            q = f"Flights from {orig} to {entry} on {dep_dt.isoformat()} returning {ret_dt.isoformat()}"
        gflights_url = f"https://www.google.com/travel/flights?q={urllib.parse.quote_plus(q)}&curr=INR&gl=IN&hl=en"

        deal_id = f"{route}|{dep_dt.isoformat()}|{stay_nights}|{price_pp}"
        deals.append({
            "id": deal_id,
            "origin": orig,
            "origin_city": CITY_NAMES.get(orig, orig),
            "dest": entry,
            "dest_city": CITY_NAMES.get(entry, entry),
            "route": route,
            "trip_type": trip_type,
            "price_pp": price_pp,
            "regular_pp": regular_pp,
            "savings_pp": savings_pp,
            "discount_pct": disc_int,
            "dates": date_str,
            "airline": airline,
            "baggage": baggage,
            "gflights_url": gflights_url,
            "is_ow": is_ow,
        })

    deals.sort(key=lambda d: (d["discount_pct"], d["savings_pp"]), reverse=True)
    return deals


def ease_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def ease_out_back(x):
    x = max(0.0, min(1.0, x))
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * ((x - 1) ** 3) + c1 * ((x - 1) ** 2)


def generate_audio(wav_path: Path, dur: float = 15.0):
    sr = 44100
    n_samples = int(sr * dur)
    freqs = [261.63, 329.63, 392.00, 493.88]
    with wave.open(str(wav_path), "w") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sr
            env = min(1.0, t / 0.6) * min(1.0, (dur - t) / 0.8)
            pulse = 0.75 + 0.25 * math.sin(2 * math.pi * 1.0 * t)
            pad = sum(math.sin(2 * math.pi * f * t) for f in freqs) / len(freqs) * 0.14 * env * pulse
            ping = 0.0
            for pt, pf in [(0.15, 880.0), (0.30, 1174.66), (3.4, 1046.50)]:
                dt = t - pt
                if 0.0 <= dt < 0.45:
                    ping += math.sin(2 * math.pi * pf * dt) * math.exp(-dt * 9.0) * 0.22
            val = max(-0.95, min(0.95, pad + ping))
            s = int(val * 32767)
            frames += struct.pack("<hh", s, s)
        wf.writeframes(bytes(frames))


def render_reel(deal: dict, mp4_path: Path):
    w, h, fps, dur = 1080, 1920, 30, 15.0
    total_frames = int(fps * dur)

    bg_top, bg_bot = (15, 92, 88), (10, 58, 56)
    paper, ink, muted = (250, 249, 246), (24, 34, 34), (102, 114, 114)
    teal, terra, line = (15, 92, 88), (184, 74, 39), (226, 222, 214)

    f_badge = ImageFont.truetype(FONT_SANS_BOLD, 31)
    f_brand = ImageFont.truetype(FONT_SANS_BOLD, 30)
    f_iata = ImageFont.truetype(FONT_SANS_BOLD, 112)
    f_city = ImageFont.truetype(FONT_SANS_REG, 34)
    f_hook = ImageFont.truetype(FONT_SERIF_BOLD, 74)
    f_price = ImageFont.truetype(FONT_SANS_BOLD, 124)
    f_per = ImageFont.truetype(FONT_SANS_REG, 34)
    f_reg = ImageFont.truetype(FONT_SANS_REG, 44)
    f_save = ImageFont.truetype(FONT_SANS_BOLD, 34)
    f_lbl = ImageFont.truetype(FONT_SANS_BOLD, 25)
    f_val = ImageFont.truetype(FONT_SANS_BOLD, 34)
    f_cta_big = ImageFont.truetype(FONT_SERIF_BOLD, 56)
    f_cta_url = ImageFont.truetype(FONT_SANS_BOLD, 42)
    f_cta_sub = ImageFont.truetype(FONT_SANS_REG, 30)

    bg_base = Image.new("RGB", (w, h))
    dbg = ImageDraw.Draw(bg_base)
    for y in range(h):
        p = y / h
        dbg.line([(0, y), (w, y)], fill=(
            int(bg_top[0] * (1 - p) + bg_bot[0] * p),
            int(bg_top[1] * (1 - p) + bg_bot[1] * p),
            int(bg_top[2] * (1 - p) + bg_bot[2] * p),
        ))
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for rad in (260, 460, 680, 920):
        od.ellipse((w // 2 - rad, 420 - rad, w // 2 + rad, 420 + rad), outline=(250, 249, 246, 18), width=2)
    bg_base = Image.alpha_composite(bg_base.convert("RGBA"), ov).convert("RGB")

    def measure(draw, text, font):
        b = draw.textbbox((0, 0), text, font=font)
        return b[2] - b[0], b[3] - b[1]

    def draw_centered(draw, y, text, font, fill):
        tw, th = measure(draw, text, font)
        draw.text(((w - tw) // 2, y), text, font=font, fill=fill)
        return tw, th

    tmp = ImageDraw.Draw(bg_base)
    pill_text = f"●  {deal['discount_pct']}% OFF  ·  {deal['trip_type']}"
    pill_tw, _ = measure(tmp, pill_text, f_badge)
    save_text = f"YOU SAVE ₹{deal['savings_pp']:,} / PERSON"
    save_tw, _ = measure(tmp, save_text, f_save)
    orig_tw, _ = measure(tmp, deal["origin"], f_iata)
    dest_tw, _ = measure(tmp, deal["dest"], f_iata)

    wav_path = mp4_path.with_suffix(".wav")
    generate_audio(wav_path, dur)

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "-",
        "-i", str(wav_path),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart",
        str(mp4_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    for fi in range(total_frames):
        t = fi / fps
        img = bg_base.copy()
        draw = ImageDraw.Draw(img)

        draw_centered(draw, 145, BRAND_NAME, f_brand, (210, 228, 226))

        pill_p = ease_out_back((t - 0.1) / 0.5)
        if pill_p > 0:
            ps = 1.0 + 0.02 * math.sin(2 * math.pi * 1.5 * t)
            pw = int((pill_tw + 88) * min(1.0, pill_p) * ps)
            ph = int(74 * min(1.0, pill_p) * ps)
            px0, py0 = (w - pw) // 2, 215 - (ph - 74) // 2
            draw.rounded_rectangle([px0, py0, px0 + pw, py0 + ph], radius=37, fill=terra)
            if pill_p > 0.7:
                draw_centered(draw, 234, pill_text, f_badge, paper)

        hook_p = ease_out_cubic((t - 0.35) / 0.55)
        if hook_p > 0:
            draw_centered(draw, int(332 + (1 - hook_p) * 35), f"{deal['origin_city']} to {deal['dest_city']}", f_hook, paper)

        card_p = ease_out_cubic((t - 0.45) / 0.75)
        card_y = int(465 + (1 - card_p) * 900)
        cx0, cx1, cy0, cy1 = 76, w - 76, card_y, card_y + 1015

        if card_p > 0:
            draw.rounded_rectangle([cx0 + 8, cy0 + 18, cx1 + 8, cy1 + 18], radius=44, fill=(8, 42, 40))
            draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=44, fill=paper)
            draw.rounded_rectangle([cx0, cy0, cx1, cy0 + 18], radius=12, fill=terra)

            draw.text((cx0 + 64, cy0 + 70), deal["origin"], font=f_iata, fill=teal)
            draw.text((cx1 - 64 - dest_tw, cy0 + 70), deal["dest"], font=f_iata, fill=teal)
            draw.text((cx0 + 68, cy0 + 202), deal["origin_city"], font=f_city, fill=muted)
            dc_w, _ = measure(draw, deal["dest_city"], f_city)
            draw.text((cx1 - 68 - dc_w, cy0 + 202), deal["dest_city"], font=f_city, fill=muted)

            arc_x0 = cx0 + 64 + orig_tw + 44
            arc_x1 = cx1 - 64 - dest_tw - 44
            arc_y = cy0 + 136
            for dx in range(arc_x0, arc_x1, 20):
                draw.ellipse([dx - 3, arc_y - 3, dx + 3, arc_y + 3], fill=line)
            fly_p = ease_out_cubic(((t - 1.0) % 4.0) / 2.2) if t >= 1.0 else 0.0
            px = int(arc_x0 + (arc_x1 - arc_x0) * min(1.0, fly_p))
            draw.line([(arc_x0, arc_y), (px, arc_y)], fill=terra, width=6)
            draw.polygon([(px + 18, arc_y), (px - 10, arc_y - 13), (px - 4, arc_y), (px - 10, arc_y + 13)], fill=terra)

            tear_y = cy0 + 292
            for dx in range(cx0 + 40, cx1 - 40, 26):
                draw.line([(dx, tear_y), (dx + 14, tear_y)], fill=line, width=4)
            draw.ellipse([cx0 - 26, tear_y - 26, cx0 + 26, tear_y + 26], fill=(12, 74, 71))
            draw.ellipse([cx1 - 26, tear_y - 26, cx1 + 26, tear_y + 26], fill=(12, 74, 71))

            reg_text = f"Usually  ₹{deal['regular_pp']:,}"
            rw, rh = draw_centered(draw, cy0 + 336, reg_text, f_reg, muted)
            strike_p = ease_out_cubic((t - 1.8) / 0.55)
            if strike_p > 0:
                sx0 = (w - rw) // 2 - 12
                sx1 = sx0 + int((rw + 24) * strike_p)
                sy = cy0 + 336 + rh // 2 + 4
                draw.line([(sx0, sy), (sx1, sy)], fill=terra, width=6)

            if ease_out_back((t - 2.2) / 0.55) > 0:
                draw_centered(draw, cy0 + 412, f"₹{deal['price_pp']:,}", f_price, ink)
                draw_centered(draw, cy0 + 558, "per person  ·  incl. taxes", f_per, muted)

            sav_p = ease_out_back((t - 3.1) / 0.5)
            if sav_p > 0:
                sw = int((save_tw + 88) * min(1.0, sav_p))
                sx0, sy0 = (w - sw) // 2, cy0 + 626
                draw.rounded_rectangle([sx0, sy0, sx0 + sw, sy0 + 72], radius=36, fill=(232, 244, 242))
                if sav_p > 0.7:
                    draw_centered(draw, sy0 + 17, save_text, f_save, teal)

            details = [
                ("TRAVEL DATE", deal["dates"], 3.8),
                ("AIRLINE", deal["airline"], 4.2),
                ("BAGGAGE", deal["baggage"], 4.6),
            ]
            draw.line([(cx0 + 60, cy0 + 738), (cx1 - 60, cy0 + 738)], fill=line, width=2)
            for idx, (lbl, val, t_start) in enumerate(details):
                dp = ease_out_cubic((t - t_start) / 0.45)
                if dp > 0:
                    ry = cy0 + 768 + idx * 78 + int((1 - dp) * 18)
                    draw.text((cx0 + 64, ry + 6), lbl, font=f_lbl, fill=muted)
                    vw, _ = measure(draw, val, f_val)
                    draw.text((cx1 - 64 - vw, ry), val, font=f_val, fill=ink)

        cta_p = ease_out_cubic((t - 5.0) / 0.6)
        if cta_p > 0:
            cta_y = int(1538 + (1 - cta_p) * 40)
            draw_centered(draw, cta_y, "Error fares vanish in hours.", f_cta_big, paper)
            uw, uh = 620, 74
            ux0, uy0 = (w - uw) // 2, cta_y + 84
            draw.rounded_rectangle([ux0, uy0, ux0 + uw, uy0 + uh], radius=37, fill=paper)
            draw_centered(draw, uy0 + 13, "errorfares.pages.dev", f_cta_url, teal)
            draw_centered(draw, uy0 + 96, f"Live booking links in bio & caption  ·  {IG_HANDLE}", f_cta_sub, (205, 224, 222))

        draw.rectangle([0, 0, int(w * (t / dur)), 10], fill=terra)
        proc.stdin.write(img.tobytes())

    proc.stdin.close()
    err = proc.stderr.read().decode(errors="ignore")
    if proc.wait() != 0:
        raise RuntimeError(f"FFmpeg failed: {err[-600:]}")
    wav_path.unlink(missing_ok=True)


def build_captions(deal: dict):
    tags = (
        f"#ErrorFaresIndia #CheapFlightsIndia #{deal['origin_city'].replace(' ', '')}Travel "
        f"#{deal['dest_city'].split(',')[0].replace(' ', '')} #FlightDeals #TravelHacksIndia #BudgetTravelIndia"
    )
    core = (
        f"✈️ {deal['origin_city']} ({deal['origin']}) → {deal['dest_city']} ({deal['dest']}) for ₹{deal['price_pp']:,}/person!\n"
        f"🔥 {deal['discount_pct']}% OFF (Usually ₹{deal['regular_pp']:,} · Save ₹{deal['savings_pp']:,}/person)\n\n"
        f"📅 Dates: {deal['dates']}\n"
        f"🛫 Airline: {deal['airline']}\n"
        f"🧳 Baggage: {deal['baggage']}\n"
    )
    fb_caption = (
        f"{core}\n"
        f"🔗 Check live availability & all 7 Indian hubs: {SITE_URL}\n"
        f"🔎 Direct Google Flights search: {deal['gflights_url']}\n\n"
        f"Prices change fast — tag your travel buddy before this fare disappears!\n\n{tags}"
    )
    ig_caption = (
        f"{core}\n"
        f"👉 Tap the link in bio ({SITE_URL}) to grab this deal & compare all 7 Indian hubs live!\n"
        f"💾 Save this Reel & share it with your travel partner before the price jumps.\n\n{tags}"
    )
    return fb_caption, ig_caption


def publish_facebook_reel(mp4_path: Path, caption: str, page_id: str, token: str):
    # Step 0: Derive Page Access Token from System User Token (required by /video_reels)
    r0 = requests.get(
        f"{GRAPH_API}/{page_id}",
        params={"fields": "access_token", "access_token": token},
        timeout=20,
    )
    r0.raise_for_status()
    page_token = r0.json().get("access_token") or token

    # Step 1: Initialize upload session
    r1 = requests.post(
        f"{GRAPH_API}/{page_id}/video_reels",
        data={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    )
    r1.raise_for_status()
    j1 = r1.json()
    video_id, upload_url = j1["video_id"], j1["upload_url"]

    # Step 2: Upload binary MP4 directly
    raw = mp4_path.read_bytes()
    r2 = requests.post(
        upload_url,
        headers={
            "Authorization": f"OAuth {page_token}",
            "offset": "0",
            "file_size": str(len(raw)),
            "Content-Type": "application/octet-stream",
        },
        data=raw,
        timeout=120,
    )
    r2.raise_for_status()

    # Step 3: Publish Reel with clickable link caption
    r3 = requests.post(
        f"{GRAPH_API}/{page_id}/video_reels",
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": page_token,
        },
        timeout=30,
    )
    r3.raise_for_status()
    print(f"[FB] Published Reel video_id={video_id}")
    return video_id


def publish_instagram_reel(public_video_url: str, caption: str, ig_user_id: str, token: str):
    # Step 1: Create REELS media container
    r1 = requests.post(
        f"{GRAPH_API}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": public_video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": token,
        },
        timeout=30,
    )
    r1.raise_for_status()
    container_id = r1.json()["id"]

    # Step 2: Poll until Meta finishes processing
    for _ in range(24):
        time.sleep(5)
        st = requests.get(
            f"{GRAPH_API}/{container_id}",
            params={"fields": "status_code,status", "access_token": token},
            timeout=20,
        ).json()
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code == "ERROR":
            raise RuntimeError(f"IG container processing failed: {st}")

    # Step 3: Publish
    r3 = requests.post(
        f"{GRAPH_API}/{ig_user_id}/media_publish",
        data={"creation_id": container_id, "access_token": token},
        timeout=30,
    )
    r3.raise_for_status()
    media_id = r3.json()["id"]
    print(f"[IG] Published Reel media_id={media_id}")
    return media_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-discount", type=int, default=int(os.getenv("MIN_DISCOUNT_PCT", "22")))
    ap.add_argument("--dry-run", action="store_true", help="Render video & captions without posting to Meta")
    ap.add_argument("--public-video-url", default=os.getenv("PUBLIC_VIDEO_URL", ""), help="Public HTTPS URL of MP4 for IG")
    ap.add_argument("--publish-only", action="store_true", help="Publish already-rendered out_reel/latest.mp4")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    posted = json.loads(POSTED_DB.read_text()) if POSTED_DB.exists() else {}

    if not args.publish_only:
        deals = fetch_live_deals()
        candidates = [d for d in deals if d["discount_pct"] >= args.min_discount and d["id"] not in posted]
        if not candidates:
            print(f"No new deals >= {args.min_discount}% off found. Skipping.")
            sys.exit(0)

        deal = candidates[0]
        print(f"Selected top deal: {deal['route']} ₹{deal['price_pp']:,}/pp ({deal['discount_pct']}% off)")
        mp4_path = OUT_DIR / "latest.mp4"
        render_reel(deal, mp4_path)
        fb_cap, ig_cap = build_captions(deal)
        (OUT_DIR / "caption_fb.txt").write_text(fb_cap, encoding="utf-8")
        (OUT_DIR / "caption_ig.txt").write_text(ig_cap, encoding="utf-8")
        (OUT_DIR / "deal_meta.json").write_text(json.dumps(deal, indent=2), encoding="utf-8")
        print(f"Rendered {mp4_path} ({mp4_path.stat().st_size:,} bytes)")
        if args.dry_run:
            return

    deal = json.loads((OUT_DIR / "deal_meta.json").read_text(encoding="utf-8"))
    mp4_path = OUT_DIR / "latest.mp4"
    fb_cap = (OUT_DIR / "caption_fb.txt").read_text(encoding="utf-8")
    ig_cap = (OUT_DIR / "caption_ig.txt").read_text(encoding="utf-8")

    token = os.getenv("META_ACCESS_TOKEN", "").strip()
    fb_page_id = os.getenv("FB_PAGE_ID", "").strip()
    ig_user_id = os.getenv("IG_USER_ID", "").strip()

    published_any = False
    if token and fb_page_id:
        publish_facebook_reel(mp4_path, fb_cap, fb_page_id, token)
        published_any = True
    if token and ig_user_id and args.public_video_url:
        publish_instagram_reel(args.public_video_url, ig_cap, ig_user_id, token)
        published_any = True

    if published_any:
        posted[deal["id"]] = datetime.datetime.utcnow().isoformat() + "Z"
        POSTED_DB.write_text(json.dumps(posted, indent=2), encoding="utf-8")
        print("Updated posted_deals.json")


if __name__ == "__main__":
    main()
