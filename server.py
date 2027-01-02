# -*- coding: utf-8 -*-
"""Soul - a local image and character generator that drives SwarmUI.

Standard library only, so it runs on the Python that ships with SwarmUI's ComfyUI.
Everything is stored in ./data next to this file. Listens on 127.0.0.1 only.
"""
import argparse
import base64
import ctypes
import hashlib
import http.client
import json
import os
import queue
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
IMAGES = os.path.join(DATA, "images")
REFS = os.path.join(DATA, "refs")
DB_FILE = os.path.join(DATA, "soul.json")
HF = "https://huggingface.co/"

# ---------------------------------------------------------------- models and modes
# Sizes are the main file only. SwarmUI fetches the text encoder and VAE by itself on first use.
KREA = HF + "Comfy-Org/Krea-2/resolve/main/diffusion_models/"
MODELS = {
    "krea2": {"title": "Krea 2 Turbo (FP8)", "file": "krea2_turbo_fp8_scaled", "gb": 13.1,
              "note": "Best quality. Recommended for most cards.", "url": KREA + "krea2_turbo_fp8_scaled.safetensors"},
    "krea2_small": {"title": "Krea 2 Turbo (NVFP4)", "file": "krea2_turbo_nvfp4", "gb": 7.7,
                    "note": "Smaller file for RTX 50 cards with less than 12 GB.",
                    "url": KREA + "krea2_turbo_nvfp4.safetensors"},
}
# Reference images need one of these LoRAs, plus the Krea2Edit extension in SwarmUI.
LORA = HF + "conradlocke/krea2-identity-edit/resolve/main/"
LORAS = {
    "identity_v2": {"title": "Krea 2 Identity Edit V2 (LoRA)", "file": "krea2_identity_edit_v2", "v2": True,
                    "note": "Best face likeness. Recommended for characters with a photo."},
    "general_v2": {"title": "Krea 2 General Edit V2 (LoRA)", "file": "krea2_general_edit_v2", "v2": True,
                   "note": "Best for changing a picture: colors, clothes, light, background."},
    "krea2_edit": {"title": "Krea 2 Identity Edit v1.2 (LoRA)", "file": "krea2_identity_edit_v1_2", "v2": False,
                   "note": "Older version that does both. Used when a V2 file is missing."},
}
for _m in LORAS.values():
    _m.update(type="LoRA", gb=None, url=LORA + _m["file"] + ".safetensors")
FILES = dict(MODELS, **LORAS)
# Which LoRA to use for each kind of work, best first.
LORA_ORDER = {"person": ("identity_v2", "krea2_edit"), "edit": ("general_v2", "krea2_edit", "identity_v2")}
# How closely to follow the picture, for each kind of work: (attention on the reference for v1.2, same for V2,
# pixels shown to the text encoder, most steps). Less attention, fewer pixels and fewer steps follow the text more.
# 1.0 is neutral. Anything higher pulls the result back to the picture, so edits stay at 1.0 by default.
LIKENESS = {"person": {"loose": (1.0, 1.0, 512, 8), "balanced": (4.0, 2.0, 768, 10), "close": (6.0, 4.0, 1024, 12)},
            "edit": {"loose": (0.7, 0.7, 512, 8), "balanced": (1.0, 1.0, 768, 10), "close": (4.0, 4.0, 768, 12)}}
BESIDE = "beside (right of target)"  # Frees the person from the pose and place they have in the photo.
REF_NAME = re.compile(r"(images)/([0-9a-f]{32}\.(?:png|jpg|webp))|(refs)/([0-9a-f]{32}_(\d{1,5})x(\d{1,5})\.jpg)")
MODES = ("quality", "speed")
ASPECTS = {"1:1": (1, 1), "3:4": (3, 4), "4:3": (4, 3), "2:3": (2, 3), "9:16": (9, 16), "16:9": (16, 9)}
# Base text for each look, then the camera and light used when those are left on Auto.
LOOKS = {
    "photo": ("Candid real photograph, realistic skin texture with pores and small imperfections, "
              "true-to-life colors, unretouched.", "Natural depth of field.", "Natural light."),
    "studio": ("Professional studio photograph, realistic skin texture, clean background.",
               "85mm lens.", "Softbox lighting."),
    "cinematic": ("Cinematic film still, subtle film grain.", "Shallow depth of field.",
                  "Dramatic motivated lighting."),
    "game": ("High-end video game character render, detailed materials.", "", "Real-time engine lighting."),
    "illustration": ("Detailed digital illustration, confident linework, painterly shading.", "", ""),
    "none": ("", "", ""),
}
DRAWN = ("game", "illustration")  # A camera makes no sense for these.
# id: (group, label, prompt text). The text describes what the camera does to a picture, because a name
# alone is a weak hint. Devices are kept out of the frame by CAMERA_NOTE.
CAMERA_NOTE = " The camera is not visible in the picture."
CAMERAS = {
    "iphone": ("Phone", "iPhone, main camera", "Casual photo taken on an iPhone, 24mm wide view, almost everything in "
               "focus, bright shadows, slight phone sharpening."),
    "iphone_portrait": ("Phone", "iPhone, Portrait mode", "Photo taken on an iPhone in Portrait mode, 48mm view, "
                        "softly blurred background, phone color processing."),
    "iphone_selfie": ("Phone", "iPhone, selfie", "Front camera selfie taken on an iPhone at arm's length, slight wide "
                      "angle distortion, slightly soft detail. The arm may reach toward the viewer, no phone visible."),
    "galaxy": ("Phone", "Samsung Galaxy", "Casual photo taken on a Samsung Galaxy phone, vivid colors, high dynamic "
               "range, crisp phone sharpening, deep focus."),
    "old_phone": ("Phone", "Old phone", "Low quality photo from a 2010 phone camera, soft detail, noise in the "
                  "shadows, faded colors."),
    "canon_85": ("Professional", "Canon R5, 85mm portrait", "Shot on a Canon EOS R5 with an 85mm f/1.2 lens, warm "
                 "natural skin tones, sharp eyes, creamy blurred background."),
    "canon_35": ("Professional", "Canon R5, 35mm story", "Shot on a Canon EOS R5 with a 35mm f/1.4 lens, person shown "
                 "within the surroundings, warm natural skin tones."),
    "sony_50": ("Professional", "Sony A7, 50mm natural", "Shot on a Sony A7 IV with a 50mm f/1.8 lens, natural "
                "perspective, neutral colors, fine detail."),
    "nikon_200": ("Professional", "Nikon Z8, 200mm sport", "Shot on a Nikon Z8 with a 70-200mm f/2.8 lens at 200mm, "
                  "compressed background, fast shutter freezing the motion."),
    "fuji": ("Professional", "Fujifilm X100, street", "Shot on a Fujifilm X100 with a 35mm equivalent lens, documentary "
             "street style, soft film-like colors."),
    "film35": ("Film", "35mm film", "Shot on 35mm Kodak Portra 400 film, visible fine grain, soft highlights, warm "
               "pastel colors."),
    "disposable": ("Film", "Disposable camera", "Shot on a disposable film camera, direct flash, heavy grain, slight "
                   "color cast, dark edges."),
    "polaroid": ("Film", "Instant film", "Instant film photo, soft focus, low contrast, faded creamy colors."),
    "gopro": ("Other", "Action camera", "Action camera shot, ultra wide angle, curved edges, everything in focus."),
    "cctv": ("Other", "Security camera", "Security camera frame, high corner angle, low resolution, washed out colors."),
}
LIGHTS = {
    "room": ("Indoor", "Room light", "Lit by an ordinary ceiling light in a home room, slightly warm, flat and uneven."),
    "lamp": ("Indoor", "Bedside lamp", "Lit only by one warm table lamp from the side, deep soft shadows, dim room."),
    "window": ("Indoor", "Window light", "Soft daylight from a large window on one side, gentle shadows across the face."),
    "office": ("Indoor", "Office light", "Cool white fluorescent ceiling light, even and slightly unflattering."),
    "gym": ("Indoor", "Gym light", "Hard overhead gym lights, strong shadows that define muscles, light sheen on skin."),
    "screen": ("Indoor", "Screen glow", "Dark room lit only by the bluish glow of a screen in front of the face."),
    "golden": ("Outdoor", "Golden hour", "Low warm sun shortly before sunset, long shadows, glowing rim on the hair."),
    "noon": ("Outdoor", "Midday sun", "Hard midday sun from above, crisp dark shadows, bright highlights."),
    "overcast": ("Outdoor", "Cloudy day", "Overcast sky, soft even light, muted colors, almost no shadows."),
    "blue": ("Outdoor", "Blue hour", "Just after sunset, cool blue ambient light with a few warm lights behind."),
    "street": ("Night", "Street lights", "Night, lit by orange street lamps, dark surroundings, mixed color light."),
    "neon": ("Night", "Neon", "Night, pink and blue neon signs lighting the face from both sides."),
    "flash": ("Night", "Direct flash", "Direct on-camera flash at night, bright subject, dark background, hard shadow."),
    "softbox": ("Studio", "Softbox", "Large softbox slightly above and to the side, smooth flattering light."),
    "rembrandt": ("Studio", "Rembrandt", "Rembrandt lighting, one key light, small triangle of light on the far cheek."),
    "rim": ("Studio", "Dark with rim light", "Dark background, narrow rim lights outlining the body, low key."),
    "candle": ("Studio", "Candles and fire", "Warm flickering firelight from below, deep surrounding darkness."),
}


def menu(table):
    return [{"id": k, "group": v[0], "label": v[1]} for k, v in table.items()]


# Character options, in the order they are written into the prompt.
TRAITS = ("gender", "age", "skin", "face", "eyes", "eye_shape", "hair", "hair_style", "facial_hair",
          "build", "height", "marks", "extra")
TRAIT_TEXT = {"gender": "%s", "age": "%s years old", "skin": "%s skin", "face": "%s face", "eyes": "%s eyes",
              "eye_shape": "%s eye shape", "hair": "%s hair", "hair_style": "%s hairstyle",
              "facial_hair": "facial hair: %s", "build": "%s build", "height": "%s height",
              "marks": "distinguishing marks: %s", "extra": "%s"}


class UserError(Exception):
    """Carries a message that is shown to the person as is."""


def detect_specs():
    """Read the graphics card and memory of this computer. Unknown values stay 0."""
    specs = {"gpu": "", "vram": 0, "ram": 0}
    try:
        flags = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, **flags).stdout
        cards = [line.rsplit(",", 1) for line in out.strip().splitlines() if "," in line]
        if cards:
            name, mb = max(cards, key=lambda c: float(c[1]))
            specs.update(gpu=name.strip(), vram=round(float(mb) / 1024))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    try:
        if sys.platform == "win32":
            class Mem(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in "total avail pt pa vt va ve".split()]
            mem = Mem(size=ctypes.sizeof(Mem))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
            total = mem.total
        else:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        specs["ram"] = round(total / 1024 ** 3)
    except (OSError, ValueError, AttributeError):
        pass
    return specs


def make_plan(specs):
    """Settings for both modes. Speed drops the enlarging pass, never the steps, so it stays clean."""
    vram, ram = specs["vram"], specs["ram"]
    model = "krea2_small" if 0 < vram < 12 and re.search(r"RTX 50\d\d", specs["gpu"]) else "krea2"
    if vram >= 16:
        side, upscale = 1280, 1.5
    elif vram >= 12:
        side, upscale = 1280, 1.25
    elif vram >= 8:
        side, upscale = 1024, 1.25
    else:
        side, upscale = 1024, 1
    warn = ""
    if not vram:
        warn = "No NVIDIA card was detected. Enter your specs by hand if this is wrong."
    elif vram < 16 and ram and ram < 32:
        warn = "The model will spill into system memory and yours may be too small. Close other apps before generating."
    return {"model": model, "warn": warn,
            "speed": {"side": 1024, "steps": 8, "upscale": 1},
            "quality": {"side": side, "steps": 12, "upscale": upscale}}


def dimensions(side, aspect, shape=None):
    """Keep the pixel count of side*side, in the asked shape, in multiples of 32.

    The aspect "ref" takes its shape from the first reference image, given as (width, height)."""
    if aspect == "ref" and shape:
        ratio = max(0.4, min(2.5, shape[0] / shape[1]))
        w, h = ratio, 1
    elif aspect in ASPECTS:
        w, h = ASPECTS[aspect]
    else:
        raise UserError("Unknown aspect ratio.")
    scale = (side * side / (w * h)) ** 0.5
    return tuple(max(256, int(round(v * scale / 32)) * 32) for v in (w, h))


def clean_text(value, limit):
    # < and > start special commands in SwarmUI prompts.
    # ${ } marks a value to fill in inside a workflow.
    return str(value or "").replace("<", "(").replace(">", ")").replace("${", "$ {").strip()[:limit]


def clean_traits(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = {k: clean_text(raw.get(k), 300) for k in TRAITS}
    try:
        age = int(out["age"])
    except ValueError:
        raise UserError("Age must be a number.")
    if not 18 <= age <= 100:
        raise UserError("Age must be between 18 and 100.")
    out["age"] = str(age)
    return out


def describe(traits):
    return ", ".join(TRAIT_TEXT[k] % traits[k] for k in TRAITS if traits.get(k))


def build_prompt(traits, scene, look, locked, camera, light):
    """What the person asked for comes first: the model follows the start of a prompt best."""
    parts = [scene] if scene else []
    if traits:
        parts.append("The person: " + describe(traits) + ".")
        if locked:
            parts.append("Keep these physical details as written.")
    base, auto_camera, auto_light = LOOKS[look]
    if camera != "auto" and look not in DRAWN:
        cam = CAMERAS[camera][2] + CAMERA_NOTE
    else:
        cam = auto_camera
    lit = "Lighting: " + LIGHTS[light][2] if light != "auto" else auto_light
    style = " ".join(t for t in (base, cam, lit) if t)
    if style:
        parts.append(style)
    return "\n".join(parts)


def reference_prompt(marks, scene, look, camera, light, has_scene_image):
    """Prompt for a person shown by a photo. The photo carries the face, so only marks are described."""
    lead = ("Place the person from the second image into the first image." if has_scene_image else
            "A new picture of the same person.")
    keep = ("Preserve the exact facial identity. The pose, clothes, expression and place follow this text, "
            "not the photo of the person.")
    if marks:
        keep += " Distinguishing features: %s." % ", ".join(marks)
    return "\n".join((lead + " " + scene, keep, build_prompt(None, "", look, False, camera, light))).strip()


# ---------------------------------------------------------------- storage
class Store:
    def __init__(self):
        os.makedirs(IMAGES, exist_ok=True)
        os.makedirs(REFS, exist_ok=True)
        self.lock = threading.RLock()
        self.db = {"characters": [], "images": [], "timings": {}, "settings": {"specs": None, "detected": None}}
        if os.path.exists(DB_FILE):
            try:
                with open(DB_FILE, encoding="utf-8") as f:
                    self.db.update(json.load(f))
            except ValueError:
                # Never overwrite a damaged file: keep it for recovery.
                shutil.copy(DB_FILE, DB_FILE + ".broken-%d" % time.time())

    def save(self):
        with self.lock:
            tmp = DB_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.db, f, ensure_ascii=False, indent=1)
            os.replace(tmp, DB_FILE)

    def character(self, cid):
        for c in self.db["characters"]:
            if c["id"] == cid:
                return c
        raise UserError("Character not found.")

    def image(self, iid):
        for i in self.db["images"]:
            if i["id"] == iid:
                return i
        raise UserError("Image not found.")

    def reference(self, name):
        """Check a reference like "images/x.png" or "refs/x_640x480.jpg" and return its (width, height)."""
        m = REF_NAME.fullmatch(str(name))
        if not m or not os.path.exists(os.path.join(DATA, *str(name).split("/"))):
            raise UserError("The reference image was not found. Add it again.")
        if m.group(3):
            size = int(m.group(5)), int(m.group(6))
        else:
            img = self.image(m.group(2).split(".")[0])
            size = img["width"], img["height"]
        if min(size) < 1:
            raise UserError("The reference image was not found. Add it again.")
        return size


def mime(name):
    return {"jpg": "image/jpeg", "webp": "image/webp"}.get(name.rsplit(".", 1)[-1], "image/png")


def sniff_ext(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    raise UserError("The engine returned something that is not an image.")


# ---------------------------------------------------------------- SwarmUI client
class WebSocket:
    """Small RFC 6455 client: text messages, fragments, ping, close."""

    def __init__(self, host, port, path, timeout):
        self.sock = socket.create_connection((host, port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key)).encode())
        self.sock.settimeout(timeout)
        self.file = self.sock.makefile("rb")
        status = self.file.readline()
        if b" 101 " not in status:
            self.close()
            raise UserError("The engine refused the connection: " + status.decode("latin1").strip())
        while self.file.readline() not in (b"\r\n", b""):
            pass

    def _frame(self, opcode, data):
        n = len(data)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        if n:
            pad = (mask * (n // 4 + 1))[:n]
            data = (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")
        self.sock.sendall(head + mask + data)

    def send(self, obj):
        self._frame(1, json.dumps(obj).encode())

    def _read(self, n):
        data = self.file.read(n)
        if len(data) < n:
            raise ConnectionError("closed")
        return data

    def receive(self):
        """Next JSON message, or None when the server closes."""
        whole = b""
        while True:
            a, b = self._read(2)
            size = b & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read(8))[0]
            data = self._read(size) if size else b""
            op = a & 0x0F
            if op == 8:
                return None
            if op == 9:
                self._frame(10, data)
                continue
            if op == 10:
                continue
            whole += data
            if a & 0x80:
                return json.loads(whole.decode("utf-8"))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def finish(self):
        """Close politely. SwarmUI still sends a last message a few seconds after the picture and logs
        errors if nobody is there, so a thread waits for it while Soul carries on."""
        def drain():
            try:
                self.sock.settimeout(30)
                self._frame(8, struct.pack(">H", 1000))
                while self.receive() is not None:
                    pass
            except (OSError, ValueError):
                pass
            finally:
                self.close()
        threading.Thread(target=drain, daemon=True).start()


# SwarmUI's refusal when a file is newer than the engine's own list of files.
STALE = "but the backend does not have that"


ARABIC = re.compile("[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")
# Written as a full chat turn, because the text model otherwise starts with Krea's own "describe the image" role.
TRANSLATE = ("<|im_start|>system\nYou translate image requests from Arabic, often Saudi or Gulf dialect, into clear, "
             "literal English for an image model. Keep every detail, number, color, position and negation. Keep "
             "commands as commands: a request to change something stays a request to change it. Add nothing and "
             "explain nothing. Keep words inside quotation marks unchanged. Answer with the English text only."
             "<|im_end|>\n<|im_start|>user\n%s<|im_end|>\n<|im_start|>assistant\n")


class Swarm:
    def __init__(self, host, port):
        self.host, self.port, self.session = host, port, None
        self.english = {}  # Translations made since Soul started.
        self.method = (None, None)  # (session it was read in, result of edit_method)

    def post(self, route, body=None, timeout=15):
        for attempt in (0, 1):
            payload = dict(body or {})
            if route != "GetNewSession":
                payload["session_id"] = self.ensure_session()
            raw = json.dumps(payload).encode()
            conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
            try:
                conn.request("POST", "/API/" + route, raw, {"Content-Type": "application/json"})
                out = json.loads(conn.getresponse().read().decode("utf-8"))
            finally:
                conn.close()
            if out.get("error_id") == "invalid_session_id" and attempt == 0:
                self.session = None
                continue
            if out.get("error"):
                raise UserError(str(out["error"]))
            return out

    def ensure_session(self):
        if not self.session:
            self.session = self.post("GetNewSession")["session_id"]
        return self.session

    def refresh(self):
        """Make the engine look for new model files. It waits for running pictures to finish first."""
        self.post("TriggerRefresh", {"strong": True}, timeout=600)

    def stream(self, route, body, timeout=3600):
        for attempt in range(3):
            ws = WebSocket(self.host, self.port, "/API/" + route, timeout)
            try:
                ws.send(dict(body, session_id=self.ensure_session()))
                retry = refresh = False
                while True:
                    try:
                        msg = ws.receive()
                    except ConnectionError:
                        raise UserError("The connection to the engine dropped before it finished. Check the SwarmUI window.")
                    if msg is None:
                        return
                    if msg.get("error_id") == "invalid_session_id" and attempt == 0:
                        self.session, retry = None, True
                        break
                    if msg.get("error"):
                        if attempt < 2 and STALE in str(msg["error"]):
                            refresh = retry = True
                            break
                        raise UserError(str(msg["error"]))
                    if msg.get("socket_intention") == "close":
                        return
                    yield msg
                if not retry:
                    return
            finally:
                ws.finish()
            if refresh:
                if attempt:
                    time.sleep(10.5)  # SwarmUI ignores a refresh within 10 seconds of the one before.
                self.refresh()

    def direct(self, method, path, body=None, timeout=30):
        """Talk to the ComfyUI behind SwarmUI."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, "/ComfyBackendDirect/" + path, json.dumps(body) if body is not None else None,
                         {"Content-Type": "application/json"} if body is not None else {})
            res = conn.getresponse()
            raw = res.read().decode("utf-8")
            if res.status != 200:
                raise UserError("The engine refused a request (%d): %s" % (res.status, raw[:300]))
            return json.loads(raw)
        finally:
            conn.close()

    def node_inputs(self, node):
        """Names of the inputs a ComfyUI node has, or None when the node is missing."""
        info = self.direct("GET", "object_info", timeout=60).get(node)
        if info is None:
            return None
        return {k for group in info.get("input", {}).values() for k in group}

    def workflow(self, body):
        """The ComfyUI workflow SwarmUI would run for these settings."""
        return json.loads(self.post("ComfyGetGeneratedWorkflow", {k: v for k, v in body.items() if k != "images"},
                                    timeout=60)["workflow"])

    def translate(self, text, body, stopped):
        """English version of a text, written by the text model Krea 2 already uses. Nothing leaves the computer."""
        if text in self.english:
            return self.english[text]
        if self.node_inputs("TextGenerate") is None:
            raise UserError("This ComfyUI has no text generation node.")
        loader = next((n for n in self.workflow(body).values() if n["class_type"].startswith("CLIPLoader")), None)
        if not loader:
            raise UserError("The text model was not found.")
        flow = {"1": loader,
                "2": {"class_type": "TextGenerate", "inputs": {
                    "clip": ["1", 0], "prompt": TRANSLATE % text, "max_length": 600, "sampling_mode": "off"}},
                "3": {"class_type": "PreviewAny", "inputs": {"source": ["2", 0]}}}
        pid = self.direct("POST", "prompt", {"prompt": flow})["prompt_id"]
        end = time.time() + 240
        while time.time() < end and not stopped():
            done = self.direct("GET", "history/" + pid).get(pid)
            if done:
                out = " ".join("".join(done.get("outputs", {}).get("3", {}).get("text", [])).split())
                # Words in quotes are meant to be written in the picture, so they may stay Arabic.
                if not out or ARABIC.search(re.sub(r'["\u201c\u00ab].*?["\u201d\u00bb]', "", out)):
                    raise UserError("The translation came back empty or unfinished.")
                self.english[text] = clean_text(out, 4000)
                return self.english[text]
            time.sleep(0.4)
        raise UserError("The translation took too long.")

    def fetch(self, path):
        if path.startswith("data:"):
            return base64.b64decode(path.split(",", 1)[1])
        conn = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            conn.request("GET", "/" + quote(unquote(path).lstrip("/")))
            res = conn.getresponse()
            data = res.read()
            if res.status != 200:
                raise UserError("The image was made but could not be fetched from the engine (%d)." % res.status)
            return data
        finally:
            conn.close()

    def installed(self):
        files = self.post("ListModels", {"path": "", "depth": 10, "subtype": "Stable-Diffusion",
                                         "allowRemote": False}).get("files", [])
        have = {norm(f["name"]): f["name"] for f in files}
        return {k: have[norm(m["file"])] for k, m in MODELS.items() if norm(m["file"]) in have}

    def loras(self):
        """The installed reference LoRAs as {key: name in SwarmUI}."""
        files = self.post("ListModels", {"path": "", "depth": 10, "subtype": "LoRA",
                                         "allowRemote": False}).get("files", [])
        have = {norm(f["name"]): f["name"] for f in files}
        return {k: have[norm(m["file"])] for k, m in LORAS.items() if norm(m["file"]) in have}

    def edit_method(self):
        """How this SwarmUI can use reference images: the Krea2Edit extension, its own simpler way, or None."""
        session = self.ensure_session()
        if self.method[0] != session:
            have = {p["id"] for p in self.post("ListT2IParams", timeout=60).get("list", [])}
            found = ("extension" if "kreaeditgroundingresolution" in have else
                     "native" if "enablereferencelatents" in have else None)
            self.method = (self.session, found)
        return self.method[1]


def norm(name):
    base = re.sub(r"\.(safetensors|gguf|sft)$", "", name.replace("\\", "/").split("/")[-1].lower())
    return re.sub(r"[^a-z0-9]", "", base)


def explain(err):
    """Turn a raw engine failure into something the person can act on."""
    if isinstance(err, (ConnectionRefusedError, socket.timeout, TimeoutError)):
        return "The engine (SwarmUI) is not answering. Check that it is running, then try again."
    text = str(err)
    if "Krea2Edit" in text and re.search(r"not exist|not found|missing", text, re.I):
        return ("ComfyUI does not have the Krea2Edit nodes yet. Close SwarmUI and start it again so it can "
                "install them, then try again. Engine message: " + text[:300])
    if re.search(r"out of memory|OutOfMemory|allocat|paging file", text, re.I):
        return "Not enough memory for this mode. Try Speed, or lower the VRAM value in Setup. Engine message: " + text[:300]
    if STALE in text:
        return ("The engine has not noticed a newly added model file yet. Wait a few seconds and try again. "
                "If it stays, close SwarmUI and start it again. Engine message: " + text[:300])
    if isinstance(err, UserError):
        return text
    return "Something went wrong: " + text[:300]


# ---------------------------------------------------------------- work queue
class Jobs:
    def __init__(self, store, swarm):
        self.store, self.swarm = store, swarm
        self.jobs, self.queue, self.lock = [], queue.Queue(), threading.Lock()
        threading.Thread(target=self.loop, daemon=True).start()

    def add(self, items, mode, character_id, title):
        job = {"id": uuid.uuid4().hex[:12], "title": title, "mode": mode, "character": character_id,
               "status": "queued", "total": sum(i["count"] for i in items), "done": 0, "progress": 0,
               "preview": None, "error": None, "_items": items, "_cancel": False}
        with self.lock:
            # Finished and failed jobs leave the list once something new is asked for.
            self.jobs = [j for j in self.jobs if j["status"] in ("queued", "running")] + [job]
        self.queue.put(job)
        return self.public(job)

    @staticmethod
    def public(job):
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def cancel(self, jid):
        for job in self.jobs:
            if job["id"] == jid and job["status"] in ("queued", "running"):
                job["_cancel"] = True
                if job["status"] == "running":
                    self.swarm.post("InterruptAll", {"other_sessions": False})
                else:
                    job["status"] = "cancelled"

    def loop(self):
        while True:
            job = self.queue.get()
            if job["_cancel"]:
                continue
            job["status"] = "running"
            try:
                for item in job["_items"]:
                    if job["_cancel"]:
                        break
                    self.run(job, item)
                job["status"] = "cancelled" if job["_cancel"] else "done"
            except Exception as err:  # one failed job must not stop the queue
                job["status"] = "cancelled" if job["_cancel"] else "failed"
                job["error"] = None if job["_cancel"] else explain(err)
            job["preview"] = None

    def run(self, job, item):
        store = self.store
        plan = make_plan(store.db["settings"]["specs"])
        cfg, key = plan[job["mode"]], plan["model"]
        names = self.swarm.installed()
        if key not in names:
            raise UserError("%s is not installed yet. Download it from the Setup page." % MODELS[key]["title"])
        refs = item["refs"]
        # The edit LoRA works up to about 2 megapixels, and the enlarging pass reloads the model without
        # the reference, which changes the face. So pictures made from a reference skip that pass.
        side = 1024 if len(refs) > 1 else cfg["side"]
        upscale = 1 if refs else cfg["upscale"]
        width, height = dimensions(side, item["aspect"], item["shape"])
        steps = min(cfg["steps"], LIKENESS[item["kind"]][item["likeness"]][3]) if refs else cfg["steps"]
        body = {"images": item["count"], "prompt": "a photo", "model": names[key], "width": width,
                "height": height, "seed": item["seed"], "steps": steps, "cfgscale": 1}
        prompt, english, failed = self.words(job, item, dict(body))
        if job["_cancel"]:
            return
        body["prompt"] = prompt
        if upscale > 1:
            # SwarmUI skips the pass without the first method, and keeps the old size without the second.
            body.update(refinermethod="PostApply", refinerupscalemethod="pixel-lanczos",
                        refinerupscale=upscale, refinercontrolpercentage=0.3)
        lora = None
        if refs:
            lora, extra = self.edit_body(refs, item["likeness"], item["kind"])
            body.update(extra)
        last, got = time.time(), 0
        for msg in self.pictures(job, body, item, lora):
            if "gen_progress" in msg:
                p = msg["gen_progress"]
                job["progress"] = round(float(p.get("overall_percent") or 0), 3)
                if p.get("preview"):
                    job["preview"] = p["preview"]
            if "image" in msg:
                image = msg["image"]
                path = image["image"] if isinstance(image, dict) else image
                data = self.swarm.fetch(path)
                name = "%s.%s" % (uuid.uuid4().hex, sniff_ext(data))
                with open(os.path.join(IMAGES, name), "wb") as f:
                    f.write(data)
                now = time.time()
                with store.lock:
                    store.db["images"].append({
                        "id": name.split(".")[0], "file": name, "character": job["character"],
                        "scene": item["scene"], "traits": item["traits"], "look": item["look"],
                        "camera": item["camera"], "light": item["light"], "mode": job["mode"],
                        "seed": item["seed"] + got,
                        "width": int(round(width * upscale)) // 16 * 16,
                        "height": int(round(height * upscale)) // 16 * 16,
                        "refs": refs, "likeness": item["likeness"], "photo": item["photo"], "lora": lora,
                        "task": item["kind"] if refs else None, "english": english, "untranslated": failed,
                        "created": int(now), "star": False})
                    # The first image also pays for loading the model, so only later ones measure speed.
                    if got or job["done"]:
                        t = store.db["timings"].setdefault(job["mode"] + ("_ref" if refs else ""), [])
                        t.append(round(now - last, 1))
                        del t[:-10]
                    store.save()
                got, last = got + 1, now
                job["done"] += 1
                job["progress"] = 0
        if not got and not job["_cancel"]:
            raise UserError("The engine finished without an image. See the SwarmUI window for details.")

    def words(self, job, item, body):
        """The prompt in English, the translated request if there was one, and whether translating failed."""
        source = [item["scene"], *item["marks"], *(item["traits"] or {}).values()]
        try:
            english = {t: self.swarm.translate(t, body, lambda: job["_cancel"]) for t in source if ARABIC.search(t)}
            failed = False
        except (OSError, UserError, ValueError, KeyError, http.client.HTTPException) as err:
            # The model knows some Arabic, so the request still goes out as written and the picture says so.
            if not job["_cancel"]:
                print("Translation failed: %s" % err)
            english, failed = {}, True
        turn = lambda t: english.get(t, t)
        traits = {k: turn(v) for k, v in item["traits"].items()} if item["traits"] else None
        return item["build"](turn(item["scene"]), traits, [turn(m) for m in item["marks"]]), \
            english.get(item["scene"]), failed

    def pictures(self, job, body, item, lora):
        """Run the request. With the Krea2Edit nodes the workflow is completed first: the SwarmUI extension
        leaves out where the person is placed, which ties them to the pose in their photo."""
        known = None
        if "kreaeditfitmode" in body:
            known = self.swarm.node_inputs("Krea2EditModelPatch")
        if not known or not known & {"ref_position", "target_latent"}:
            yield from self.swarm.stream("GenerateText2ImageWS", body)
            return
        for n in range(body["images"]):  # A finished workflow has a fixed seed, so each image needs its own.
            if job["_cancel"]:
                return
            one = dict(body, images=1, seed=body["seed"] + n)
            flow = self.swarm.workflow(one)
            self.complete(flow, known, item["kind"] == "person" and LORAS[lora]["v2"])
            text = json.dumps(flow)
            if "${" not in text:  # Otherwise this SwarmUI fills the pictures in later, so leave it alone.
                one = {k: one[k] for k in ("images", "model", "width", "height", "seed", "steps", "loras", "loraweights")}
                one.update(prompt=item["scene"], comfyworkflowraw=text)
            else:
                print("SwarmUI's own ComfyUI nodes are missing, so the pose in the photo may be copied.")
            yield from self.swarm.stream("GenerateText2ImageWS", one)

    @staticmethod
    def complete(flow, known, free):
        sampler = next((n for n in flow.values() if "KSampler" in n["class_type"]), None)
        for node in flow.values():
            if node["class_type"] != "Krea2EditModelPatch":
                continue
            if "target_latent" in known and sampler:
                # Prepares the picture before drawing starts, which is faster on cards with little memory.
                node["inputs"].setdefault("target_latent", sampler["inputs"]["latent_image"])
            if "ref_position" in known and free:
                node["inputs"]["ref_position"] = BESIDE

    def edit_body(self, refs, likeness, kind):
        """The LoRA key and the SwarmUI parameters that make the picture from the reference images."""
        have, method = self.swarm.loras(), self.swarm.edit_method()
        key = next((k for k in LORA_ORDER[kind] if k in have), None)
        if not key:
            raise UserError("%s is not installed yet. Download it from the Setup page."
                            % LORAS[LORA_ORDER[kind][0]]["title"])
        if not method:
            raise UserError("SwarmUI needs the Krea2Edit extension for reference images.")
        pictures = []
        for name in refs:
            self.store.reference(name)
            with open(os.path.join(DATA, *name.split("/")), "rb") as f:
                pictures.append("data:%s;base64,%s" % (mime(name), base64.b64encode(f.read()).decode()))
        body = {"promptimages": "\n|||\n".join(pictures), "loras": have[key], "loraweights": "1"}
        old, new, grounding, _ = LIKENESS[kind][likeness]
        if method == "extension":
            # SwarmUI drops digits from parameter names, so "Krea2Edit Ref Boost" is "kreaeditrefboost".
            body.update(kreaeditgroundingresolution=grounding, kreaeditfitmode="fit",
                        kreaeditrefboost=new if LORAS[key]["v2"] else old)
        else:
            body.update(enablereferencelatents="index")
        return key, body


class Downloads:
    def __init__(self, swarm):
        self.swarm, self.state, self.lock = swarm, {}, threading.Lock()

    def start(self, key):
        if key not in FILES:
            raise UserError("Unknown model.")
        with self.lock:
            if self.state.get(key, {}).get("status") == "running":
                return
            self.state[key] = {"status": "running", "percent": 0, "speed": 0}
        threading.Thread(target=self.run, args=(key,), daemon=True).start()

    def run(self, key):
        m, st = FILES[key], self.state[key]
        try:
            ok = False
            for msg in self.swarm.stream("DoModelDownloadWS",
                                         {"url": m["url"], "type": m.get("type", "Diffusion-Models"), "name": m["file"]}):
                if "current_percent" in msg:
                    st["percent"], st["speed"] = msg["current_percent"], msg.get("per_second", 0)
                ok = ok or bool(msg.get("success"))
            if not ok:
                raise UserError("The download stopped before it finished. Try again.")
            try:
                self.swarm.refresh()
            except (OSError, UserError, ValueError, http.client.HTTPException):
                pass  # The file is there. The next picture refreshes again if the engine still misses it.
            st.update(status="done", percent=1)
        except Exception as err:
            st.update(status="failed", error=explain(err))


# ---------------------------------------------------------------- web server
class App:
    def __init__(self, host, port):
        self.store = Store()
        self.swarm = Swarm(host, port)
        self.jobs = Jobs(self.store, self.swarm)
        self.downloads = Downloads(self.swarm)
        settings = self.store.db["settings"]
        settings["detected"] = detect_specs()
        if not settings.get("specs"):
            settings["specs"] = dict(settings["detected"])
        self.store.save()

    def state(self, _):
        db = self.store.db
        with self.store.lock:
            timings = {k: round(sum(v) / len(v), 1) for k, v in db["timings"].items() if v}
            return {"characters": db["characters"], "images": db["images"][::-1], "settings": db["settings"],
                    "cameras": menu(CAMERAS), "lights": menu(LIGHTS), "drawn": DRAWN,
                    "plan": make_plan(db["settings"]["specs"]), "timings": timings,
                    "jobs": [Jobs.public(j) for j in self.jobs.jobs]}

    def engine(self, _):
        out = {"online": False, "backend": None, "installed": [], "downloads": self.downloads.state,
               "edit_method": None,
               "models": {k: {f: m[f] for f in ("title", "gb", "note")} for k, m in FILES.items()}}
        try:
            status = self.swarm.post("GetCurrentStatus", timeout=5)
            out.update(online=True, backend=status.get("backend_status"), installed=list(self.swarm.installed()))
            out["installed"] += self.swarm.loras()
            out["edit_method"] = self.swarm.edit_method()
        except (OSError, UserError, ValueError, http.client.HTTPException) as err:
            out["error"] = explain(err)
        return out

    def save_character(self, b):
        name = clean_text(b.get("name"), 60)
        if not name:
            raise UserError("Give the character a name.")
        fields = {"name": name, "traits": clean_traits(b.get("traits")), "photo": b.get("photo") or None}
        if fields["photo"]:
            self.store.reference(fields["photo"])
        with self.store.lock:
            if b.get("id"):
                c = self.store.character(b["id"])
                c.update(fields)
            else:
                c = dict(fields, id=uuid.uuid4().hex[:12], seed=random.randrange(1, 2 ** 31), cover=None,
                         created=int(time.time()))
                self.store.db["characters"].append(c)
            self.store.save()
            return c

    def delete_character(self, b):
        with self.store.lock:
            c = self.store.character(b.get("id"))
            self.store.db["characters"].remove(c)
            for i in self.store.db["images"]:
                if i["character"] == c["id"]:
                    i["character"] = None
            self.store.save()
        return {}

    def set_photo(self, b):
        """The photo that is sent with every picture of this character, so the face stays the same."""
        with self.store.lock:
            c = self.store.character(b.get("id"))
            self.store.reference(b.get("photo"))
            c["photo"] = b["photo"]
            self.store.save()
            return c

    def upload(self, b):
        """Keep a reference image. The page sends it as a JPEG that is already turned upright and scaled."""
        try:
            data = base64.b64decode(str(b.get("data", "")).split(",", 1)[-1], validate=True)
            w, h = int(b.get("width")), int(b.get("height"))
        except (TypeError, ValueError):
            raise UserError("This image could not be read.")
        if data[:3] != b"\xff\xd8\xff" or not (0 < w <= 4096 and 0 < h <= 4096):
            raise UserError("This image could not be read.")
        name = "%s_%dx%d.jpg" % (hashlib.sha256(data).hexdigest()[:32], w, h)
        with open(os.path.join(REFS, name), "wb") as f:
            f.write(data)
        return {"ref": "refs/" + name}

    def generate(self, b):
        character = self.store.character(b["character"]) if b.get("character") else None
        mode, look, aspect, locked = b.get("mode"), b.get("look", "photo"), b.get("aspect", "1:1"), bool(b.get("locked"))
        if mode not in MODES or look not in LOOKS:
            raise UserError("Unknown mode or look.")
        camera, light = b.get("camera") or "auto", b.get("light") or "auto"
        if camera not in ("auto", *CAMERAS) or light not in ("auto", *LIGHTS):
            raise UserError("Unknown camera or light.")
        refs, likeness = b.get("refs") or [], b.get("likeness") or "balanced"
        if not isinstance(refs, list) or len(refs) > 2 or likeness not in LIKENESS["edit"]:
            raise UserError("Use one or two reference images.")
        photo = character.get("photo") if character and b.get("photo") else None
        if photo and len(refs) > 1:
            raise UserError("Remove one reference image to use the character's photo.")
        shapes = [self.store.reference(r) for r in refs]
        shape = shapes[0] if refs else None
        # One picture can be changed in place, or show a person who should appear in a new picture.
        fresh = len(refs) == 1 and not photo and b.get("task") == "person"
        kind = "person" if photo or len(refs) > 1 or fresh else "edit"
        has_scene_image = bool(refs) and not fresh
        if has_scene_image:
            look = "none"  # The picture sets the style. Look text would fight with it.
        dimensions(1024, aspect, shape)
        if photo:
            self.store.reference(photo)
            refs = refs + [photo]  # The person always comes last.
        try:
            count = max(1, min(8, int(b.get("count", 1))))
        except (TypeError, ValueError):
            raise UserError("Images per scene must be a number.")
        text = str(b.get("prompt", ""))
        # One scene per line, unless the person asked for a single long prompt.
        scenes = [clean_text(t, 4000) for t in (text.splitlines() if b.get("split") else [" ".join(text.split())])]
        scenes = [t for t in scenes if t][:30]
        if not scenes:
            raise UserError("Write a prompt first.")
        traits = None
        if character and not refs:  # A reference already shows the person.
            traits = character["traits"] if locked else clean_traits(b.get("traits") or character["traits"])
        marks = [t for t in (character["traits"].get(k) for k in ("marks", "extra")) if t] if photo else []
        items = []
        for scene in scenes:
            seed = random.randrange(1, 2 ** 31)
            if character and locked and not refs:
                used = sum(1 for i in self.store.db["images"]
                           if i["character"] == character["id"] and i["scene"] == scene
                           and (i.get("camera", "auto"), i.get("light", "auto")) == (camera, light))
                seed = character["seed"] + used
            if kind == "person":
                def build(text, _, marks):
                    return reference_prompt(marks, text, look, camera, light, has_scene_image)
            else:
                def build(text, details, _):
                    return build_prompt(details, text, look, locked, camera, light)
            items.append({"count": count, "aspect": aspect, "seed": seed, "scene": scene, "traits": traits,
                          "look": look, "camera": camera, "light": light,
                          "refs": refs, "likeness": likeness if refs else None, "shape": shape,
                          "kind": kind, "photo": bool(photo), "marks": marks, "build": build})
        return self.jobs.add(items, mode, character["id"] if character else None, scenes[0][:80])

    def cancel(self, b):
        self.jobs.cancel(b.get("id"))
        return {}

    def star(self, b):
        with self.store.lock:
            img = self.store.image(b.get("id"))
            img["star"] = not img["star"]
            self.store.save()
        return {}

    def delete_image(self, b):
        with self.store.lock:
            img = self.store.image(b.get("id"))
            for c in self.store.db["characters"]:
                if c.get("photo") == "images/" + img["file"]:
                    raise UserError("This is the photo of %s. Give the character another photo first." % c["name"])
                if c.get("cover") == img["file"]:
                    c["cover"] = None
            self.store.db["images"].remove(img)
            self.store.save()
        try:
            os.remove(os.path.join(IMAGES, img["file"]))
        except OSError:
            pass
        return {}

    def save_specs(self, b):
        """Empty body: go back to what was detected."""
        with self.store.lock:
            settings = self.store.db["settings"]
            if b.get("reset"):
                settings["detected"] = detect_specs()
                settings["specs"] = dict(settings["detected"])
            else:
                try:
                    vram, ram = int(b.get("vram")), int(b.get("ram"))
                except (TypeError, ValueError):
                    raise UserError("VRAM and RAM must be numbers in GB.")
                if not (0 <= vram <= 512 and 0 <= ram <= 4096):
                    raise UserError("These numbers look wrong.")
                settings["specs"] = {"gpu": clean_text(b.get("gpu"), 80), "vram": vram, "ram": ram}
            self.store.db["timings"] = {}
            self.store.save()
        return {}

    def download(self, b):
        self.downloads.start(b.get("model"))
        return {}

    def open_folder(self, _):
        if sys.platform == "win32":
            os.startfile(IMAGES)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", IMAGES])
        return {}


GET = {"/api/state": "state", "/api/engine": "engine"}
POST = {"/api/" + n.replace("_", "-"): n for n in (
    "upload", "save_character", "delete_character", "set_photo", "generate", "cancel", "star", "delete_image",
    "save_specs", "download", "open_folder")}


def make_handler(app, port):
    allowed = {"127.0.0.1:%d" % port, "localhost:%d" % port}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, code, data, ctype="application/json; charset=utf-8", cache="no-store"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def trusted(self):
            # Stops other websites open in the browser from driving this app.
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in allowed and (not origin or urlparse(origin).netloc in allowed)

        def call(self, name, body):
            try:
                self.reply(200, getattr(app, name)(body))
            except Exception as err:
                self.reply(400, {"error": explain(err)})

        def do_GET(self):
            path = urlparse(self.path).path
            if not self.trusted():
                return self.reply(403, {"error": "forbidden"})
            if path in GET:
                return self.call(GET[path], {})
            if path == "/":
                with open(os.path.join(ROOT, "index.html"), "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            file = os.path.join(DATA, *path[1:].split("/"))
            if REF_NAME.fullmatch(path[1:]) and os.path.exists(file):
                with open(file, "rb") as f:
                    return self.reply(200, f.read(), mime(path), "max-age=31536000, immutable")
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if size > (20000000 if self.path == "/api/upload" else 1000000):
                self.close_connection = True
                return self.reply(413, {"error": "too large"})
            raw = self.rfile.read(size)
            if not self.trusted() or "application/json" not in (self.headers.get("Content-Type") or ""):
                return self.reply(403, {"error": "forbidden"})
            if self.path not in POST:
                return self.reply(404, {"error": "not found"})
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return self.reply(400, {"error": "bad json"})
            self.call(POST[self.path], body)

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=7860)
    p.add_argument("--swarm-port", type=int, default=7801)
    p.add_argument("--open", action="store_true", help="open the browser")
    a = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(App("127.0.0.1", a.swarm_port), a.port))
    url = "http://127.0.0.1:%d" % a.port
    print("Soul is running: " + url)
    print("Keep this window open. Close it to stop the app.")
    if a.open:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
