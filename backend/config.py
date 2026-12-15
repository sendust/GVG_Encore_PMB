"""Configuration file handling (JSON), password hashing and signed session tokens.

All settings live in one JSON file (default: config.json next to this file, or --config).
The file is rewritten atomically whenever the admin page changes something.
"""
import base64
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

ROUTE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
NAME_RE = re.compile(r"^[ -~]{1,8}$")          # Encore panel name: printable ASCII, max 8

DEFAULT_KEYPAD = {
    # VideoTP keypad (capture 2026-12-14): 17..32 = 1 2 3 _ / 4 5 6 _ / 7 8 9 _ / _ 0 _ _
    "enabled": True,           # verified against VideoTP capture: 17 -> "SRC-", digits append, CE deletes one char
    "prefix_key": 17,          # first key from an empty entry selects the prefix ("SRC-")
    "prefix": "SRC-",
    "digits": {"1": 17, "2": 18, "3": 19, "4": 21, "5": 22, "6": 23,
               "7": 25, "8": 26, "9": 27, "0": 30},
}

DEFAULT_CONFIG = {
    "http": {"host": "0.0.0.0", "port": 8080},
    "encore": {"primary": "192.168.21.2", "backup": "192.168.21.3", "port": 6000},
    "local_ip": "192.168.21.240",
    "admin_password": "",              # pbkdf2 hash; empty = first admin login sets it
    "session_secret": "",
    "session_hours": 12,
    "sources_file": "sources.json",
    "dests_file": "dests.json",
    "log_dir": "logs",
    "state_file": "state.json",         # runtime state (protect timeouts)
    "protect_timeout_hours": 12,
    "max_dsts_per_panel": 32,           # first 8 sit on the PMB buses, the rest are loaded onto a bus when used
    "offbus_refresh_sec": 300,          # while idle, re-read off-bus destinations older than this (0 = never)        # protect made in the web UI is released after this (0 = never)
    "keypad": DEFAULT_KEYPAD,
    "own_protect_lamps": [7],           # Prot lamp value(s) meaning "protected by this panel" (blinking)
    "aliases": {},                      # source aliases  "SRC-1": "Color Bar"
    "dst_aliases": {},                  # destination aliases  "DST-202": "STUDIO A PGM"
    "panels": [],                       # see panel_defaults()
}


def panel_defaults(route, name, port=6000, local_ip=""):
    return {
        "route": route,                 # http path: /<route>
        "name": name,                   # Encore panel name (sign-on), max 8 chars
        "port": port,                   # local UDP port: 6000 (Encore always replies to port 6000)
        "local_ip": local_ip,           # one IP per panel (empty = global local_ip)
        "password": "",                 # pbkdf2 hash of the user password for this route
        "dsts": [],                     # destination names (max_dsts_per_panel; first 8 start on the buses)
        "enabled": True,
        "load_buses": True,             # load dsts onto buses after every sign-on
    }


def hash_password(pw, iterations=200_000):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iterations)
    return f"pbkdf2${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def check_password(pw, stored):
    try:
        _, it, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it))
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except (ValueError, AttributeError):
        return False


class Config:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.base = os.path.dirname(self.path)
        self.lock = threading.RLock()
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}
        merged = copy.deepcopy(DEFAULT_CONFIG)
        merged.update(data)
        for k in ("http", "encore", "keypad"):
            d = copy.deepcopy(DEFAULT_CONFIG[k])
            d.update(data.get(k, {}))
            merged[k] = d
        self.data = merged
        if not self.data["session_secret"]:
            self.data["session_secret"] = secrets.token_hex(32)
        self.save()

    def file(self, key):
        p = self.data[key]
        return p if os.path.isabs(p) else os.path.join(self.base, p)

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)

    # ---- panels
    def panel(self, route):
        for p in self.data["panels"]:
            if p["route"].lower() == route.lower():
                return p
        return None

    def panel_ip(self, p):
        return p.get("local_ip") or self.data["local_ip"]

    def next_free_ip(self):
        """Encore replies to port 6000 only, so each panel needs its own IP."""
        used = {self.panel_ip(p) for p in self.data["panels"]}
        base = self.data["local_ip"]
        if base not in used:
            return base
        head, last = base.rsplit(".", 1)
        for n in range(int(last) + 1, 255):
            ip = f"{head}.{n}"
            if ip not in used:
                return ip
        return ""

    def validate_panel(self, p, old_route=None):
        if not ROUTE_RE.match(p.get("route", "")):
            return "route: 1..32 chars of A-Z a-z 0-9 _ -"
        if p["route"].lower() in ("admin", "api", "static"):
            return "route name reserved"
        if not NAME_RE.match(p.get("name", "")):
            return "panel name: 1..8 printable ASCII chars"
        for q in self.data["panels"]:
            if old_route and q["route"].lower() == old_route.lower():
                continue
            if q["route"].lower() == p["route"].lower():
                return "route already exists"
            if q["name"].lower() == p["name"].lower():
                return "panel name already used by route " + q["route"]
            if self.panel_ip(q) == self.panel_ip(p):
                return f"IP {self.panel_ip(p)} already used by route {q['route']} (one IP per panel)"
        if p.get("local_ip") and not re.match(r"^\d+\.\d+\.\d+\.\d+$", p["local_ip"]):
            return "local IP: a.b.c.d"
        port = p.get("port")
        if not isinstance(port, int) or not (1 <= port <= 65535):
            return "port: 6000"
        mx = int(self.data.get("max_dsts_per_panel", 32))
        if len(p.get("dsts", [])) > mx:
            return f"max {mx} destinations per panel"
        return None

    # ---- sessions
    def make_token(self, scope):
        exp = int(time.time() + self.data["session_hours"] * 3600)
        msg = f"{scope}|{exp}"
        sig = hmac.new(self.data["session_secret"].encode(), msg.encode(), hashlib.sha256).hexdigest()
        return f"{exp}.{sig}"

    def check_token(self, scope, token):
        try:
            exp, sig = token.split(".")
            if int(exp) < time.time():
                return False
            msg = f"{scope}|{exp}"
            good = hmac.new(self.data["session_secret"].encode(), msg.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(good, sig)
        except (ValueError, AttributeError):
            return False

    # ---- source / destination lists
    def load_list(self, key):
        try:
            with open(self.file(key), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def save_list(self, key, items):
        tmp = self.file(key) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=0)
        os.replace(tmp, self.file(key))
