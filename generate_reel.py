#!/usr/bin/env python3
"""
Error Fares India (@errorfaresindia) — Automated 15s High-Urgency Portrait Reel Creator & Meta Publisher
Fetches live deals from https://errorfares.in/api/v1/deals.bin (14-byte wire format),
renders an animated 1080x1920 Obsidian + Signal Crimson + Electric Amber boarding-pass Reel with
an intro riser & beat drop (or random track from assets/music/), generates urgency-driven
Facebook & Instagram captions with targeted hashtags, and publishes via the Official Meta Graph API.
"""

import argparse
import datetime
import json
import math
import os
import random
import struct
import subprocess
import sys
import time
import urllib.parse
import wave
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

SITE_URL = "https://errorfares.in"
BRAND_NAME = "ERROR FARES INDIA"
IG_HANDLE = "@errorfaresindia"
GRAPH_API = "https://graph.facebook.com/v21.0"
POSTED_DB = Path("posted_deals.json")
OUT_DIR = Path("out_reel")
MUSIC_DIR = Path("assets/music")

CITY_NAMES = {
    "BLR": "Bengaluru", "MAA": "Chennai", "HYD": "Hyderabad",
    "DEL": "New Delhi", "BOM": "Mumbai", "CCU": "Kolkata", "COK": "Kochi",
    "BKK": "Bangkok", "DMK": "Bangkok (DMK)", "HKT": "Phuket",
    "NRT": "Tokyo (Narita)", "HND": "Tokyo (Haneda)", "KIX": "Osaka, Japan",
    "DPS": "Bali", "KUL": "Kuala Lumpur", "CMB": "Colombo",
    "SIN": "Singapore", "HAN": "Hanoi", "SGN": "Ho Chi Minh City",
}

DEST_HASHTAGS = {
    "NRT": "#JapanOnABudget #TokyoTrip",
    "HND": "#JapanOnABudget #TokyoTrip",
    "KIX": "#JapanOnABudget #OsakaJapan",
    "DPS": "#BaliDeals #BaliTrip",
    "BKK": "#ThailandDeals #BangkokTrip",
    "DMK": "#ThailandDeals #BangkokTrip",
    "HKT": "#PhuketTrip #ThailandDeals",
    "SIN": "#SingaporeTrip #SingaporeDeals",
    "KUL": "#MalaysiaTrip #KualaLumpur",
    "HAN": "#VietnamTrip #HanoiTravel",
    "SGN": "#VietnamTrip #HoChiMinh",
    "CMB": "#SriLankaTravel #Colombo",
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
        trip_type = "ONE-WAY DROP" if is_ow else ("OPEN-JAW DROP" if is_oj else "ROUND-TRIP DROP")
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


def pick_custom_music():
    if not MUSIC_DIR.exists():
        return None
    tracks = [p for p in MUSIC_DIR.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a")]
    return random.choice(tracks) if tracks else None


def generate_audio(wav_path: Path, dur: float = 15.0):
    """
    Synthesizes a 15s high-urgency track:
    - 0.00s -> 2.15s: Rising tension synth sweep + accelerating countdown ticks
    - 2.20s (exact price reveal): Heavy 808 sub-bass drop + impact snap
    - 2.20s -> 15.0s: Energetic 124 BPM bass groove + synth plucks + off-beat hats
    """
    sr = 44100
    n_samples = int(sr * dur)
    drop_t = 2.20
    beat_len = 60.0 / 124.0  # 124 BPM
    # Uplifting urgent minor->major arpeggio notes (Hz)
    arp_notes = [293.66, 349.23, 440.00, 523.25, 587.33, 523.25, 440.00, 392.00]
    rng = random.Random(42)

    with wave.open(str(wav_path), "w") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        riser_phase = 0.0
        for i in range(n_samples):
            t = i / sr
            fade_out = min(1.0, (dur - t) / 0.8)
            val = 0.0

            if t < drop_t:
                # 0.0 -> 2.2s: Exponential tension riser + accelerating tick pulse
                p = t / drop_t
                freq = 165.0 * (4.2 ** p)
                riser_phase += 2.0 * math.pi * freq / sr
                riser = (math.sin(riser_phase) + 0.35 * math.sin(2.0 * riser_phase)) * 0.22 * (0.25 + 0.75 * p)
                # Accelerating urgency ticks (4Hz -> 14Hz)
                tick_rate = 4.0 + 10.0 * (p ** 2)
                tick_pos = (t * tick_rate) % 1.0
                tick = math.sin(2.0 * math.pi * 1400.0 * tick_pos) * math.exp(-tick_pos * 28.0) * 0.20 * (0.4 + 0.6 * p)
                # Cut brief 60ms silence right before the drop for maximum punch
                if t > drop_t - 0.06:
                    riser *= 0.1
                    tick *= 0.1
                val = riser + tick
            else:
                dt_drop = t - drop_t
                # Massive 808 sub-bass drop right at t=2.20s
                if dt_drop < 0.75:
                    f_sub = 42.0 + 115.0 * math.exp(-dt_drop * 14.0)
                    sub_drop = math.sin(2.0 * math.pi * f_sub * dt_drop) * math.exp(-dt_drop * 3.8) * 0.52
                    snap = (rng.random() * 2.0 - 1.0) * math.exp(-dt_drop * 45.0) * 0.35
                    val += sub_drop + snap

                # Driving 124 BPM kick + bass groove
                b_pos = dt_drop % beat_len
                kick_f = 46.0 + 95.0 * math.exp(-b_pos * 24.0)
                kick = math.sin(2.0 * math.pi * kick_f * b_pos) * math.exp(-b_pos * 9.5) * 0.34

                # Off-beat crisp hi-hat tick
                hat_pos = (dt_drop + beat_len * 0.5) % beat_len
                hat = (rng.random() * 2.0 - 1.0) * math.exp(-hat_pos * 55.0) * 0.08 if hat_pos < 0.07 else 0.0

                # Energetic 8th-note synth pluck arpeggio
                step_len = beat_len * 0.5
                step_idx = int(dt_drop / step_len)
                step_pos = dt_drop % step_len
                note_f = arp_notes[step_idx % len(arp_notes)]
                pluck = (
                    math.sin(2.0 * math.pi * note_f * step_pos)
                    + 0.3 * math.sin(2.0 * math.pi * (note_f * 2.0) * step_pos)
                ) * math.exp(-step_pos * 10.0) * 0.14

                # Warm low-end bassline alternating D2 (73.4Hz) and A1 (55.0Hz)
                bar_idx = int(dt_drop / (beat_len * 4.0))
                bass_f = 73.42 if bar_idx % 2 == 0 else 55.00
                bass = math.sin(2.0 * math.pi * bass_f * t) * 0.15

                # CTA chime ping at t=7.2s when Share/Follow badge pops in
                cta_ping = 0.0
                if 7.2 <= t < 7.65:
                    cp = t - 7.2
                    cta_ping = math.sin(2.0 * math.pi * 1174.66 * cp) * math.exp(-cp * 10.0) * 0.18

                val += kick + hat + pluck + bass + cta_ping

            val = max(-0.92, min(0.92, val * fade_out))
            s = int(val * 32767)
            frames += struct.pack("<hh", s, s)
        wf.writeframes(bytes(frames))


def select_theme(deal: dict):
    """Picks a cohesive dark-mode urgency palette + background motif by tier/destination."""
    dest = deal["dest"]
    if deal["discount_pct"] >= 35:
        return {
            "name": "Error Fare Crimson",
            "motif": "radar",
            "bg_top": (10, 14, 23), "bg_bot": (19, 26, 41),
            "accent": (230, 57, 70), "accent_dark": (185, 28, 42),
            "highlight": (255, 183, 3), "pill_soft": (254, 243, 199), "pill_ink": (146, 64, 14),
            "card_notch": (14, 20, 32), "nudge_bg": (24, 33, 52),
        }
    if dest in ("NRT", "HND", "KIX"):
        return {
            "name": "Japan Indigo Coral",
            "motif": "diagonals",
            "bg_top": (13, 16, 36), "bg_bot": (26, 29, 61),
            "accent": (244, 63, 94), "accent_dark": (190, 18, 60),
            "highlight": (251, 191, 36), "pill_soft": (255, 241, 242), "pill_ink": (159, 18, 57),
            "card_notch": (19, 22, 48), "nudge_bg": (30, 34, 68),
        }
    if dest in ("BKK", "DMK", "HKT", "DPS"):
        return {
            "name": "Tropical Sunset",
            "motif": "arcs",
            "bg_top": (20, 15, 13), "bg_bot": (38, 25, 18),
            "accent": (234, 88, 12), "accent_dark": (194, 65, 12),
            "highlight": (251, 191, 36), "pill_soft": (255, 247, 237), "pill_ink": (154, 52, 18),
            "card_notch": (29, 20, 16), "nudge_bg": (45, 30, 22),
        }
    return {
        "name": "Asia Emerald Slate",
        "motif": "dots",
        "bg_top": (8, 20, 26), "bg_bot": (15, 38, 48),
        "accent": (16, 185, 129), "accent_dark": (5, 150, 105),
        "highlight": (250, 204, 21), "pill_soft": (236, 253, 245), "pill_ink": (6, 95, 70),
        "card_notch": (11, 29, 37), "nudge_bg": (18, 45, 56),
    }


def select_copy_variants(deal: dict):
    """Picks rotating high-urgency CTA and share-nudge headlines for variety."""
    rng = random.Random(deal["id"])
    cta_pool = [
        "AIRLINES FIX THESE IN HOURS",
        "STOP SCROLLING · FARE JUST CRASHED",
        "BOOK BEFORE THE PRICE JUMPS BACK",
        "LIVE NOW · CAN VANISH ANY MINUTE",
    ]
    if deal["price_pp"] <= 16000:
        cta_pool.insert(0, "CHEAPER THAN A GOA WEEKEND?!")
    share_pool = [
        "SEND TO YOUR TRAVEL PARTNER NOW",
        "TAG WHO YOU'RE FLYING WITH NOW",
        "DM THIS TO YOUR TRIP GROUP NOW",
    ]
    return rng.choice(cta_pool), rng.choice(share_pool)


def render_reel(deal: dict, mp4_path: Path, next_deal: dict = None):
    w, h, fps, dur = 1080, 1920, 30, 15.0
    total_frames = int(fps * dur)

    theme = select_theme(deal)
    cta_headline, share_headline = select_copy_variants(deal)
    print(f"Theme: {theme['name']} | CTA: {cta_headline}")

    bg_top, bg_bot = theme["bg_top"], theme["bg_bot"]
    paper = (255, 255, 255)
    ink = (15, 23, 42)
    muted = (100, 116, 139)
    crimson = theme["accent"]
    crimson_dark = theme["accent_dark"]
    amber = theme["highlight"]
    amber_soft = theme["pill_soft"]
    amber_ink = theme["pill_ink"]
    card_notch = theme["card_notch"]
    nudge_bg = theme["nudge_bg"]
    emerald = (5, 150, 105)
    line = (226, 232, 240)

    f_badge = ImageFont.truetype(FONT_SANS_BOLD, 30)
    f_brand = ImageFont.truetype(FONT_SANS_BOLD, 28)
    f_iata = ImageFont.truetype(FONT_SANS_BOLD, 112)
    f_city = ImageFont.truetype(FONT_SANS_REG, 34)
    f_hook = ImageFont.truetype(FONT_SANS_BOLD, 62)
    f_price = ImageFont.truetype(FONT_SANS_BOLD, 128)
    f_per = ImageFont.truetype(FONT_SANS_REG, 32)
    f_reg = ImageFont.truetype(FONT_SANS_REG, 44)
    f_save = ImageFont.truetype(FONT_SANS_BOLD, 34)
    f_lbl = ImageFont.truetype(FONT_SANS_BOLD, 24)
    f_val = ImageFont.truetype(FONT_SANS_BOLD, 34)
    f_cta_big = ImageFont.truetype(FONT_SANS_BOLD, 44)
    f_cta_url = ImageFont.truetype(FONT_SANS_BOLD, 40)
    f_nudge_top = ImageFont.truetype(FONT_SANS_BOLD, 32)
    f_nudge_sub = ImageFont.truetype(FONT_SANS_REG, 27)

    bg_base = Image.new("RGB", (w, h))
    dbg = ImageDraw.Draw(bg_base)
    for y in range(h):
        p = y / h
        dbg.line([(0, y), (w, y)], fill=(
            int(bg_top[0] * (1 - p) + bg_bot[0] * p),
            int(bg_top[1] * (1 - p) + bg_bot[1] * p),
            int(bg_top[2] * (1 - p) + bg_bot[2] * p),
        ))
    # Dynamic background geometric motif per theme
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    ar, ag, ab = crimson
    motif = theme["motif"]
    if motif == "radar":
        for rad in (240, 440, 660, 900):
            od.ellipse((w // 2 - rad, 360 - rad, w // 2 + rad, 360 + rad), outline=(ar, ag, ab, 28), width=2)
    elif motif == "diagonals":
        for offset in range(-h, w + h, 110):
            od.line([(offset, 0), (offset - 420, h)], fill=(ar, ag, ab, 22), width=2)
    elif motif == "arcs":
        for rad in (340, 560, 780, 1020):
            od.ellipse((w // 2 - rad, h - 180 - rad, w // 2 + rad, h - 180 + rad), outline=(ar, ag, ab, 28), width=3)
    else:
        for gx in range(54, w, 72):
            for gy in range(60, h, 72):
                od.ellipse((gx - 2, gy - 2, gx + 2, gy + 2), fill=(ar, ag, ab, 32))
    bg_base = Image.alpha_composite(bg_base.convert("RGBA"), ov).convert("RGB")

    def measure(draw, text, font):
        b = draw.textbbox((0, 0), text, font=font)
        return b[2] - b[0], b[3] - b[1]

    def draw_centered(draw, y, text, font, fill):
        tw, th = measure(draw, text, font)
        draw.text(((w - tw) // 2, y), text, font=font, fill=fill)
        return tw, th

    tmp = ImageDraw.Draw(bg_base)
    tier_lbl = "ERROR FARE" if deal["discount_pct"] >= 35 else ("MAJOR DROP" if deal["discount_pct"] >= 25 else "LIVE DROP")
    pill_text = f"●  {tier_lbl}  ·  {deal['discount_pct']}% OFF"
    pill_tw, _ = measure(tmp, pill_text, f_badge)
    save_text = f"YOU SAVE ₹{deal['savings_pp']:,} / PERSON"
    save_tw, _ = measure(tmp, save_text, f_save)
    orig_tw, _ = measure(tmp, deal["origin"], f_iata)
    dest_tw, _ = measure(tmp, deal["dest"], f_iata)

    custom_music = pick_custom_music()
    wav_path = mp4_path.with_suffix(".wav")
    if custom_music:
        audio_input = str(custom_music)
        audio_args = ["-stream_loop", "-1", "-i", audio_input, "-af", f"afade=t=in:st=0:d=0.3,afade=t=out:st={dur - 0.8}:d=0.8"]
        print(f"Using custom music track: {custom_music.name}")
    else:
        generate_audio(wav_path, dur)
        audio_args = ["-i", str(wav_path)]

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "-",
        *audio_args,
        "-t", str(dur),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart",
        str(mp4_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    for fi in range(total_frames):
        t = fi / fps
        img = bg_base.copy()
        draw = ImageDraw.Draw(img)

        # Top brand eyebrow
        draw_centered(draw, 118, f"{BRAND_NAME}  ·  {deal['trip_type']}", f_brand, (148, 163, 184))

        # Pulsing Signal Crimson LIVE DROP pill
        pill_p = ease_out_back((t - 0.08) / 0.45)
        if pill_p > 0:
            pulse = 1.0 + 0.03 * math.sin(2.0 * math.pi * 2.2 * t)
            pw = int((pill_tw + 88) * min(1.0, pill_p) * pulse)
            ph = int(72 * min(1.0, pill_p) * pulse)
            px0, py0 = (w - pw) // 2, 182 - (ph - 72) // 2
            draw.rounded_rectangle([px0, py0, px0 + pw, py0 + ph], radius=36, fill=crimson, outline=amber, width=3)
            if pill_p > 0.7:
                # Blinking live dot effect
                dot_text = pill_text if int(t * 2.5) % 2 == 0 else pill_text.replace("●", "○", 1)
                draw_centered(draw, 200, dot_text, f_badge, paper)

        # Bold high-contrast route hook
        hook_p = ease_out_cubic((t - 0.3) / 0.5)
        if hook_p > 0:
            draw_centered(draw, int(292 + (1 - hook_p) * 32), f"{deal['origin_city']} → {deal['dest_city']}", f_hook, paper)

        # Crisp White Boarding-Pass Card
        card_p = ease_out_cubic((t - 0.4) / 0.7)
        card_y = int(410 + (1 - card_p) * 900)
        cx0, cx1, cy0, cy1 = 72, w - 72, card_y, card_y + 980

        if card_p > 0:
            # Subtle red-tinted drop shadow
            draw.rounded_rectangle([cx0 + 6, cy0 + 16, cx1 + 6, cy1 + 16], radius=42, fill=(5, 7, 13))
            draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=42, fill=paper)
            draw.rounded_rectangle([cx0, cy0, cx1, cy0 + 20], radius=12, fill=crimson)

            # IATA codes & cities
            draw.text((cx0 + 62, cy0 + 64), deal["origin"], font=f_iata, fill=ink)
            draw.text((cx1 - 62 - dest_tw, cy0 + 64), deal["dest"], font=f_iata, fill=ink)
            draw.text((cx0 + 66, cy0 + 194), deal["origin_city"], font=f_city, fill=muted)
            dc_w, _ = measure(draw, deal["dest_city"], f_city)
            draw.text((cx1 - 66 - dc_w, cy0 + 194), deal["dest_city"], font=f_city, fill=muted)

            # Animated crimson flight arc
            arc_x0 = cx0 + 62 + orig_tw + 42
            arc_x1 = cx1 - 62 - dest_tw - 42
            arc_y = cy0 + 130
            for dx in range(arc_x0, arc_x1, 20):
                draw.ellipse([dx - 3, arc_y - 3, dx + 3, arc_y + 3], fill=line)
            fly_p = ease_out_cubic(((t - 0.9) % 3.8) / 2.0) if t >= 0.9 else 0.0
            px = int(arc_x0 + (arc_x1 - arc_x0) * min(1.0, fly_p))
            draw.line([(arc_x0, arc_y), (px, arc_y)], fill=crimson, width=6)
            draw.polygon([(px + 18, arc_y), (px - 10, arc_y - 13), (px - 4, arc_y), (px - 10, arc_y + 13)], fill=crimson)

            # Perforated boarding-pass tear line
            tear_y = cy0 + 278
            for dx in range(cx0 + 40, cx1 - 40, 26):
                draw.line([(dx, tear_y), (dx + 14, tear_y)], fill=line, width=4)
            draw.ellipse([cx0 - 26, tear_y - 26, cx0 + 26, tear_y + 26], fill=card_notch)
            draw.ellipse([cx1 - 26, tear_y - 26, cx1 + 26, tear_y + 26], fill=card_notch)

            # Regular price + aggressive crimson strike-through right before beat drop
            reg_text = f"Usually  ₹{deal['regular_pp']:,}"
            rw, rh = draw_centered(draw, cy0 + 318, reg_text, f_reg, muted)
            strike_p = ease_out_cubic((t - 1.65) / 0.45)
            if strike_p > 0:
                sx0 = (w - rw) // 2 - 14
                sx1 = sx0 + int((rw + 28) * strike_p)
                sy = cy0 + 318 + rh // 2 + 4
                draw.line([(sx0, sy), (sx1, sy)], fill=crimson, width=7)

            # Price slams in with subtle beat-drop lift at t = 2.20s
            price_p = ease_out_back((t - 2.20) / 0.45)
            if price_p > 0:
                pop_y = int(cy0 + 390 + (1.0 - min(1.12, price_p)) * 28)
                draw_centered(draw, pop_y, f"₹{deal['price_pp']:,}", f_price, crimson_dark if t < 2.75 else ink)
                draw_centered(draw, cy0 + 534, "per person  ·  incl. taxes", f_per, muted)

            # Electric Amber Savings Pill
            sav_p = ease_out_back((t - 2.95) / 0.48)
            if sav_p > 0:
                sw = int((save_tw + 88) * min(1.0, sav_p))
                sx0, sy0 = (w - sw) // 2, cy0 + 596
                draw.rounded_rectangle([sx0, sy0, sx0 + sw, sy0 + 72], radius=36, fill=amber_soft, outline=amber, width=3)
                if sav_p > 0.7:
                    draw_centered(draw, sy0 + 16, save_text, f_save, amber_ink)

            # Flight metadata rows
            details = [
                ("TRAVEL DATES", deal["dates"], 3.6),
                ("AIRLINE", deal["airline"], 4.0),
                ("BAGGAGE", deal["baggage"], 4.4),
            ]
            draw.line([(cx0 + 58, cy0 + 706), (cx1 - 58, cy0 + 706)], fill=line, width=2)
            for idx, (lbl, val, t_start) in enumerate(details):
                dp = ease_out_cubic((t - t_start) / 0.42)
                if dp > 0:
                    ry = cy0 + 734 + idx * 76 + int((1 - dp) * 16)
                    draw.text((cx0 + 62, ry + 6), lbl, font=f_lbl, fill=muted)
                    vw, _ = measure(draw, val, f_val)
                    val_color = emerald if (idx == 2 and "included" in val.lower()) else ink
                    draw.text((cx1 - 62 - vw, ry), val, font=f_val, fill=val_color)

        # Urgency CTA Block (t = 4.9s+)
        cta_p = ease_out_cubic((t - 4.9) / 0.55)
        if cta_p > 0:
            cta_y = int(1432 + (1 - cta_p) * 38)
            draw_centered(draw, cta_y, cta_headline, f_cta_big, amber)
            uw, uh = 620, 72
            ux0, uy0 = (w - uw) // 2, cta_y + 68
            draw.rounded_rectangle([ux0, uy0, ux0 + uw, uy0 + uh], radius=36, fill=paper)
            draw_centered(draw, uy0 + 14, "errorfares.in", f_cta_url, ink)

        # Share with travel partner (7.2s-11.2s) -> Next Reel Anticipation Teaser (11.2s-15.0s)
        nudge_p = ease_out_back((t - 7.2) / 0.55)
        if nudge_p > 0:
            ny = int(1602 + (1 - min(1.0, nudge_p)) * 45)
            nx0, nx1 = 84, w - 84
            n_outline = amber if int(t * 2.0) % 2 == 0 else crimson
            draw.rounded_rectangle([nx0, ny, nx1, ny + 122], radius=28, fill=nudge_bg, outline=n_outline, width=3)
            if next_deal and t >= 11.2:
                teaser_route = f"NEXT REEL: {next_deal['origin_city']} → {next_deal['dest_city']} ({next_deal['discount_pct']}% OFF)"
                if len(teaser_route) > 42:
                    teaser_route = f"NEXT REEL: {next_deal['origin']} → {next_deal['dest_city']} ({next_deal['discount_pct']}% OFF)"
                draw_centered(draw, ny + 20, teaser_route, f_nudge_top, amber)
                draw_centered(draw, ny + 68, f"FOLLOW {IG_HANDLE} SO YOU CATCH IT FIRST", f_nudge_sub, paper)
            else:
                draw_centered(draw, ny + 20, share_headline, f_nudge_top, paper)
                draw_centered(draw, ny + 68, f"FOLLOW {IG_HANDLE}  ·  LIKE & SAVE BEFORE IT'S GONE", f_nudge_sub, amber)

        # Top urgency countdown bar (Crimson -> Amber glow)
        bar_w = int(w * (t / dur))
        draw.rectangle([0, 0, bar_w, 12], fill=crimson)
        if bar_w > 18:
            draw.rectangle([bar_w - 18, 0, bar_w, 12], fill=amber)

        proc.stdin.write(img.tobytes())

    proc.stdin.close()
    err = proc.stderr.read().decode(errors="ignore")
    if proc.wait() != 0:
        raise RuntimeError(f"FFmpeg failed: {err[-600:]}")
    if not custom_music:
        wav_path.unlink(missing_ok=True)


def build_captions(deal: dict, next_deal: dict = None):
    orig_tag = deal["origin_city"].replace(" ", "")
    dest_extra = DEST_HASHTAGS.get(deal["dest"], f"#{deal['dest_city'].split(',')[0].replace(' ', '')}Travel")
    tags = (
        f"#ErrorFaresIndia #CheapFlightsIndia #CheapFlightsFrom{orig_tag} "
        f"{dest_extra} #FlightDealsIndia #TravelHacksIndia #BudgetTravelIndia"
    )
    core = (
        f"🚨 LIVE FARE DROP: {deal['origin_city']} ({deal['origin']}) → {deal['dest_city']} ({deal['dest']}) for ₹{deal['price_pp']:,}/person!\n"
        f"🔥 {deal['discount_pct']}% OFF (Usually ₹{deal['regular_pp']:,} · Save ₹{deal['savings_pp']:,}/person)\n\n"
        f"📅 Dates: {deal['dates']}\n"
        f"🛫 Airline: {deal['airline']}\n"
        f"🧳 Baggage: {deal['baggage']}\n"
    )
    teaser_line = (
        f"👀 Next drop coming up: {next_deal['origin_city']} → {next_deal['dest_city']} ({next_deal['discount_pct']}% off) — follow so you don't miss it!\n"
        if next_deal else ""
    )
    fb_caption = (
        f"{core}\n"
        f"⚡ Airlines pull these drops within hours — grab it before the price jumps back up!\n"
        f"🔗 Live tracker (all 7 Indian hubs): {SITE_URL}\n"
        f"🔎 Direct Google Flights search: {deal['gflights_url']}\n\n"
        f"{teaser_line}"
        f"👉 Send this to your travel partner right now, hit Like & Follow Error Fares India for daily fare alerts!\n\n{tags}"
    )
    ig_caption = (
        f"{core}\n"
        f"⚡ Airlines pull these drops within hours — tap the link in bio ({SITE_URL}) to check live availability across all 7 Indian hubs!\n\n"
        f"{teaser_line}"
        f"✈️ Send this Reel to your travel partner right now!\n"
        f"💾 Save this & Follow {IG_HANDLE} so you never miss the next price glitch.\n\n{tags}"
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
    ap.add_argument("--min-discount", type=int, default=int(os.getenv("MIN_DISCOUNT_PCT", "15")))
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
        alt = [c for c in candidates[1:] if c["dest"] != deal["dest"]]
        next_deal = alt[0] if alt else (candidates[1] if len(candidates) > 1 else None)
        print(f"Selected top deal: {deal['route']} ₹{deal['price_pp']:,}/pp ({deal['discount_pct']}% off)")
        if next_deal:
            print(f"Teasing next deal: {next_deal['route']} ({next_deal['discount_pct']}% off)")
        mp4_path = OUT_DIR / "latest.mp4"
        render_reel(deal, mp4_path, next_deal=next_deal)
        fb_cap, ig_cap = build_captions(deal, next_deal=next_deal)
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
