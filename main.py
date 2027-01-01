import json
import math
import os
import random
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
STATE_FILE = ROOT / "state.json"

PLACES = [
    "an abandoned hostel", "a locked hospital ward", "the last metro train",
    "a village house with no windows", "an old lift that stops at floor 13",
    "a closed school corridor", "a highway dhaba at 3AM", "a flooded basement",
    "a hotel room 404", "a night bus with one passenger", "an empty railway station",
    "a childhood home that was demolished years ago", "a forest road with no network",
    "a PG room where the previous tenant vanished", "a temple pond after midnight",
]
OBJECTS = [
    "a phone ringing inside a sealed wall", "a mirror that delays reflection by 3 seconds",
    "a voice note from his own number", "a second shadow", "wet footprints on the ceiling",
    "a doll that changes position", "a CCTV camera showing tomorrow",
    "a door that was not there yesterday", "his name written in fresh blood",
    "a lift button for a floor that does not exist", "a baby crying inside an empty room",
    "a photo where everyone is looking at him",
]
TWISTS = [
    "the ghost was warning him, not hunting him",
    "he was the person in the old photo",
    "the voice was his future self begging him to run",
    "the room repeats the same night forever",
    "the person who saved him died 20 years ago",
    "he had already died in the first scene",
    "the monster only wanted its name back",
    "everyone else could see it except him",
]


def env_clean(name):
    return os.environ[name].strip().strip('"').strip("'").strip()


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"used": [], "used_titles": [], "current_series": None, "last_slot": "", "history": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")

IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = [(13, 0), (19, 30), (22, 30)]

def current_slot(now=None):
    """Next slot if within 15 min (early trigger), else most recent slot however late."""
    now = now or datetime.now(IST)
    cands = [(now - timedelta(days=d)).replace(hour=h, minute=m, second=0, microsecond=0) for d in (-1, 0, 1) for h, m in SLOTS]
    upcoming = [x for x in cands if 0 < (x - now).total_seconds() <= 15 * 60]
    if upcoming:
        return min(upcoming).strftime("%Y-%m-%d-%H:%M")
    return max(x for x in cands if x <= now).strftime("%Y-%m-%d-%H:%M")


def _sorted_items(data):
    def key(item):
        text = str(item[0])
        numbers = re.findall(r"\d+", text)
        return (0, int(numbers[-1]), text) if numbers else (1, 0, text)
    return sorted(data.items(), key=key)


def to_text(value):
    """Gemini sometimes returns text as list/dict. Convert every shape to one string."""
    if value is None:
        return ""
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(part for part in (to_text(item) for item in value) if part).strip()
    if isinstance(value, dict):
        for key in ("prompt", "image_prompt", "visual", "text", "script", "narration", "voiceover", "content", "scene", "description", "title"):
            if key in value and to_text(value[key]):
                return to_text(value[key])
        return " ".join(part for _, item in _sorted_items(value) for part in [to_text(item)] if part).strip()
    return re.sub(r"\s+", " ", str(value)).strip()


def to_list(value):
    if value is None:
        return []
    if isinstance(value, dict):
        return [text for _, item in _sorted_items(value) for text in [to_text(item)] if text]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in [to_text(item)] if text]
    text = to_text(value)
    return [text] if text else []


def split_into_four(script):
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", script.strip()) if s.strip()]
    if not sentences:
        return [script] * 4
    scenes = ["", "", "", ""]
    for index, sentence in enumerate(sentences):
        slot = min(3, index * 4 // max(1, len(sentences)))
        scenes[slot] = (scenes[slot] + " " + sentence).strip()
    last = script
    for index in range(4):
        if scenes[index]:
            last = scenes[index]
        else:
            scenes[index] = last
    return scenes


def normalize_story(data):
    if not isinstance(data, dict):
        raise ValueError("Story is not a JSON object")
    raw_script = data.get("script", data.get("narration", data.get("voiceover", data.get("story", ""))))
    scenes = to_list(data.get("scenes", data.get("scene_texts", data.get("scene", []))))
    if isinstance(raw_script, dict) and not scenes:
        scenes = to_list(raw_script)
    script = to_text(raw_script)
    if not script and scenes:
        script = " ".join(scenes)
    if len(script.split()) < 25:
        raise ValueError("Story script is too short")
    if len(scenes) != 4:
        scenes = split_into_four(script)
    image_prompts = to_list(
        data.get("image_prompts", data.get("imagePrompts", data.get("images", data.get("prompts", []))))
    )
    clean_prompts = []
    for index in range(4):
        if index < len(image_prompts) and len(image_prompts[index]) > 2:
            clean_prompts.append(image_prompts[index][:80])
        else:
            clean_prompts.append(("forest", "room", "corridor", "room")[index])
    title = to_text(data.get("title")) or "Do Not Answer At 3AM"
    title = title.replace("<", "").replace(">", "").strip(" \"'")[:80]
    description = (to_text(data.get("description")) or "Would you stay after 3AM?").replace("<", "").replace(">", "")
    raw_tags = data.get("tags", [])
    if isinstance(raw_tags, str):
        tags = [tag.strip().lstrip("#") for tag in re.split(r"[,\n]", raw_tags) if tag.strip()]
    else:
        tags = [tag.strip().lstrip("#")[:60] for tag in to_list(raw_tags) if tag.strip()]
    if not tags:
        tags = ["3AM Tales Vault", "3AMTalesVault", "3am tales", "3amtales", "horror stickman story", "horror shorts", "scary story", "ghost story"]
    return {
        "title": title,
        "script": script,
        "scenes": scenes,
        "image_prompts": clean_prompts,
        "description": description,
        "tags": tags[:12],
        "pinned_comment": to_text(data.get("pinned_comment")) or "Would you stay? Yes or No?",
    }


def gemini_story(state):
    api_key = env_clean("GEMINI_API_KEY")
    place = random.choice(PLACES)
    obj = random.choice(OBJECTS)
    twist = random.choice(TWISTS)
    used = [x.get("title", "") for x in state.get("used", [])[-40:]] + list(state.get("used_titles", []))[-40:]
    prompt = f"""
You write viral English YouTube Shorts horror stories for a channel called 3AM Tales Vault (@3AMTalesVault).
Setting: {place}
Scary object or event: {obj}
Hidden twist type: {twist}
Do not repeat these titles: {used}

Rules:
1. Original story. Simple English. Short sentences.
2. First sentence is a shocking hook. No intro like "In a small village".
3. Script total 130 to 145 words. It must take about 57 seconds to speak. Do not add like or subscribe line, system adds it. Every 10 seconds add one new scary turn. No slow part. No repeat line.
4. End with the twist. Last sentence connects back to the first sentence.
5. Split the script into exactly 4 scenes. Scenes together must equal the full script.
6. Give exactly 4 image_prompts, one per scene. Each image_prompt must be only ONE background word from this list: forest, room, corridor, station, pond. Stickman animation is drawn by code.
7. Title under 45 characters. Curiosity based. Do not reveal the twist.
8. Description: 1 short story hook line only. System adds channel name and hashtags.
9. Pinned comment: one Yes or No question.

Return JSON only with keys:
title, script, scenes, image_prompts, description, tags, pinned_comment
IMPORTANT TYPES: title must be one string. script must be one single string, never a list and never a dictionary. scenes must be a list of exactly 4 strings. image_prompts must be a list of exactly 4 background words. description must be one string. tags must be a list of 8 short strings without # symbol. pinned_comment must be one string.
"""
    models = [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
    ]
    last_error = None
    for model in models:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            response = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.95,
                        "maxOutputTokens": 1900,
                        "responseMimeType": "application/json",
                    },
                },
                timeout=90,
            )
            response.raise_for_status()
            payload = response.json()
            candidates = payload.get("candidates") or []
            if not candidates:
                raise ValueError("Gemini returned no story")
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
            text = re.sub(r"^```json|```$", "", text.strip(), flags=re.MULTILINE).strip()
            data = normalize_story(json.loads(text))
            print("Story ready from", model)
            return data
        except Exception as error:
            last_error = error
            print("Gemini model failed:", model, error)
            time.sleep(5)
    raise RuntimeError(f"All Gemini models failed: {last_error}")


def fallback_story():
    place = random.choice(PLACES)
    obj = random.choice(OBJECTS)
    script = (
        f"At 3AM, Arjun found {obj} in {place}. "
        "He recorded it, but the video showed a man standing behind him. "
        "When he turned, nobody was there. Then his phone played the same video by itself. "
        "This time, the man was closer. Arjun ran to the door, but the door opened into the same room. "
        "On the wall, fresh words appeared: Do not look at the screen. "
        "He closed his eyes and counted to ten. At seven, cold fingers touched his shoulder. "
        "A voice whispered, you missed one number. His phone vibrated. The video was live now. "
        "The man was holding Arjun's phone and smiling at the camera. "
        "Then Arjun saw himself inside the screen, begging for help. "
        "And outside the screen, Arjun was still standing at 3AM, finding it for the first time."
    )
    sentences = re.split(r"(?<=[.!?])\s+", script)
    scenes = [" ".join(sentences[i:i + 3]) for i in range(0, len(sentences), 3)][:4]
    while len(scenes) < 4:
        scenes.append(scenes[-1])
    return {
        "title": "He Saw Himself Behind Him",
        "script": script,
        "scenes": scenes,
        "image_prompts": ["room", "room", "corridor", "room"],
        "description": "Would you look at the screen?",
        "tags": ["3AM Tales Vault", "3AMTalesVault", "3am tales", "3amtales", "horror stickman story", "horror shorts", "scary story", "ghost story"],
        "pinned_comment": "Would you check the video again? Yes or No?",
    }


def make_voice(script, out_path):
    import torch
    if not hasattr(torch.jit, "script"):
        torch.jit.script = lambda fn=None, *a, **k: fn if fn is not None else (lambda f: f)
    from kokoro import KPipeline
    import numpy as np
    import soundfile as sf

    pipeline = KPipeline(lang_code="a")
    script = re.sub(r"[^A-Za-z0-9 .,!?'-]", " ", to_text(script))
    text = "\n".join(re.split(r"(?<=[.!?])\s+", script))
    chunks = []
    for _, _, audio in pipeline(text, voice="am_adam", speed=0.92):
        if hasattr(audio, "numpy"):
            audio = audio.numpy()
        chunks.append(np.asarray(audio, dtype=np.float32))
    if not chunks:
        raise RuntimeError("Voice generation produced no audio")
    sf.write(str(out_path), np.concatenate(chunks), 24000)
    print("Voice ready")



def run(command, cwd=None):
    print("Running:", " ".join(str(x) for x in command[:6]), "...")
    subprocess.run(command, cwd=cwd, check=True)


def audio_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def ass_time(seconds):
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def make_captions(script, duration, path):
    words = to_text(script).split()
    chunks = [" ".join(words[i:i + 4]) for i in range(0, len(words), 4)]
    total_chars = sum(len(chunk) for chunk in chunks) or 1
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 720",
        "PlayResY: 1280",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Caption,DejaVu Sans,50,&H0000FFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,36,36,72,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    start = 0.0
    for chunk in chunks:
        length = duration * len(chunk) / total_chars
        end = min(duration, start + length)
        safe = chunk.replace("{", "").replace("}", "").replace("\n", " ")
        lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{safe}")
        start = end
    path.write_text("\n".join(lines), encoding="utf-8")



CTA_LINE = "Like and subscribe to 3AM Tales Vault."
CTA_SECONDS = 3.4
VW, VH, FPS = 720, 1280, 24
GROUND = 1030
BG_CACHE = {}
FONT_CACHE = {}


def load_font(size):
    if size in FONT_CACHE:
        return FONT_CACHE[size]
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
    ):
        try:
            font = ImageFont.truetype(path, size)
            FONT_CACHE[size] = font
            return font
        except Exception:
            pass
    try:
        font = ImageFont.load_default(size=size)
    except Exception:
        font = ImageFont.load_default()
    FONT_CACHE[size] = font
    return font


def lerp(a, b, p):
    return a + (b - a) * max(0.0, min(1.0, p))


def choose_background(scene, prompt, index):
    prompt_text = to_text(prompt).lower()
    for kind in ("forest", "room", "corridor", "station", "pond"):
        if kind in prompt_text:
            return kind
    text = to_text(scene).lower()
    groups = [
        ("forest", ("forest", "woods", "tree", "road", "village", "dhaba", "highway")),
        ("station", ("train", "bus", "station", "metro", "railway", "platform")),
        ("pond", ("pond", "water", "flood", "basement", "temple", "river", "well")),
        ("corridor", ("lift", "elevator", "corridor", "school", "hospital", "stairs", "floor 13")),
        ("room", ("room", "door", "house", "hostel", "hotel", "pg ", "bed", "mirror", "phone")),
    ]
    for kind, words in groups:
        if any(word in text for word in words):
            return kind
    return ("forest", "room", "corridor", "room")[index % 4]


def gradient_image(top, bottom):
    small = Image.new("RGB", (1, VH))
    pixels = []
    for y in range(VH):
        p = y / VH
        pixels.append(tuple(int(top[i] + (bottom[i] - top[i]) * p) for i in range(3)))
    small.putdata(pixels)
    return small.resize((VW, VH))


def make_background(kind):
    if kind in BG_CACHE:
        return BG_CACHE[kind].copy()
    img = gradient_image((9, 13, 34), (25, 19, 40))
    draw = ImageDraw.Draw(img, "RGBA")
    rng = random.Random(kind)
    for _ in range(90):
        x, y = rng.randint(0, VW), rng.randint(0, 620)
        r = rng.randint(1, 3)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(220, 228, 255, rng.randint(70, 190)))

    if kind == "forest":
        draw.ellipse([545, 70, 665, 190], fill=(232, 236, 242, 255))
        draw.ellipse([520, 55, 625, 175], fill=(9, 13, 34, 255))
        for x, h, w in [(-40, 620, 150), (70, 520, 120), (585, 580, 140), (665, 680, 150), (150, 420, 90), (500, 430, 95)]:
            draw.rectangle([x + w // 2 - 13, GROUND - h + 180, x + w // 2 + 13, GROUND + 30], fill=(4, 7, 12, 255))
            draw.polygon([(x, GROUND - h + 230), (x + w // 2, GROUND - h), (x + w, GROUND - h + 230)], fill=(5, 18, 20, 255))
            draw.polygon([(x + 18, GROUND - h + 330), (x + w // 2, GROUND - h + 110), (x + w - 18, GROUND - h + 330)], fill=(7, 24, 25, 255))
        draw.polygon([(250, GROUND + 250), (335, GROUND), (430, GROUND), (560, GROUND + 250)], fill=(38, 34, 42, 255))
    elif kind == "room":
        draw.rectangle([0, 0, VW, GROUND], fill=(24, 25, 48, 255))
        for x in range(0, VW, 120):
            draw.line([(x, 0), (x, GROUND)], fill=(34, 35, 62, 255), width=3)
        draw.rectangle([55, 130, 245, 390], fill=(10, 16, 40, 255), outline=(70, 62, 45, 255), width=12)
        draw.line([(150, 130), (150, 390)], fill=(70, 62, 45, 255), width=8)
        draw.line([(55, 260), (245, 260)], fill=(70, 62, 45, 255), width=8)
        draw.ellipse([165, 155, 225, 215], fill=(232, 236, 242, 255))
        draw.ellipse([150, 145, 205, 205], fill=(10, 16, 40, 255))
        draw.rectangle([520, 300, 680, GROUND], fill=(43, 27, 18, 255), outline=(92, 62, 35, 255), width=10)
        draw.rectangle([545, 340, 655, 620], outline=(92, 62, 35, 255), width=6)
        draw.ellipse([640, 665, 662, 687], fill=(220, 180, 70, 255))
        draw.ellipse([305, 95, 415, 205], fill=(238, 238, 232, 255), outline=(20, 20, 25, 255), width=8)
        draw.line([(360, 150), (360, 105)], fill=(15, 15, 20, 255), width=8)
        draw.line([(360, 150), (398, 150)], fill=(200, 35, 35, 255), width=8)
        draw.ellipse([352, 142, 368, 158], fill=(15, 15, 20, 255))
        draw.rectangle([20, 880, 250, 960], fill=(18, 18, 34, 255))
        draw.rectangle([20, 840, 95, 960], fill=(28, 28, 52, 255))
        draw.rectangle([95, 865, 210, 905], fill=(210, 210, 220, 255))
    elif kind == "corridor":
        draw.polygon([(0, 0), (VW, 0), (560, 300), (160, 300)], fill=(18, 19, 38, 255))
        draw.polygon([(0, VH), (VW, VH), (560, 850), (160, 850)], fill=(16, 15, 28, 255))
        draw.rectangle([160, 300, 560, 850], fill=(12, 13, 30, 255))
        draw.rectangle([300, 430, 425, 850], fill=(5, 5, 12, 255), outline=(80, 55, 35, 255), width=8)
        draw.line([(300, 845), (425, 845)], fill=(255, 45, 35, 255), width=6)
        for i in range(3):
            p = i / 3
            lx1, ly1 = lerp(10, 165, p), lerp(260, 390, p)
            lx2, ly2 = lerp(115, 205, p), lerp(1030, 800, p)
            draw.rectangle([lx1, ly1, lx2, ly2], fill=(38, 25, 18, 255), outline=(95, 65, 38, 255), width=6)
            rx1, ry1 = lerp(605, 515, p), lerp(260, 390, p)
            rx2, ry2 = lerp(710, 555, p), lerp(1030, 800, p)
            draw.rectangle([rx1, ry1, rx2, ry2], fill=(38, 25, 18, 255), outline=(95, 65, 38, 255), width=6)
        draw.rectangle([300, 120, 420, 150], fill=(235, 240, 220, 255))
    elif kind == "station":
        draw.rectangle([0, 760, VW, GROUND + 40], fill=(20, 20, 34, 255))
        for x in (40, 640):
            draw.rectangle([x, 180, x + 45, GROUND], fill=(32, 34, 55, 255))
        draw.rectangle([190, 120, 530, 205], fill=(12, 12, 24, 255), outline=(220, 180, 60, 255), width=6)
        draw.text((360, 162), "3:00", font=load_font(54), fill=(255, 210, 70, 255), anchor="mm")
        draw.rectangle([400, 430, 735, 830], fill=(28, 42, 66, 255), outline=(90, 120, 160, 255), width=8)
        for x in range(430, 700, 78):
            draw.rectangle([x, 480, x + 52, 590], fill=(255, 205, 95, 235))
        draw.rectangle([400, 690, 735, 725], fill=(200, 45, 45, 255))
        draw.ellipse([455, 850, 515, 910], fill=(8, 8, 14, 255))
        draw.ellipse([625, 850, 685, 910], fill=(8, 8, 14, 255))
        for y in (960, 1010):
            draw.line([(0, y), (VW, y)], fill=(120, 125, 140, 255), width=7)
        for x in range(-40, VW, 85):
            draw.line([(x, 940), (x + 35, 1035)], fill=(70, 50, 35, 255), width=12)
    elif kind == "pond":
        draw.ellipse([70, 75, 190, 195], fill=(232, 236, 242, 255))
        draw.ellipse([105, 60, 205, 180], fill=(9, 13, 34, 255))
        for x, h in [(560, 430), (640, 540), (480, 340)]:
            draw.polygon([(x, GROUND - 190), (x + 55, GROUND - h), (x + 110, GROUND - 190)], fill=(5, 18, 20, 255))
        draw.polygon([(70, 760), (175, 610), (280, 760)], fill=(8, 10, 22, 255))
        draw.rectangle([105, 760, 245, GROUND - 170], fill=(12, 13, 28, 255))
        draw.rectangle([150, 790, 200, GROUND - 170], fill=(255, 190, 80, 220))
        draw.rectangle([0, GROUND - 170, VW, GROUND + 90], fill=(10, 32, 52, 255))
        for i in range(26):
            x = rng.randint(0, 650)
            y = rng.randint(GROUND - 140, GROUND + 55)
            draw.line([(x, y), (x + rng.randint(35, 95), y)], fill=(150, 195, 230, rng.randint(70, 170)), width=4)

    draw.rectangle([0, GROUND, VW, VH], fill=(7, 7, 14, 255))
    draw.line([(0, GROUND), (VW, GROUND)], fill=(55, 58, 78, 255), width=5)
    BG_CACHE[kind] = img
    return img.copy()


def thick_line(draw, points, fill, width):
    draw.line(points, fill=(0, 0, 0, 255), width=width + 8, joint="curve")
    draw.line(points, fill=fill, width=width, joint="curve")


def draw_ghost(draw, x, ground_y, t, scale=1.0, red_eyes=False):
    bob = math.sin(t * 2.4) * 14
    head_r = 62 * scale
    head_y = ground_y - 400 * scale + bob
    body_top = head_y + head_r * 0.55
    body_bottom = ground_y - 55 * scale + bob
    half = 72 * scale
    points = [(x - half, body_bottom), (x - half, body_top)]
    for i in range(1, 8):
        px = x - half + (2 * half) * i / 8
        py = body_top - math.sin(i / 8 * math.pi) * 45 * scale
        points.append((px, py))
    points.append((x + half, body_bottom))
    for i in range(6, -1, -1):
        px = x - half + (2 * half) * i / 6
        py = body_bottom + (18 * scale if i % 2 else -8 * scale) + math.sin(t * 5 + i) * 5
        points.append((px, py))
    arm_wave = math.sin(t * 3.2) * 18 * scale
    thick_line(draw, [(x - half + 8, body_top + 70 * scale), (x - half - 72 * scale, body_top + 150 * scale + arm_wave)], (225, 232, 240, 255), int(17 * scale))
    thick_line(draw, [(x + half - 8, body_top + 70 * scale), (x + half + 72 * scale, body_top + 150 * scale - arm_wave)], (225, 232, 240, 255), int(17 * scale))
    draw.polygon(points, fill=(225, 232, 240, 242), outline=(0, 0, 0, 255), width=max(3, int(5 * scale)))
    draw.ellipse([x - head_r, head_y - head_r, x + head_r, head_y + head_r], fill=(238, 242, 246, 255), outline=(0, 0, 0, 255), width=max(3, int(5 * scale)))
    eye_fill = (220, 25, 25, 255) if red_eyes else (5, 5, 10, 255)
    for dx in (-24, 24):
        ex = x + dx * scale
        draw.ellipse([ex - 11 * scale, head_y - 22 * scale, ex + 11 * scale, head_y + 14 * scale], fill=eye_fill)
    draw.ellipse([x - 14 * scale, head_y + 22 * scale, x + 14 * scale, head_y + 52 * scale], fill=(5, 5, 10, 255))


def draw_hero(draw, x, ground_y, t, pose, mouth, look=1, happy=False, phone=False):
    shake = math.sin(t * 42) * 3 if pose == "scared" else 0
    x += shake
    if pose == "walk":
        bob = -abs(math.sin(t * 7)) * 12
    elif pose == "run":
        bob = -abs(math.sin(t * 11)) * 18
    else:
        bob = math.sin(t * 2.2) * 4
    lean = 24 if pose == "run" else 8 if pose == "walk" else 0
    head_x, head_y = x + lean, ground_y - 425 + bob
    head_r = 72
    neck = (x + lean * 0.7, ground_y - 350 + bob)
    shoulder = (x + lean * 0.65, ground_y - 322 + bob)
    hip = (x, ground_y - 190 + bob * 0.4)

    if pose in ("walk", "run"):
        speed = 7 if pose == "walk" else 11
        reach = 72 if pose == "walk" else 105
        phase = t * speed
        feet = [(x + math.sin(phase) * reach, ground_y - max(0, math.cos(phase)) * 28),
                (x + math.sin(phase + math.pi) * reach, ground_y - max(0, math.cos(phase + math.pi)) * 28)]
        knees = [((hip[0] + feet[0][0]) / 2 + 24, (hip[1] + feet[0][1]) / 2),
                 ((hip[0] + feet[1][0]) / 2 + 24, (hip[1] + feet[1][1]) / 2)]
    elif pose == "scared":
        feet = [(x - 78, ground_y), (x + 82, ground_y)]
        knees = [(x - 58, ground_y - 95), (x + 62, ground_y - 95)]
    else:
        feet = [(x - 58, ground_y), (x + 62, ground_y)]
        knees = [(x - 34, ground_y - 95), (x + 36, ground_y - 95)]
    for knee, foot in zip(knees, feet):
        thick_line(draw, [hip, knee, foot], (245, 245, 245, 255), 17)
        draw.line([(foot[0] - 4, foot[1]), (foot[0] + 30, foot[1])], fill=(0, 0, 0, 255), width=13)
        draw.line([(foot[0] - 4, foot[1]), (foot[0] + 30, foot[1])], fill=(245, 245, 245, 255), width=8)

    thick_line(draw, [neck, hip], (245, 245, 245, 255), 19)

    if pose == "walk":
        swing = math.sin(t * 7) * 58
        hands = [(shoulder[0] - 72, shoulder[1] + 118 + swing * 0.35),
                 (shoulder[0] + 76, shoulder[1] + 118 - swing * 0.35)]
        elbows = [(shoulder[0] - 58, shoulder[1] + 58), (shoulder[0] + 58, shoulder[1] + 58)]
    elif pose == "run":
        pump = math.sin(t * 11) * 42
        hands = [(shoulder[0] - 38, shoulder[1] + 92 + pump),
                 (shoulder[0] + 88, shoulder[1] + 70 - pump)]
        elbows = [(shoulder[0] - 70, shoulder[1] + 48), (shoulder[0] + 48, shoulder[1] + 52)]
    elif pose == "scared":
        tremble = math.sin(t * 42) * 6
        hands = [(head_x - 92, head_y + 42 + tremble), (head_x + 96, head_y + 38 - tremble)]
        elbows = [(shoulder[0] - 88, shoulder[1] + 42), (shoulder[0] + 90, shoulder[1] + 42)]
    elif pose == "point":
        hands = [(shoulder[0] - 70, shoulder[1] + 125), (shoulder[0] + 150, shoulder[1] + 8)]
        elbows = [(shoulder[0] - 58, shoulder[1] + 60), (shoulder[0] + 78, shoulder[1] + 18)]
    elif pose == "wave":
        wave = math.sin(t * 9) * 34
        hands = [(shoulder[0] - 76, shoulder[1] + 105), (shoulder[0] + 112 + wave, shoulder[1] - 118)]
        elbows = [(shoulder[0] - 60, shoulder[1] + 55), (shoulder[0] + 82, shoulder[1] - 42)]
    else:
        hands = [(shoulder[0] - 72, shoulder[1] + 122), (shoulder[0] + 76, shoulder[1] + 122)]
        elbows = [(shoulder[0] - 58, shoulder[1] + 60), (shoulder[0] + 58, shoulder[1] + 60)]
    for elbow, hand in zip(elbows, hands):
        thick_line(draw, [shoulder, elbow, hand], (245, 245, 245, 255), 16)
        draw.ellipse([hand[0] - 15, hand[1] - 15, hand[0] + 15, hand[1] + 15], fill=(245, 245, 245, 255), outline=(0, 0, 0, 255), width=4)

    if phone:
        hand = hands[1]
        draw.rounded_rectangle([hand[0] - 22, hand[1] - 58, hand[0] + 24, hand[1] + 22], radius=8, fill=(20, 24, 38, 255), outline=(0, 0, 0, 255), width=5)
        draw.rectangle([hand[0] - 15, hand[1] - 48, hand[0] + 17, hand[1] + 8], fill=(165, 220, 255, 255))
        draw.ellipse([hand[0] - 7, hand[1] - 34, hand[0] + 7, hand[1] - 12], fill=(20, 20, 30, 255))

    scarf_wave = math.sin(t * 6) * 10
    draw.polygon([(neck[0] - 38, neck[1] - 8), (neck[0] + 42, neck[1] - 8),
                  (neck[0] - 72, neck[1] + 52 + scarf_wave), (neck[0] - 25, neck[1] + 34)],
                 fill=(205, 32, 38, 255), outline=(0, 0, 0, 255), width=4)

    draw.ellipse([head_x - head_r, head_y - head_r, head_x + head_r, head_y + head_r],
                 fill=(248, 248, 248, 255), outline=(0, 0, 0, 255), width=7)
    draw.pieslice([head_x - head_r, head_y - head_r - 8, head_x + head_r, head_y + head_r - 18],
                  start=180, end=360, fill=(205, 32, 38, 255), outline=(0, 0, 0, 255), width=5)
    brim_x = head_x + (42 if look >= 0 else -118)
    draw.rounded_rectangle([brim_x, head_y - 48, brim_x + 76, head_y - 30], radius=9,
                           fill=(165, 22, 30, 255), outline=(0, 0, 0, 255), width=4)

    if happy:
        for dx in (-27, 27):
            ex = head_x + dx
            draw.arc([ex - 15, head_y - 18, ex + 15, head_y + 14], start=200, end=340, fill=(0, 0, 0, 255), width=6)
        draw.arc([head_x - 30, head_y + 8, head_x + 30, head_y + 52], start=15, end=165, fill=(0, 0, 0, 255), width=7)
    else:
        for dx in (-27, 27):
            ex = head_x + dx
            draw.ellipse([ex - 16, head_y - 20, ex + 16, head_y + 16], fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=4)
            px = ex + look * 6
            draw.ellipse([px - 6, head_y - 8, px + 6, head_y + 6], fill=(0, 0, 0, 255))
        draw.line([(head_x - 45, head_y - 27), (head_x - 14, head_y - 40)], fill=(0, 0, 0, 255), width=6)
        draw.line([(head_x + 45, head_y - 27), (head_x + 14, head_y - 40)], fill=(0, 0, 0, 255), width=6)
        mouth_h = 7 + mouth * 30
        draw.ellipse([head_x - 20, head_y + 32 - mouth_h / 2, head_x + 20, head_y + 32 + mouth_h / 2],
                     fill=(35, 8, 12, 255), outline=(0, 0, 0, 255), width=4)


def draw_fog(draw, t):
    for i in range(6):
        x = ((i * 173 + t * (18 + i * 4)) % 920) - 140
        y = 900 + (i % 3) * 48
        draw.ellipse([x, y, x + 270, y + 58], fill=(190, 205, 225, 30))


def draw_cta(draw, t):
    bounce = 1 + math.sin(t * 7) * 0.025
    cx, cy = 385, 300
    w, h = 500 * bounce, 128 * bounce
    draw.rounded_rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], radius=34,
                           fill=(220, 28, 35, 255), outline=(255, 255, 255, 255), width=7)
    draw.text((cx, cy), "SUBSCRIBE", font=load_font(58), fill=(255, 255, 255, 255), anchor="mm")
    heart_x, heart_y = 255, 455 + math.sin(t * 7) * 7
    draw.ellipse([heart_x - 42, heart_y - 34, heart_x, heart_y + 8], fill=(235, 45, 70, 255))
    draw.ellipse([heart_x, heart_y - 34, heart_x + 42, heart_y + 8], fill=(235, 45, 70, 255))
    draw.polygon([(heart_x - 40, heart_y - 4), (heart_x + 40, heart_y - 4), (heart_x, heart_y + 52)], fill=(235, 45, 70, 255))
    draw.text((330, heart_y), "LIKE", font=load_font(56), fill=(255, 255, 255, 255), anchor="lm",
              stroke_width=5, stroke_fill=(0, 0, 0, 255))
    arrow_y = 405 + abs(math.sin(t * 5)) * 22
    draw.polygon([(585, arrow_y), (625, arrow_y), (605, arrow_y + 42)], fill=(255, 215, 60, 255), outline=(0, 0, 0, 255), width=4)


def draw_frame(story, t, duration, bounds, backgrounds):
    cta_start = max(0.0, duration - CTA_SECONDS)
    mouth = (0.5 + 0.5 * math.sin(t * 19)) * (0.35 + 0.65 * abs(math.sin(t * 2.1)))
    if math.sin(t * 0.85) < -0.88:
        mouth = 0.06

    if t >= cta_start:
        img = make_background("room")
        draw = ImageDraw.Draw(img, "RGBA")
        draw_cta(draw, t)
        draw_hero(draw, 255, GROUND, t, "wave", mouth, look=1, happy=True)
        draw_ghost(draw, 585, GROUND, t, scale=0.62)
        draw_fog(draw, t)
        return img

    scene_index = 3
    for i in range(4):
        if bounds[i] <= t < bounds[i + 1]:
            scene_index = i
            break
    start, end = bounds[scene_index], bounds[scene_index + 1]
    p = (t - start) / max(0.1, end - start)
    img = make_background(backgrounds[scene_index])
    draw = ImageDraw.Draw(img, "RGBA")
    if backgrounds[scene_index] == "corridor" and math.sin(t * 23) > 0.72:
        draw.rectangle([0, 0, VW, GROUND], fill=(0, 0, 0, 105))
    scene_text = story["scenes"][scene_index].lower()
    phone = any(word in scene_text for word in ("phone", "screen", "camera", "video", "photo"))

    if scene_index == 0:
        hero_x = lerp(165, 335, p)
        if p > 0.72:
            draw_ghost(draw, 625, GROUND, t, scale=0.72)
        draw_hero(draw, hero_x, GROUND, t, "walk", mouth, look=1, phone=phone)
    elif scene_index == 1:
        draw_ghost(draw, lerp(650, 565, p), GROUND, t, scale=0.98)
        draw_hero(draw, 330, GROUND, t, "point" if p < 0.45 else "scared", mouth, look=1, phone=phone)
    elif scene_index == 2:
        hero_x = lerp(235, 455, p)
        draw_ghost(draw, hero_x - 205, GROUND, t, scale=1.05)
        draw_hero(draw, hero_x, GROUND, t, "run", mouth, look=1, phone=False)
    else:
        draw_ghost(draw, lerp(620, 510, p), GROUND, t, scale=1.22, red_eyes=True)
        draw_hero(draw, lerp(395, 300, p), GROUND, t, "point" if p < 0.4 else "scared", mouth, look=1, phone=phone)
    draw_fog(draw, t)
    return img


def render_video(story, voice_path):
    duration = audio_duration(voice_path)
    story_duration = max(8.0, duration - CTA_SECONDS)
    weights = [max(4, len(to_text(scene).split())) for scene in story["scenes"][:4]]
    total_weight = sum(weights)
    bounds = [0.0]
    elapsed = 0.0
    for weight in weights:
        elapsed += story_duration * weight / total_weight
        bounds.append(elapsed)
    bounds[-1] = story_duration
    backgrounds = [
        choose_background(story["scenes"][i], story["image_prompts"][i], i)
        for i in range(4)
    ]
    print("Stickman backgrounds:", backgrounds)

    silent_video = OUT / "silent.mp4"
    process = subprocess.Popen(
        ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{VW}x{VH}", "-r", str(FPS), "-i", "-",
         "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", str(silent_video)],
        stdin=subprocess.PIPE, cwd=OUT,
    )
    frame_count = int(duration * FPS)
    try:
        for frame in range(frame_count):
            image = draw_frame(story, frame / FPS, duration, bounds, backgrounds)
            process.stdin.write(image.tobytes())
            if frame % (FPS * 10) == 0:
                print("Animation seconds:", frame // FPS, "/", round(duration))
    finally:
        if process.stdin:
            process.stdin.close()
    if process.wait() != 0:
        raise RuntimeError("Stickman animation rendering failed")
    print("Stickman animation ready")

    captions = OUT / "captions.ass"
    make_captions(story.get("full_script", story["script"]), duration, captions)
    final_video = OUT / "final.mp4"
    filter_complex = (
        "[0:v]subtitles=captions.ass[v];"
        "[1:a]asetrate=22560,aresample=48000,atempo=1.064,volume=1.18,"
        "aecho=0.8:0.65:35:0.16[voice];"
        "[2:a]lowpass=f=220,volume=0.030[noise];"
        "[3:a]volume=0.020[drone];"
        "[voice][noise][drone]amix=inputs=3:duration=first:dropout_transition=0[a]"
    )
    run([
        "ffmpeg", "-y",
        "-i", str(silent_video),
        "-i", str(voice_path),
        "-f", "lavfi", "-t", str(duration), "-i", "anoisesrc=color=brown:amplitude=0.5",
        "-f", "lavfi", "-t", str(duration), "-i", "sine=frequency=52:sample_rate=48000",
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        str(final_video),
    ], cwd=OUT)
    print("Video ready:", final_video, "seconds:", round(duration, 1))
    return final_video



def upload_video(story, video_path):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    credentials = Credentials(
        None,
        refresh_token=env_clean("YT_REFRESH_TOKEN"),
        client_id=env_clean("YT_CLIENT_ID"),
        client_secret=env_clean("YT_CLIENT_SECRET"),
        token_uri="https://oauth2.googleapis.com/token",
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
        ],
    )
    youtube = build("youtube", "v3", credentials=credentials)
    story = normalize_story(story)
    title = story["title"].strip()
    if "3am tales" not in title.lower() and len(title) <= 55:
        title = title + " | 3AM Tales"
    if "#shorts" not in title.lower():
        title = (title[:88] + " #Shorts").strip()
    description = to_text(story.get("description", "")).strip()
    channel_line = "3AM Tales Vault (@3AMTalesVault) | Daily 3AM horror stickman stories."
    if "3amtale" not in description.lower().replace(" ", ""):
        description = (description + "\n\n" + channel_line).strip()
    if "#3amtale" not in description.lower():
        description += "\n#Shorts #3AMTalesVault #3AMTales #HorrorShorts #ScaryStory"
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": list(dict.fromkeys(
                ["3AM Tales Vault", "3AMTalesVault", "3am tales", "3amtales", "horror stickman story"]
                + [to_text(tag) for tag in story.get("tags", []) if to_text(tag)]
            ))[:12],
            "categoryId": "24",
            "defaultLanguage": "en",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    attempts = 0
    while response is None:
        try:
            _, response = request.next_chunk()
        except Exception as error:
            if "invalid_grant" in str(error):
                raise
            attempts += 1
            print("Upload retry", attempts, error)
            if attempts >= 5:
                raise
            time.sleep(10 * attempts)
    video_id = response["id"]
    print("Uploaded:", f"https://youtube.com/shorts/{video_id}")

    return video_id, title


def check_youtube_login():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    credentials = Credentials(
        None,
        refresh_token=env_clean("YT_REFRESH_TOKEN"),
        client_id=env_clean("YT_CLIENT_ID"),
        client_secret=env_clean("YT_CLIENT_SECRET"),
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    try:
        credentials.refresh(Request())
    except Exception as error:
        print("YOUTUBE TOKEN WRONG:", error)
        raise
    print("YouTube login OK")


def main():
    state = load_state()
    slot = current_slot()
    event = os.environ.get("GITHUB_EVENT_NAME", "manual")
    if event == "schedule" and state.get("last_slot") == slot:
        print("This slot already posted:", slot)
        return
    check_youtube_login()
    try:
        story = gemini_story(state)
    except Exception as error:
        print("Using fallback story:", error)
        story = fallback_story()

    story = normalize_story(story)
    if "subscribe" not in story["script"].lower():
        story["full_script"] = story["script"].rstrip() + " " + CTA_LINE
    else:
        story["full_script"] = story["script"]
    print("Title:", story["title"])
    print("Script:", story["full_script"])

    voice_path = OUT / "voice.wav"
    make_voice(story["full_script"], voice_path)

    final_video = render_video(story, voice_path)
    video_id, title = upload_video(story, final_video)

    state.setdefault("used", []).append({
        "title": title,
        "video_id": video_id,
        "date": datetime.now(timezone.utc).isoformat(),
    })
    state["used"] = state["used"][-200:]
    state["last_slot"] = slot
    state["current_series"] = None
    if title not in state.setdefault("used_titles", []):
        state["used_titles"].append(title)
    state["used_titles"] = state["used_titles"][-200:]
    state.setdefault("history", []).append({"title": title, "video_id": video_id, "date": datetime.now(timezone.utc).isoformat()})
    state["history"] = state["history"][-200:]
    save_state(state)
    print("Done. Next run will post the next Short automatically.")

if __name__ == "__main__":
    main()
