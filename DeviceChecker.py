#!/usr/bin/env python3
"""
bot.py — MLBB DEV ID Checker Telegram Bot
Single-file Telegram bot wrapping the existing check.py engine.

Setup:
  1. pip install python-telegram-bot==20.7 pycryptodome zstandard colorama
  2. Edit BOT_TOKEN, ADMIN_ID below.
  3. python bot.py

Free access - no key required.
No emoji. Unicode smallcaps presentation.
"""

# ═══════════════════════════════════════════════════════════════
#  IMPORTS
# ═══════════════════════════════════════════════════════════════

import os
import sys
import io
import re
import json
import time
import socket
import struct
import zlib
import random
import sqlite3
import logging
import datetime
import threading
import zipfile
import asyncio
import shutil
from enum import Enum
from typing import Any, Tuple, Optional, Dict, List
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed

# ═══════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════

BOT_TOKEN = "8692114721:AAHPrEcARioZVfkt4NqnxzGF395HyFMlmoo"
ADMIN_ID = 8477982865

# Telegram bot upload limits / free-access quota
MAX_FILE_SIZE = 20 * 1024 * 1024   # 20 MB (Telegram bot document limit)
MAX_LINES = 100_000                # hard cap on lines per upload
MAX_WORKERS = 150
DEFAULT_WORKERS = 50
PROGRESS_UPDATE_INTERVAL = 2
REQUEST_TIMEOUT = 3
RATE_LIMIT_PER_MIN = 30
DB_FILE = "bot.db"
RESULTS_DIR = "results"
UPLOAD_DIR = "uploads"
DB_DIR = "db"
DEVICE_DB_FILE = os.path.join(DB_DIR, "Device.txt")
DB_UPLOADS_DIR = os.path.join(DB_DIR, "uploads")

# Ban checker config (from ban.py)
BAN_CHECK_HOST = "login.ml.youngjoygame.com"
BAN_CHECK_PORT = 30021
BAN_PACKET_ID = 0x4e21
ROLE_REQUEST_PACKET_ID = 10002
ROLE_REQUEST_RESPONSE_ID = 10003
TERMINAL_ACK_PACKET_ID = 0x2714

NOTBAN_FILE = "Notban.txt"
FREE_BAN_LIMIT = 3

BULK_BAN_WORKERS = 130
BULK_BAN_PROGRESS_INTERVAL = 1.5
BULK_BAN_DB_FLUSH_INTERVAL = 3.0
BULK_BAN_SPEED_WINDOW = 15.0

# ═══════════════════════════════════════════════════════════════
#  THIRD-PARTY IMPORTS
# ═══════════════════════════════════════════════════════════════

try:
    import zstandard as zstd
    from Crypto.Cipher import AES
    from colorama import init as colorama_init
    colorama_init(autoreset=True)
except ImportError as e:
    print(f"Missing library: {e}")
    print("Install: pip install python-telegram-bot==20.7 pycryptodome zstandard colorama")
    sys.exit(1)

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)
from telegram.constants import ParseMode
from telegram.error import TelegramError

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("devbot")

# ═══════════════════════════════════════════════════════════════
#  CLEAN-TEXT HELPERS — no emoji + unicode smallcaps
# ═══════════════════════════════════════════════════════════════

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F0FF"
    "\U00002190-\U000021FF"
    "\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F"
    "\U0001F1E6-\U0001F1FF"
    "\U00002000-\U0000206F"
    "\U0000E000-\U0000F8FF"
    "]+",
    flags=re.UNICODE,
)


def strip_emoji(text: str) -> str:
    """Remove emojis and decorative symbols, collapse whitespace."""
    if text is None:
        return ""
    s = _EMOJI_RE.sub("", str(text))
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


_SMALLCAPS = str.maketrans({
    "a": "ᴀ", "b": "ʙ", "c": "ᴄ", "d": "ᴅ", "e": "ᴇ",
    "f": "ꜰ", "g": "ɢ", "h": "ʜ", "i": "ɪ", "j": "ᴊ",
    "k": "ᴋ", "l": "ʟ", "m": "ᴍ", "n": "ɴ", "o": "ᴏ",
    "p": "ᴘ", "q": "ǫ", "r": "ʀ", "s": "ꜱ", "t": "ᴛ",
    "u": "ᴜ", "v": "ᴠ", "w": "ᴡ", "x": "x", "y": "ʏ",
    "z": "ᴢ",
    "A": "ᴀ", "B": "ʙ", "C": "ᴄ", "D": "ᴅ", "E": "ᴇ",
    "F": "ꜰ", "G": "ɢ", "H": "ʜ", "I": "ɪ", "J": "ᴊ",
    "K": "ᴋ", "L": "ʟ", "M": "ᴍ", "N": "ɴ", "O": "ᴏ",
    "P": "ᴘ", "Q": "ǫ", "R": "ʀ", "S": "ꜱ", "T": "ᴛ",
    "U": "ᴜ", "V": "ᴠ", "W": "ᴡ", "X": "x", "Y": "ʏ",
    "Z": "ᴢ",
})


def _smallcaps_text(text: str) -> str:
    """Convert a plain-text run to unicode smallcaps."""
    return text.translate(_SMALLCAPS)


def sc(text: str) -> str:
    """
    Final presentation pass:
      - strip emojis
      - convert letters to unicode smallcaps
      - preserve HTML tags and <code>…</code> contents verbatim
    """
    if text is None:
        return ""

    s = strip_emoji(text)

    out = []
    i = 0
    in_code = False
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "<":
            j = s.find(">", i)
            if j == -1:
                out.append(s[i:])
                break
            tag = s[i:j + 1]
            out.append(tag)
            low = tag.lower()
            if low.startswith("<code") and not low.startswith("</code"):
                in_code = True
            elif low.startswith("</code"):
                in_code = False
            i = j + 1
            continue

        if in_code:
            out.append(ch)
            i += 1
            continue

        out.append(ch.translate(_SMALLCAPS))
        i += 1

    return "".join(out)


# ═══════════════════════════════════════════════════════════════
#  CHECK ENGINE (from check.py) — UNCHANGED
# ═══════════════════════════════════════════════════════════════

AES_KEY = bytes.fromhex("f5a193d50ade553e9835595f5cd75ddd")
AES_IV = b"\x00" * 16
LOGIN_HOST = "global-login.ml.youngjoygame.com"
LOGIN_PORT = 30021
DEFAULT_CLIENT_VERSION = "2.2.16.1235.1"
DEFAULT_CHANNEL = "and_usa"

HERO_ID_MAP = {
    1: "Miya", 2: "Balmond", 3: "Saber", 4: "Alice", 5: "Nana",
    6: "Tigreal", 7: "Alucard", 8: "Karina", 9: "Akai", 10: "Franco",
    11: "Bane", 12: "Bruno", 13: "Clint", 14: "Rafaela", 15: "Eudora",
    16: "Zilong", 17: "Fanny", 18: "Layla", 19: "Minotaur", 20: "Lolita",
    21: "Hayabusa", 22: "Freya", 23: "Gord", 24: "Natalia", 25: "Kagura",
    26: "Chou", 27: "Sun", 28: "Alpha", 29: "Ruby", 30: "Yi Sun-shin",
    31: "Moskov", 32: "Johnson", 33: "Cyclops", 34: "Estes", 35: "Hilda",
    36: "Aurora", 37: "Lapu-Lapu", 38: "Vexana", 39: "Roger", 40: "Karrie",
    41: "Gatotkaca", 42: "Harley", 43: "Irithel", 44: "Grock", 45: "Argus",
    46: "Odette", 47: "Lancelot", 48: "Diggie", 49: "Hylos", 50: "Zhask",
    51: "Helcurt", 52: "Pharsa", 53: "Lesley", 54: "Jawhead", 55: "Angela",
    56: "Gusion", 57: "Valir", 58: "Martis", 59: "Uranus", 60: "Hanabi",
    61: "Chang'e", 62: "Kaja", 63: "Selena", 64: "Aldous", 65: "Claude",
    66: "Vale", 67: "Leomord", 68: "Lunox", 69: "Hanzo", 70: "Belerick",
    71: "Kimmy", 72: "Kaja", 73: "Harith", 74: "Minsitthar", 75: "Kadita",
    76: "Faramis", 77: "Badang", 78: "Khufra", 79: "Granger", 80: "Guinevere",
    81: "Esmeralda", 82: "Terizla", 83: "X.Borg", 84: "Ling", 85: "Dyrroth",
    86: "Lylia", 87: "Baxia", 88: "Masha", 89: "Wanwan", 90: "Silvanna",
    91: "Cecilion", 92: "Carmilla", 93: "Atlas", 94: "Popol and Kupa",
    95: "Yu Zhong", 96: "Luo Yi", 97: "Benedetta", 98: "Khaleed", 99: "Barats",
    100: "Brody", 101: "Yve", 102: "Mathilda", 103: "Paquito", 104: "Gloo",
    105: "Beatrix", 106: "Phoveus", 107: "Natan", 108: "Aulus", 109: "Aamon",
    110: "Valentina", 111: "Edith", 112: "Floryn", 113: "Yin", 114: "Melissa",
    115: "Xavier", 116: "Julian", 117: "Fredrinn", 118: "Joy", 119: "Novaria",
    120: "Arlott", 121: "Ixia", 122: "Nolan", 123: "Cici", 124: "Chip",
    125: "Zhuxin", 126: "Suyou", 127: "Lukas", 128: "Kalea", 129: "Zetian",
}

DEVICE_MODELS = [
    "Xiaomi:23049PCD8G", "Xiaomi:2201123G", "Xiaomi:22011211C",
    "Xiaomi:23078PND5G", "Xiaomi:22101316G",
    "Xiaomi:Redmi Note 12", "Xiaomi:Redmi Note 12 Pro",
    "Xiaomi:Redmi Note 11", "Xiaomi:Redmi 12C", "Xiaomi:Redmi 10",
    "Xiaomi:Mi 11", "Xiaomi:Mi 11 Ultra", "Xiaomi:23013RK75G",
    "Xiaomi:2304FPN6DG", "Xiaomi:23054RA19I", "Xiaomi:22071219CG",
    "Xiaomi:2206123SC", "Xiaomi:220733SG", "Xiaomi:22041219NY",
]


class SdpDataType(Enum):
    INTEGER_POSITIVE = 0
    INTEGER_NEGATIVE = 1
    FLOAT = 2
    DOUBLE = 3
    STRING = 4
    LIST = 5
    DICT = 6
    STRUCT_BEGIN = 7
    STRUCT_END = 8


class SdpException(Exception):
    pass


class SdpStruct(dict):
    def __init__(self, data=None):
        super().__init__()
        self.data = b""
        self.offset = 0
        if isinstance(data, bytes):
            self.data = data
            self.offset = 0
            self._unpack_from_binary()
        elif data is not None:
            super().update(data)
            self._pack_to_binary()

    def _pack_to_binary(self):
        self.data = bytes([SdpDataType.STRUCT_BEGIN.value << 4])
        for tag, value in sorted(
            self.items(),
            key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0
        ):
            self._pack(tag, value)
        self.data += bytes([SdpDataType.STRUCT_END.value << 4])

    def _write_number(self, value: int) -> bytes:
        value = int(value)
        result = bytearray()
        while value >= 0x80:
            result.append((value & 0x7F) | 0x80)
            value >>= 7
        result.append(value & 0x7F)
        return bytes(result)

    def _pack_header(self, tag: int, data_type: SdpDataType):
        tag = int(tag)
        if tag < 15:
            self.data += bytes([(data_type.value << 4) | tag])
        else:
            self.data += bytes([(data_type.value << 4) | 15])
            self.data += self._write_number(tag)

    def _pack(self, tag: int, value: Any):
        if isinstance(value, bool):
            self._pack_header(tag, SdpDataType.INTEGER_POSITIVE)
            self.data += self._write_number(1 if value else 0)
        elif isinstance(value, int):
            if value < 0:
                self._pack_header(tag, SdpDataType.INTEGER_NEGATIVE)
                self.data += self._write_number(-value)
            else:
                self._pack_header(tag, SdpDataType.INTEGER_POSITIVE)
                self.data += self._write_number(value)
        elif isinstance(value, float):
            self._pack_header(tag, SdpDataType.DOUBLE)
            packed = struct.pack("<d", value)
            self.data += self._write_number(len(packed))
            self.data += packed
        elif isinstance(value, (str, bytes)):
            self._pack_header(tag, SdpDataType.STRING)
            encoded = value.encode("utf-8") if isinstance(value, str) else value
            self.data += self._write_number(len(encoded))
            self.data += encoded
        elif isinstance(value, list):
            self._pack_header(tag, SdpDataType.LIST)
            self.data += self._write_number(len(value))
            for item in value:
                self._pack(0, item)
        elif isinstance(value, dict):
            if isinstance(value, SdpStruct):
                self._pack_header(tag, SdpDataType.STRUCT_BEGIN)
                for k, v in sorted(
                    value.items(),
                    key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0
                ):
                    self._pack(k, v)
                self.data += bytes([SdpDataType.STRUCT_END.value << 4])
            else:
                self._pack_header(tag, SdpDataType.DICT)
                self.data += self._write_number(len(value))
                for k, v in sorted(
                    value.items(),
                    key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0
                ):
                    self._pack(0, k)
                    self._pack(0, v)
        else:
            raise SdpException(f"Unsupported type: {type(value)}")

    def _unpack_from_binary(self):
        if not self.data:
            return
        if self.data[0] >> 4 == SdpDataType.STRUCT_BEGIN.value:
            self.offset = 1
            while self.offset < len(self.data):
                tag, value = self._unpack()
                if isinstance(value, SdpDataType) and value == SdpDataType.STRUCT_END:
                    break
                self[tag] = value

    def _read_number(self) -> int:
        if self.offset >= len(self.data):
            raise SdpException("Unexpected end of SDP number")
        value = 0
        shift = 0
        while self.offset < len(self.data):
            byte = self.data[self.offset]
            self.offset += 1
            value |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                break
            shift += 7
            if shift > 63:
                raise SdpException("SDP integer too large")
        return value

    def _unpack(self) -> Tuple[int, Any]:
        if self.offset >= len(self.data):
            return 0, None
        header = self.data[self.offset]
        self.offset += 1
        tag = header & 0x0F
        dtype = header >> 4
        try:
            dt = SdpDataType(dtype)
        except ValueError:
            raise SdpException(f"Unknown SDP type: {dtype}")
        if tag == 15:
            tag = self._read_number()

        if dt == SdpDataType.INTEGER_POSITIVE:
            return tag, self._read_number()
        if dt == SdpDataType.INTEGER_NEGATIVE:
            return tag, -self._read_number()
        if dt == SdpDataType.FLOAT:
            length = self._read_number()
            if self.offset + length > len(self.data):
                raise SdpException("Invalid float length")
            value = struct.unpack("<f", self.data[self.offset:self.offset + length])[0]
            self.offset += length
            return tag, value
        if dt == SdpDataType.DOUBLE:
            length = self._read_number()
            if self.offset + length > len(self.data):
                raise SdpException("Invalid double length")
            value = struct.unpack("<d", self.data[self.offset:self.offset + length])[0]
            self.offset += length
            return tag, value
        if dt == SdpDataType.STRING:
            length = self._read_number()
            if self.offset + length > len(self.data):
                raise SdpException("Invalid string length")
            raw = self.data[self.offset:self.offset + length]
            self.offset += length
            try:
                return tag, raw.decode("utf-8")
            except UnicodeDecodeError:
                return tag, raw
        if dt == SdpDataType.LIST:
            length = self._read_number()
            value = []
            for _ in range(length):
                _, item = self._unpack()
                value.append(item)
            return tag, value
        if dt == SdpDataType.DICT:
            length = self._read_number()
            value = {}
            for _ in range(length):
                _, k = self._unpack()
                _, v = self._unpack()
                value[k] = v
            return tag, value
        if dt == SdpDataType.STRUCT_BEGIN:
            struct_data = {}
            while self.offset < len(self.data):
                sub_tag, sub_value = self._unpack()
                if isinstance(sub_value, SdpDataType) and sub_value == SdpDataType.STRUCT_END:
                    break
                struct_data[sub_tag] = sub_value
            return tag, SdpStruct(struct_data)
        if dt == SdpDataType.STRUCT_END:
            return tag, SdpDataType.STRUCT_END
        raise SdpException(f"Unsupported SDP type: {dt}")

    def __repr__(self):
        return f"SdpStruct({dict(self)})"

    def copy(self):
        return SdpStruct(super().copy())

    def update(self, other):
        super().update(other)
        self._pack_to_binary()


def unwrap_sdp(value: Any, max_depth: int = 10) -> Any:
    current = value
    for _ in range(max_depth):
        if isinstance(current, SdpStruct):
            if len(current) == 1:
                current = next(iter(current.values()))
                continue
            return current
        if isinstance(current, dict):
            if len(current) == 1:
                only = next(iter(current.values()))
                if isinstance(only, (SdpStruct, dict, list)):
                    current = only
                    continue
            return current
        if isinstance(current, list):
            if len(current) == 1:
                current = current[0]
                continue
            return current
        break
    return current


def scalar_value(value: Any, default: Any = None) -> Any:
    value = unwrap_sdp(value)
    if isinstance(value, (int, float, str, bool)):
        return value
    return default


def safe_int(value: Any, default: int = 0) -> int:
    value = unwrap_sdp(value)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except (ValueError, TypeError):
            return default
    if isinstance(value, dict):
        for k in (0, 1, "0", "1"):
            if k in value:
                inner = unwrap_sdp(value[k])
                if inner is not value:
                    return safe_int(inner, default)
    if isinstance(value, list):
        if len(value) == 1:
            return safe_int(value[0], default)
    return default


def safe_str(value: Any, default: str = "N/A") -> str:
    value = unwrap_sdp(value)
    if value is None:
        return default
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", errors="replace")
        except Exception:
            return default
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return default


def get_tag(obj: Any, tag: int, default: Any = None) -> Any:
    if not isinstance(obj, dict):
        return default
    if tag in obj:
        return obj[tag]
    skey = str(tag)
    if skey in obj:
        return obj[skey]
    return default


_RANK_DEFS = [
    (0, 3, "Warrior III"), (4, 7, "Warrior II"), (8, 11, "Warrior I"),
    (12, 16, "Elite III"), (17, 21, "Elite II"), (22, 26, "Elite I"),
    (27, 31, "Master IV"), (32, 36, "Master III"), (37, 41, "Master II"),
    (42, 46, "Master I"),
    (47, 52, "Grandmaster V"), (53, 58, "Grandmaster IV"),
    (59, 64, "Grandmaster III"), (65, 70, "Grandmaster II"),
    (71, 76, "Grandmaster I"),
    (77, 82, "Epic V"), (83, 88, "Epic IV"), (89, 94, "Epic III"),
    (95, 100, "Epic II"), (101, 106, "Epic I"),
    (107, 112, "Legend V"), (113, 118, "Legend IV"),
    (119, 124, "Legend III"), (125, 130, "Legend II"), (131, 136, "Legend I"),
]


def map_rank(p: Any) -> str:
    p = safe_int(p, -1)
    for lo, hi, name in _RANK_DEFS:
        if lo <= p <= hi:
            return name
    if 137 <= p <= 161:
        return f"Mythic {p - 136}"
    if 162 <= p <= 186:
        return f"Mythical Honor {p - 136}"
    if 187 <= p <= 236:
        return f"Mythical Glory {p - 136}"
    if 237 <= p <= 9999:
        return f"Mythical Immortal {p - 136}"
    return "N/A"


def map_collector_point(point: int) -> str:
    point = safe_int(point, 0)
    if point < 1000:
        return "No Tier"
    tiers = [
        (1000, 4000, "Amateur Collector"),
        (4000, 10000, "Junior Collector"),
        (10000, 22000, "Seasoned Collector"),
        (22000, 44000, "Expert Collector"),
        (44000, 84000, "Renowned Collector"),
        (84000, 160000, "Exalted Collector"),
        (160000, 280000, "Mega Collector"),
        (280000, float("inf"), "World Collector"),
    ]
    for min_p, max_p, name in tiers:
        if min_p <= point < max_p:
            if name == "World Collector":
                return name
            per_level = (max_p - min_p) / 5
            level = int((point - min_p) // per_level)
            level = max(0, min(level, 4))
            roman = ["V", "IV", "III", "II", "I"][level]
            return f"{name} {roman}"
    return "Unknown"


def format_timestamp(ts: Any) -> str:
    ts = unwrap_sdp(ts)
    if ts in (None, "", 0, "0"):
        return "N/A"
    if isinstance(ts, (list, tuple, dict)):
        return "N/A"
    try:
        t = float(ts)
        if t > 100000000000:
            t /= 1000
        if t < 946684800:
            return "N/A"
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "N/A"


class BaseConnection:
    def __init__(self, host: str, port: int):
        self.host = host
        self.port = int(port)
        self.sequence = 1
        self.socket: Optional[socket.socket] = None
        self.queue_data = b""

    def connect(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.settimeout(REQUEST_TIMEOUT)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.connect((self.host, int(self.port)))

    def cleanup(self):
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass
            self.socket = None
        self.sequence = 1
        self.queue_data = b""

    def send_data(self, cmd_id: int, sdp: SdpStruct):
        if not self.socket:
            raise ConnectionError("Socket not connected")
        packet = SdpStruct({
            0: int(cmd_id),
            1: int(self.sequence),
            5: sdp.data,
        }).data
        buf = zstd.compress(packet)
        flags = (len(buf) + 4) | (16 << 24)
        self.socket.sendall(flags.to_bytes(4, "big") + buf)
        self.sequence += 1

    def recv_data(self) -> Tuple[Optional[int], Optional[SdpStruct]]:
        try:
            while len(self.queue_data) < 4:
                data = self.socket.recv(4096)
                if not data:
                    return None, None
                self.queue_data += data

            flags = int.from_bytes(self.queue_data[:4], "big")
            size = flags & 0xFFFFFF
            comp = flags >> 24

            if size < 4:
                return None, None

            while len(self.queue_data) < size:
                data = self.socket.recv(4096)
                if not data:
                    return None, None
                self.queue_data += data

            data = self.queue_data[4:size]
            self.queue_data = self.queue_data[size:]

            if comp == 1:
                data = zlib.decompress(data)
            elif comp == 16:
                data = zstd.decompress(data)
            elif comp == 2:
                cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
                if len(data) % 16:
                    data = data[:-1]
                data = cipher.decrypt(data).rstrip(b"\x00")
            elif comp == 3:
                cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
                if len(data) % 16:
                    data = data[:-1]
                data = cipher.decrypt(data).rstrip(b"\x00")
                data = zlib.decompress(data)
            elif comp == 18:
                cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
                if len(data) % 16:
                    data = data[:-1]
                decoded = cipher.decrypt(data).rstrip(b"\x00")
                data = zstd.decompress(decoded)

            result = SdpStruct(data)
            cmd = safe_int(get_tag(result, 0, None), -1)
            if cmd == -1:
                return None, None

            res = get_tag(result, 6, None)
            if res is None:
                res = get_tag(result, 5, None)
            if res is None:
                return cmd, None

            if isinstance(res, bytes):
                try:
                    return cmd, SdpStruct(res)
                except Exception:
                    return cmd, None
            if isinstance(res, SdpStruct):
                return cmd, res
            if isinstance(res, dict):
                return cmd, SdpStruct(res)
            return cmd, None

        except socket.timeout:
            return -1, None
        except Exception:
            return None, None


class GameConnection(BaseConnection):
    def __init__(self, device_id: str, device_model: Optional[str] = None):
        super().__init__(LOGIN_HOST, LOGIN_PORT)
        self.device_id = device_id
        self.device_model = device_model or random.choice(DEVICE_MODELS)

        parts = device_id.split("_")
        device_info = "_".join(parts[1:]) if len(parts) >= 2 else device_id

        self.imei_md5 = device_info[:32] if len(device_info) >= 32 else device_info
        self.android_id = device_info[32:48] if len(device_info) >= 48 else ""
        self.advertising_id = device_info[48:] if len(device_info) > 48 else ""

        self.channel = DEFAULT_CHANNEL
        self.client_version = DEFAULT_CLIENT_VERSION

        self.account_id = 0
        self.session_key = ""
        self.zone_id = 0
        self.game_server_host = ""
        self.game_server_port = 0
        self.creation_ts = 0

    def login_to_login_server(self) -> bool:
        try:
            if self.host != LOGIN_HOST or self.port != LOGIN_PORT:
                self.cleanup()
                self.host = LOGIN_HOST
                self.port = LOGIN_PORT
                self.connect()

            login_data = SdpStruct({
                0: self.device_id,
                1: f"gps_adid={self.advertising_id}&android_id={self.android_id}&device_unique_id={self.imei_md5}",
                2: self.client_version,
                3: self.channel,
                4: "en",
            })
            self.send_data(1, login_data)
            cmd, res = self.recv_data()

            if cmd != 2 or not res:
                return False

            self.account_id = safe_int(get_tag(res, 0, 0), 0)
            session_raw = unwrap_sdp(get_tag(res, 1, ""))
            if isinstance(session_raw, bytes):
                try:
                    session_raw = session_raw.decode("utf-8")
                except Exception:
                    pass
            self.session_key = str(session_raw) if session_raw is not None else ""

            zone_value = unwrap_sdp(get_tag(res, 2, 0))
            if isinstance(zone_value, list):
                self.zone_id = safe_int(zone_value[0], 0) if zone_value else 0
            elif isinstance(zone_value, dict):
                self.zone_id = safe_int(get_tag(zone_value, 0, 0), 0)
            else:
                self.zone_id = safe_int(zone_value, 0)

            self.creation_ts = safe_int(unwrap_sdp(get_tag(res, 3, 0)), 0)

            return bool(self.account_id and self.session_key and self.zone_id)
        except Exception:
            return False

    def get_game_server(self) -> bool:
        try:
            req = SdpStruct({
                0: self.account_id,
                1: self.session_key,
                2: self.client_version,
                5: self.zone_id,
                6: self.channel,
            })
            self.send_data(5, req)
            cmd, res = self.recv_data()
            if cmd != 6 or not res:
                return False
            host_port = unwrap_sdp(get_tag(res, 1, ""))
            if not isinstance(host_port, str) or ":" not in host_port:
                return False
            host, port_str = host_port.rsplit(":", 1)
            port = safe_int(port_str, 0)
            if not host or not port:
                return False
            self.game_server_host = host
            self.game_server_port = port
            return True
        except Exception:
            return False

    def connect_to_game_server(self, max_retries: int = 3) -> bool:
        for _ in range(max_retries):
            try:
                self.cleanup()
                self.host = self.game_server_host
                self.port = int(self.game_server_port)
                self.connect()

                auth = SdpStruct({
                    0: self.account_id,
                    1: self.session_key,
                    2: self.zone_id,
                    4: self.client_version,
                    13: self.channel,
                    15: self.device_id,
                })
                self.send_data(10001, auth)
                self.send_data(10101, SdpStruct({0: 0, 2: 2}))

                timeout_count = 0
                while timeout_count < 2:
                    cmd, res = self.recv_data()
                    if cmd is None:
                        break
                    if cmd == -1:
                        timeout_count += 1
                        continue
                    if cmd == 10002:
                        return True
            except Exception:
                continue
        return False

    def get_role_detail(self, role_id: int) -> Optional[SdpStruct]:
        try:
            self.send_data(11153, SdpStruct({1: safe_int(role_id, 0)}))
            timeout_count = 0
            while timeout_count < 2:
                cmd, res = self.recv_data()
                if cmd is None:
                    break
                if cmd == -1:
                    timeout_count += 1
                    continue
                if cmd == 11154:
                    return res
                if cmd == 20001:
                    continue
        except Exception:
            pass
        return None

    def get_role_info(self, role_id: int, zone_id: int) -> Optional[SdpStruct]:
        try:
            self.send_data(10143, SdpStruct({
                0: safe_int(role_id, 0),
                1: safe_int(zone_id, 0),
            }))
            timeout_count = 0
            while timeout_count < 2:
                cmd, res = self.recv_data()
                if cmd is None:
                    break
                if cmd == -1:
                    timeout_count += 1
                    continue
                if cmd == 10144:
                    return res
                if cmd == 20001:
                    continue
        except Exception:
            pass
        return None


def extract_player_data(result, role_info=None, creation_ts=0) -> Optional[Dict]:
    if result is None:
        return None
    try:
        def find_player(value, depth=0):
            if depth > 10:
                return None
            if isinstance(value, dict):
                if get_tag(value, 0, None) is not None and (
                    get_tag(value, 2, None) is not None
                    or get_tag(value, 3, None) is not None
                    or get_tag(value, 8, None) is not None
                ):
                    return value
                for v in value.values():
                    r = find_player(v, depth + 1)
                    if r:
                        return r
            elif isinstance(value, list):
                for item in value:
                    r = find_player(item, depth + 1)
                    if r:
                        return r
            return None

        player = find_player(result)
        if not player:
            return None

        role_info = unwrap_sdp(role_info)
        if isinstance(role_info, list):
            role_info = unwrap_sdp(role_info[0]) if role_info else {}
        if not isinstance(role_info, dict):
            role_info = {}

        player_id = safe_int(get_tag(player, 0, 0), 0)
        server = safe_int(get_tag(player, 1, 0), 0)
        nickname = safe_str(get_tag(player, 2, "N/A"), "N/A")
        level = safe_int(get_tag(player, 3, 0), 0)
        skin_count = safe_int(get_tag(player, 83, 0), 0)

        hero_count = safe_int(get_tag(role_info, 9, 0), 0)

        tag_95 = safe_int(get_tag(player, 95, 0), 0)
        tag_8 = safe_int(get_tag(player, 8, 0), 0)
        high_rank = map_rank(tag_95) if tag_95 > 0 else "N/A"
        current_rank = map_rank(tag_8) if tag_8 > 0 else "N/A"
        achievement_points = safe_int(get_tag(player, 7, 0), 0)

        location = "N/A"
        loc_data = get_tag(player, 71, None)
        if isinstance(loc_data, list):
            parts = [safe_str(x, "") for x in loc_data]
            parts = [p for p in parts if p]
            if len(parts) >= 2:
                location = ", ".join(parts)
        elif isinstance(loc_data, str) and loc_data.strip():
            location = loc_data.strip()

        last_login = safe_int(get_tag(player, 5, 0), 0)
        last_login_str = format_timestamp(last_login)
        last_login_country = safe_str(get_tag(player, 87, "N/A"), "N/A")
        create_account_country = safe_str(get_tag(player, 97, "N/A"), "N/A")

        squad_icon = safe_str(get_tag(player, 31, ""), "")
        squad_name = safe_str(get_tag(player, 30, ""), "").replace("`", "").strip()
        squad = f"{squad_icon} {squad_name}".strip() if squad_name else "N/A"
        squad_id = safe_int(get_tag(role_info, 34, 0), 0)
        if not squad_id:
            squad_id = safe_int(get_tag(player, 34, 0), 0)
        if not squad_id:
            squad_id = safe_int(get_tag(player, 28, 0), 0)

        tag_136 = unwrap_sdp(get_tag(player, 136, {}))
        if not isinstance(tag_136, dict):
            tag_136 = {}
        collector_point = safe_int(get_tag(tag_136, 9, 0), 0)
        if collector_point <= 0:
            collector_point = safe_int(get_tag(tag_136, 1, 0), 0)
        collector_rank = safe_int(get_tag(tag_136, 10, 0), 0)
        if collector_rank <= 0:
            collector_rank = safe_int(get_tag(tag_136, 0, 0), 0)
        collector_tier = map_collector_point(collector_point)

        tag_91 = get_tag(player, 91, [])
        hero_history = []
        if isinstance(tag_91, list):
            for hid in reversed(tag_91):
                hid = safe_int(hid, -1)
                hero_history.append(HERO_ID_MAP.get(hid, f"Unknown({hid})"))
        hero_history_str = ", ".join(hero_history[:5]) if hero_history else "N/A"

        win_count = safe_int(get_tag(role_info, 22, 0), 0)
        total_battles = safe_int(get_tag(role_info, 77, 0), 0)
        if not total_battles:
            total_battles = safe_int(get_tag(player, 17, 0), 0)
        win_rate = f"{(win_count / total_battles * 100):.1f}%" if total_battles > 0 else "N/A"

        matches = win_count

        creation_date = "N/A"
        fallback_ts = safe_int(get_tag(player, 6, 0), 0)
        creation_ts_int = safe_int(creation_ts, 0)
        if creation_ts_int >= 1451577600:
            creation_date = format_timestamp(creation_ts_int)
        elif fallback_ts >= 1451577600:
            creation_date = format_timestamp(fallback_ts)

        return {
            "player_id": player_id,
            "server": server,
            "nickname": nickname,
            "level": level,
            "skin_count": skin_count,
            "hero_count": hero_count,
            "current_rank": current_rank,
            "high_rank": high_rank,
            "rank_points": achievement_points,
            "location": location,
            "last_login": last_login_str,
            "last_login_country": last_login_country,
            "create_account_country": create_account_country,
            "squad": squad,
            "squad_id": squad_id,
            "collector_point": collector_point,
            "collector_tier": collector_tier,
            "collector_rank": collector_rank,
            "hero_history": hero_history_str,
            "matches": matches,
            "win_rate": win_rate,
            "creation_date": creation_date,
        }
    except Exception:
        return None


class CheckResult:
    def __init__(self):
        self.valid = False
        self.invalid = False
        self.error = None
        self.info = {}
        self.timings = {"connect": 0.0, "request": 0.0, "parse": 0.0, "total": 0.0}
        self.error_type = None


def validate_dev_id(device_id: str, max_retries: int = 5) -> CheckResult:
    result = CheckResult()
    t_start = time.monotonic()

    if not device_id or not isinstance(device_id, str) or len(device_id.strip()) < 10:
        result.invalid = True
        result.error_type = "INVALID_FORMAT"
        result.timings["total"] = (time.monotonic() - t_start) * 1000
        return result

    device_id = device_id.strip()
    conn = None
    try:
        t0 = time.monotonic()
        conn = GameConnection(device_id)
        try:
            conn.connect()
        except socket.timeout:
            result.error = "Connection timeout"
            result.error_type = "TIMEOUT"
            result.timings["connect"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result
        except ConnectionRefusedError:
            result.error = "Connection refused"
            result.error_type = "CONNECTION_ERROR"
            result.timings["connect"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result
        except Exception as e:
            result.error = f"Connection error: {e}"
            result.error_type = "CONNECTION_ERROR"
            result.timings["connect"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        result.timings["connect"] = (time.monotonic() - t0) * 1000

        t0 = time.monotonic()
        if not conn.login_to_login_server():
            result.error = "Login server rejected or timed out"
            result.error_type = "LOGIN_FAILED"
            result.timings["request"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        if not conn.get_game_server():
            result.error = "Failed to get game server"
            result.error_type = "SERVER_ERROR"
            result.timings["request"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        if not conn.connect_to_game_server():
            result.error = "Failed to connect to game server"
            result.error_type = "SERVER_ERROR"
            result.timings["request"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        result.timings["request"] = (time.monotonic() - t0) * 1000

        t0 = time.monotonic()
        role_detail = conn.get_role_detail(conn.account_id)
        role_info = None
        if role_detail:
            role_info = conn.get_role_info(conn.account_id, conn.zone_id)

        if not role_detail:
            result.error = "No role detail received"
            result.error_type = "PARSING_ERROR"
            result.timings["parse"] = (time.monotonic() - t0) * 1000
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        player_data = extract_player_data(role_detail, role_info, conn.creation_ts)
        result.timings["parse"] = (time.monotonic() - t0) * 1000

        if not player_data:
            result.error = "Failed to parse player data"
            result.error_type = "PARSING_ERROR"
            result.timings["total"] = (time.monotonic() - t_start) * 1000
            return result

        result.valid = True
        result.info = {
            "device_id": device_id,
            "account_id": conn.account_id,
            "zone_id": conn.zone_id,
            "role_id": player_data.get("player_id", conn.account_id),
            "nickname": player_data.get("nickname", "N/A"),
            "level": player_data.get("level", 0),
            "rank": player_data.get("current_rank", "N/A"),
            "high_rank": player_data.get("high_rank", "N/A"),
            "rank_points": player_data.get("rank_points", 0),
            "created": player_data.get("creation_date", "N/A"),
            "last_login": player_data.get("last_login", "N/A"),
            "heroes": player_data.get("hero_count", 0),
            "skins": player_data.get("skin_count", 0),
            "collector": player_data.get("collector_tier", "N/A"),
            "server": player_data.get("server", 0),
            "win_rate": player_data.get("win_rate", "N/A"),
            "matches": player_data.get("matches", 0),
            "squad": player_data.get("squad", "N/A"),
            "location": player_data.get("location", "N/A"),
            "hero_history": player_data.get("hero_history", "N/A"),
        }

    except socket.timeout:
        result.error = "Timeout"
        result.error_type = "TIMEOUT"
    except ConnectionRefusedError:
        result.error = "Connection refused"
        result.error_type = "CONNECTION_ERROR"
    except Exception as e:
        result.error = str(e)
        result.error_type = "UNKNOWN"
    finally:
        if conn:
            conn.cleanup()

    result.timings["total"] = (time.monotonic() - t_start) * 1000
    return result


# ═══════════════════════════════════════════════════════════════
#  BAN CHECK ENGINE (integrated from ban.py) — UNCHANGED
# ═══════════════════════════════════════════════════════════════

BAN_REASONS_KNOWN = {
    "1": "Verbal Abuse / Inappropriate Avatar or Name",
    "2": "Toxic Behavior / In-Game Chat Violation",
    "3": "Intentional Feeding / AFK / Griefing",
    "7": "Illegal Diamond Top-up / Refund Fraud",
    "21": "Using Plug-in Apps to Compromise Competitive Fairness",
    "22": "Account Security Risk / Fraudulent Activity",
    "23": "Unauthorized Account Access",
    "88": "Device Hardware Ban (HWID)",
    "99": "Permanent System Security Violation",
}


class BanEvidence:
    def __init__(self):
        self.status: str = "UNKNOWN"
        self.confidence: int = 0
        self.evidence: List[str] = []
        self.packet_id: Optional[int] = None
        self.ban_code: Optional[str] = None
        self.reason: Optional[str] = None
        self.expires_at: Optional[str] = None
        self.raw_paths: List[str] = []
        self.score: int = 0
        self.explicit_clean: bool = False
        self.explicit_ban: bool = False
        self.permanent: bool = False

    def to_dict(self):
        return {
            "status": self.status, "confidence": self.confidence,
            "evidence": self.evidence,
            "packet_id": f"0x{self.packet_id:04x}" if self.packet_id is not None else None,
            "ban_code": self.ban_code, "reason": self.reason,
            "expires_at": self.expires_at, "raw_paths": self.raw_paths,
            "score": self.score, "explicit_clean": self.explicit_clean,
            "explicit_ban": self.explicit_ban, "permanent": self.permanent,
        }


def _extract_ban_reason_from_payload(sdp_data: Optional[SdpStruct]) -> Optional[str]:
    if sdp_data is None:
        return None
    try:
        payload = dict(sdp_data)
    except Exception:
        return None

    def _search(obj, depth=0):
        if depth > 5:
            return None
        if isinstance(obj, dict):
            if 'ban_reason' in obj:
                v = obj['ban_reason']
                if v not in (None, "", 0, "0", "false", "False"):
                    return str(v)
            for v in obj.values():
                if isinstance(v, (dict, list, SdpStruct)):
                    r = _search(v, depth + 1)
                    if r is not None:
                        return r
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (dict, list, SdpStruct)):
                    r = _search(item, depth + 1)
                    if r is not None:
                        return r
        return None

    return _search(payload)


def classify_ban_packet(pkt_id: int, sdp_data: Optional[SdpStruct]) -> BanEvidence:
    ev = BanEvidence()
    ev.packet_id = pkt_id

    if pkt_id == BAN_PACKET_ID:
        reason = _extract_ban_reason_from_payload(sdp_data)
        if reason is not None:
            ev.explicit_ban = True
            ev.ban_code = reason
            ev.reason = BAN_REASONS_KNOWN.get(reason, "UNKNOWN_BAN_REASON")
            ev.score = 100
            ev.confidence = 100
            ev.evidence.append(
                f"Validated ban packet 0x{pkt_id:04x} received with ban_reason={reason}"
            )
            ev.raw_paths.append("field[0].ban_reason")
            ev.status = "BANNED"
        else:
            ev.evidence.append(
                f"Packet 0x{pkt_id:04x} received but no ban_reason in payload — UNKNOWN"
            )
            ev.status = "UNKNOWN"
    return ev


def _looks_like_timestamp(value) -> bool:
    if not isinstance(value, int):
        return False
    return 946684800 <= value <= 4102444800


def _parse_expiration_fields(obj: Dict) -> Optional[str]:
    for key in ("end_time", "endtime", "expire_time", "expire_at", "expires_at", "ban_end_time"):
        if key in obj:
            val = obj[key]
            if _looks_like_timestamp(val):
                try:
                    dt = datetime.datetime.fromtimestamp(val, tz=datetime.timezone.utc)
                    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
                except Exception:
                    pass
    day = obj.get("endtime_day")
    hour = obj.get("endtime_hour")
    minute = obj.get("endtime_min")
    sec = obj.get("endtime_sec")
    if any(v is not None for v in (day, hour, minute, sec)):
        try:
            d = int(day) if day is not None else 0
            h = int(hour) if hour is not None else 0
            m = int(minute) if minute is not None else 0
            s = int(sec) if sec is not None else 0
            return f"Day {d}, {h:02d}:{m:02d}:{s:02d}"
        except (ValueError, TypeError):
            return None
    return None


class BanCheckerConnection:
    def __init__(self, device_id: str):
        self.host = BAN_CHECK_HOST
        self.port = BAN_CHECK_PORT
        self.sequence = 1
        self.socket = None
        self.queue_data = b""
        self.device_id = device_id

        parts = device_id.split('_')
        device_info = parts[1] if len(parts) >= 2 else device_id
        if len(parts) >= 3 and len(device_info) < 32:
            device_info = device_info + "_" + parts[2]

        if len(device_info) >= 32:
            self.imei_md5 = device_info[:32]
            self.android_id = device_info[32:48] if len(device_info) >= 48 else ""
            self.advertising_id = device_info[48:] if len(device_info) > 48 else ""
        else:
            self.imei_md5 = device_id
            self.android_id = ""
            self.advertising_id = ""

        self.channel = 'and_usa'
        self.client_version = '2.2.16.1232.1'
        self.account_id = 0
        self.session_key = ''
        self.zone_id = 0
        self.game_server_host = ''
        self.game_server_port = 0
        self.creation_ts = 0

    def connect(self, host=None, port=None):
        if host:
            self.host = host
        if port:
            self.port = port
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.settimeout(5)
        self.socket.connect((self.host, self.port))

    def cleanup(self):
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass
            self.sequence = 1
            self.socket = None

    def send_data(self, pkt_id, sdp):
        packet = SdpStruct({0: pkt_id, 1: self.sequence, 5: sdp.data}).data
        buf = zstd.compress(packet)
        flags = (len(buf) + 4) | (16 << 24)
        self.socket.sendall(flags.to_bytes(4, 'big') + buf)
        self.sequence += 1

    def recv_data(self):
        try:
            while len(self.queue_data) < 4:
                data = self.socket.recv(4096)
                if not data:
                    return None, None
                self.queue_data += data

            flags = int.from_bytes(self.queue_data[:4], 'big')
            size = flags & 0xFFFFFF
            compression_type = flags >> 24

            while len(self.queue_data) < size:
                data = self.socket.recv(4096)
                if not data:
                    return None, None
                self.queue_data += data

            data = self.queue_data[4:size]
            self.queue_data = self.queue_data[size:]

            if compression_type == 1:
                data = zlib.decompress(data)
            elif compression_type == 16:
                data = zstd.decompress(data)
            elif compression_type in (2, 3, 18):
                cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
                data = cipher.decrypt(data[:-1] if len(data) % 16 != 0 else data)
                data = data.rstrip(b'\x00')
                if compression_type == 3:
                    data = zlib.decompress(data)
                elif compression_type == 18:
                    data = zstd.decompress(data)

            result = SdpStruct(data)
            pkt_id = safe_int(get_tag(result, 0, None), -1)
            if pkt_id == -1:
                return None, None

            res = get_tag(result, 6, None)
            if res is None:
                res = get_tag(result, 5, None)
            if not res:
                return pkt_id, None
            if isinstance(res, bytes):
                return pkt_id, SdpStruct(res)
            if isinstance(res, SdpStruct):
                return pkt_id, res
            if isinstance(res, dict):
                return pkt_id, SdpStruct(res)
            return pkt_id, None

        except socket.timeout:
            return -1, None
        except Exception:
            return None, None


class BanCheckResult:
    def __init__(self):
        self.status = "UNKNOWN"
        self.evidence = None
        self.account_id = 0
        self.zone_id = 0
        self.created = "UNK"
        self.country = "UNK"
        self.error = None


def check_device_ban(device_id: str) -> BanCheckResult:
    result = BanCheckResult()

    if not device_id or not isinstance(device_id, str) or len(device_id.strip()) < 10:
        result.error = "Invalid device ID format"
        return result

    device_id = device_id.strip()
    conn = BanCheckerConnection(device_id)
    ban_packet_seen = False
    terminal_ack_seen = False
    acc = BanEvidence()

    try:
        conn.connect(BAN_CHECK_HOST, BAN_CHECK_PORT)
        conn.send_data(1, SdpStruct({
            0: conn.device_id,
            1: f'gps_adid={conn.advertising_id}&android_id={conn.android_id}&device_unique_id={conn.imei_md5}',
            2: conn.client_version,
            3: conn.channel,
            4: 'en'
        }))
        pkt_id, res = conn.recv_data()

        if pkt_id is None:
            result.error = "Login server closed connection"
            return result

        ev = classify_ban_packet(pkt_id, res)
        if ev.status == "BANNED":
            result.status = "BANNED"
            result.evidence = ev
            return result

        if pkt_id == 2 and res:
            conn.account_id = safe_int(get_tag(res, 0, 0), 0)
            session_raw = unwrap_sdp(get_tag(res, 1, ""))
            if isinstance(session_raw, bytes):
                try:
                    session_raw = session_raw.decode("utf-8")
                except Exception:
                    pass
            conn.session_key = str(session_raw) if session_raw is not None else ""
            zd = unwrap_sdp(get_tag(res, 2, 0))
            if isinstance(zd, dict):
                conn.zone_id = safe_int(get_tag(zd, 0, 0), 0)
            elif isinstance(zd, list) and zd:
                conn.zone_id = safe_int(zd[0], 0)
            else:
                conn.zone_id = safe_int(zd, 0)
            conn.creation_ts = safe_int(unwrap_sdp(get_tag(res, 3, 0)), 0)

            result.account_id = conn.account_id
            result.zone_id = conn.zone_id
            if conn.creation_ts >= 1451577600:
                result.created = format_timestamp(conn.creation_ts)
        else:
            result.error = f"Login failed (pkt={pkt_id})"
            return result

        conn.send_data(5, SdpStruct({
            0: conn.account_id, 1: conn.session_key,
            2: conn.client_version, 5: conn.zone_id, 6: conn.channel
        }))
        pkt_id, res = conn.recv_data()

        if pkt_id is None:
            result.error = "Game server selection response missing"
            return result

        ev = classify_ban_packet(pkt_id, res)
        if ev.status == "BANNED":
            result.status = "BANNED"
            result.evidence = ev
            return result

        if pkt_id == 6 and res:
            gs = unwrap_sdp(get_tag(res, 1, ""))
            if gs and isinstance(gs, str) and ':' in gs:
                conn.game_server_host, port_str = gs.rsplit(':', 1)
                conn.game_server_port = safe_int(port_str, 0)
            else:
                result.error = "Game server endpoint malformed"
                return result
        else:
            result.error = f"Failed to fetch Game Server (pkt={pkt_id})"
            return result

        conn.cleanup()
        conn.connect(conn.game_server_host, conn.game_server_port)
        conn.send_data(10001, SdpStruct({
            0: conn.account_id, 1: conn.session_key, 2: conn.zone_id,
            4: conn.client_version, 13: conn.channel, 15: conn.device_id
        }))
        conn.send_data(10101, SdpStruct({0: 0, 2: 2}))

        role_requested = False

        while True:
            pkt_id, res = conn.recv_data()

            if pkt_id is None:
                if ban_packet_seen:
                    result.status = "BANNED"
                    result.evidence = acc
                    return result
                result.error = "Game server closed connection before terminal ack"
                return result

            if pkt_id == -1:
                if ban_packet_seen:
                    result.status = "BANNED"
                    result.evidence = acc
                    return result
                result.error = "Role verification timed out"
                return result

            ev = classify_ban_packet(pkt_id, res)
            if ev.status == "BANNED":
                acc = ev
                ban_packet_seen = True
                result.status = "BANNED"
                result.evidence = acc
                return result

            if pkt_id == ROLE_REQUEST_PACKET_ID and not role_requested:
                conn.send_data(ROLE_REQUEST_RESPONSE_ID, SdpStruct({
                    0: conn.account_id, 1: conn.session_key, 2: conn.zone_id,
                    3: conn.client_version, 4: conn.channel, 5: conn.device_id
                }))
                role_requested = True
            elif pkt_id == TERMINAL_ACK_PACKET_ID:
                terminal_ack_seen = True
                if not ban_packet_seen:
                    result.status = "NOT BANNED"
                    clean_ev = BanEvidence()
                    clean_ev.status = "NOT BANNED"
                    clean_ev.confidence = 95
                    clean_ev.explicit_clean = True
                    clean_ev.evidence.append(
                        f"Handshake reached terminal ack 0x{pkt_id:04x} without any ban packet"
                    )
                    result.evidence = clean_ev
                    return result
                else:
                    result.status = "BANNED"
                    result.evidence = acc
                    return result

        if ban_packet_seen:
            result.status = "BANNED"
            result.evidence = acc
            return result
        result.error = "Handshake ended without terminal ack"
        return result

    except socket.timeout:
        if ban_packet_seen:
            result.status = "BANNED"
            result.evidence = acc
            return result
        result.error = "Network timeout"
        return result
    except ConnectionError as e:
        if ban_packet_seen:
            result.status = "BANNED"
            result.evidence = acc
            return result
        result.error = f"Connection error: {e}"
        return result
    except Exception as e:
        if ban_packet_seen:
            result.status = "BANNED"
            result.evidence = acc
            return result
        result.error = f"Unexpected: {e}"
        return result
    finally:
        conn.cleanup()


# ═══════════════════════════════════════════════════════════════
#  NOTBAN.TXT — thread-safe dedup file store
# ═══════════════════════════════════════════════════════════════

_notban_lock = threading.Lock()
_notban_cache: Optional[set] = None
_notban_cache_loaded = False


def _load_notban_cache() -> set:
    global _notban_cache, _notban_cache_loaded
    with _notban_lock:
        if _notban_cache_loaded and _notban_cache is not None:
            return _notban_cache
        ids = set()
        try:
            if os.path.exists(NOTBAN_FILE):
                with open(NOTBAN_FILE, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        d = line.strip()
                        if d:
                            ids.add(d)
        except Exception:
            log.exception("Failed to load %s", NOTBAN_FILE)
        _notban_cache = ids
        _notban_cache_loaded = True
        return _notban_cache


def ensure_notban_entry(device_id: str) -> bool:
    global _notban_cache, _notban_cache_loaded
    device_id = device_id.strip()
    if not device_id:
        return False

    cache = _load_notban_cache()
    with _notban_lock:
        if device_id in cache:
            return True
        try:
            with open(NOTBAN_FILE, "a", encoding="utf-8") as f:
                f.write(device_id + "\n")
            cache.add(device_id)
            return True
        except Exception:
            log.exception("Failed to append to %s", NOTBAN_FILE)
            return False


# ═══════════════════════════════════════════════════════════════
#  DEVICE LOG
# ═══════════════════════════════════════════════════════════════

_device_log_lock = threading.Lock()


def ensure_dirs():
    os.makedirs(DB_DIR, exist_ok=True)
    os.makedirs(DB_UPLOADS_DIR, exist_ok=True)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    if not os.path.exists(DEVICE_DB_FILE):
        try:
            with open(DEVICE_DB_FILE, "a", encoding="utf-8"):
                pass
        except Exception:
            log.exception("Failed to create Device.txt")


def append_device_log(telegram_id: int, device_id: str, status: str):
    try:
        os.makedirs(DB_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{telegram_id}|{device_id}|{status}|{ts}\n"
        with _device_log_lock:
            with open(DEVICE_DB_FILE, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        log.exception("Failed to append to Device.txt")


def save_uploaded_txt(telegram_id: int, content: str, original_name: str = "devices.txt") -> str:
    os.makedirs(DB_UPLOADS_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = os.path.basename(original_name)
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base) or "devices.txt"
    if not base.lower().endswith(".txt"):
        base += ".txt"
    unique = f"{telegram_id}_{ts}_{random.randint(1000, 9999)}_{base}"
    path = os.path.join(DB_UPLOADS_DIR, unique)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


# ═══════════════════════════════════════════════════════════════
#  DATABASE
# ═══════════════════════════════════════════════════════════════

_db_lock = threading.Lock()


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _migrate_not_banned_devices(c: sqlite3.Cursor):
    try:
        rows = c.execute("PRAGMA table_info(not_banned_devices)").fetchall()
    except sqlite3.OperationalError:
        return
    if not rows:
        return

    cols = {r[1] for r in rows}

    needed = {"first_seen", "last_checked", "source_user_id", "check_count"}
    if needed.issubset(cols):
        return

    log.warning("Migrating not_banned_devices. Old columns: %s", sorted(cols))

    c.execute("ALTER TABLE not_banned_devices RENAME TO not_banned_devices_old")

    c.execute("""
        CREATE TABLE not_banned_devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL UNIQUE,
            first_seen TEXT NOT NULL,
            last_checked TEXT NOT NULL,
            source_user_id INTEGER,
            check_count INTEGER DEFAULT 1
        )
    """)

    first_expr = "datetime('now')"
    if "created_at" in cols:
        first_expr = "COALESCE(created_at, datetime('now'))"
    elif "checked_at" in cols:
        first_expr = "COALESCE(checked_at, datetime('now'))"

    last_expr = "datetime('now')"
    if "checked_at" in cols:
        last_expr = "COALESCE(checked_at, datetime('now'))"

    src_expr = "checked_by" if "checked_by" in cols else "NULL"

    c.execute(f"""
        INSERT INTO not_banned_devices
            (device_id, first_seen, last_checked, source_user_id, check_count)
        SELECT
            device_id,
            {first_expr},
            {last_expr},
            {src_expr},
            1
        FROM not_banned_devices_old
        WHERE device_id IS NOT NULL AND device_id <> ''
    """)

    c.execute("DROP TABLE not_banned_devices_old")

    log.warning("not_banned_devices migration complete.")


def init_db():
    with _db_lock:
        conn = db_connect()
        c = conn.cursor()

        c.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                access_key TEXT,
                status TEXT DEFAULT 'active',
                created_at TEXT,
                last_seen TEXT,
                total_checks INTEGER DEFAULT 0,
                successful_checks INTEGER DEFAULT 0,
                failed_checks INTEGER DEFAULT 0,
                total_uploaded INTEGER DEFAULT 0,
                total_processed INTEGER DEFAULT 0
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS access_keys (
                key TEXT PRIMARY KEY,
                created_at TEXT,
                expires_at TEXT,
                max_uses INTEGER DEFAULT 0,
                used_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'active',
                created_by INTEGER
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                filename TEXT,
                file_size INTEGER,
                uploaded_at TEXT,
                total_lines INTEGER,
                processed INTEGER DEFAULT 0,
                valid INTEGER DEFAULT 0,
                invalid INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                result_file TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                device_id TEXT,
                status TEXT,
                nickname TEXT,
                level INTEGER,
                rank TEXT,
                skins INTEGER,
                heroes INTEGER,
                response_ms REAL,
                checked_at TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                action TEXT,
                details TEXT,
                created_at TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS free_ban_usage (
                user_id INTEGER NOT NULL,
                usage_date TEXT NOT NULL,
                checks_used INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, usage_date)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS not_banned_devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL UNIQUE,
                first_seen TEXT NOT NULL,
                last_checked TEXT NOT NULL,
                source_user_id INTEGER,
                check_count INTEGER DEFAULT 1
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS bulk_ban_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                filename TEXT,
                started_at TEXT,
                finished_at TEXT,
                total INTEGER,
                not_banned INTEGER DEFAULT 0,
                banned INTEGER DEFAULT 0,
                unknown INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                saved_to_db INTEGER DEFAULT 0,
                status TEXT DEFAULT 'running',
                result_zip TEXT
            )
        """)

        _migrate_not_banned_devices(c)

        c.execute("CREATE INDEX IF NOT EXISTS idx_checks_tid ON checks(telegram_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_checks_did ON checks(device_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_checks_at ON checks(checked_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_uploads_tid ON uploads(telegram_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_uploads_at ON uploads(uploaded_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_logs_tid ON logs(telegram_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_notban_checked_at ON not_banned_devices(last_checked)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_notban_src ON not_banned_devices(source_user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_bulk_jobs_tid ON bulk_ban_jobs(telegram_id)")

        conn.commit()
        conn.close()


def now_iso() -> str:
    return datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.datetime.utcnow().strftime("%Y-%m-%d")


def db_exec(query: str, params: tuple = ()) -> None:
    with _db_lock:
        conn = db_connect()
        try:
            conn.execute(query, params)
            conn.commit()
        finally:
            conn.close()


def db_query(query: str, params: tuple = ()) -> List[sqlite3.Row]:
    with _db_lock:
        conn = db_connect()
        try:
            return conn.execute(query, params).fetchall()
        finally:
            conn.close()


def db_query_one(query: str, params: tuple = ()) -> Optional[sqlite3.Row]:
    rows = db_query(query, params)
    return rows[0] if rows else None


_free_ban_quota_lock = threading.Lock()


def reserve_free_ban_check(telegram_id: int, limit: int = FREE_BAN_LIMIT) -> Tuple[bool, int, str]:
    date = today_str()
    with _free_ban_quota_lock:
        conn = db_connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT checks_used FROM free_ban_usage WHERE user_id = ? AND usage_date = ?",
                (telegram_id, date),
            ).fetchone()
            used = int(row["checks_used"]) if row else 0
            if used >= limit:
                conn.execute("COMMIT")
                return False, used, "LIMIT_REACHED"
            used += 1
            if row:
                conn.execute(
                    "UPDATE free_ban_usage SET checks_used = ? WHERE user_id = ? AND usage_date = ?",
                    (used, telegram_id, date),
                )
            else:
                conn.execute(
                    "INSERT INTO free_ban_usage (user_id, usage_date, checks_used) VALUES (?, ?, ?)",
                    (telegram_id, date, used),
                )
            conn.execute("COMMIT")
            return True, used, "OK"
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            log.exception("reserve_free_ban_check failed")
            return False, 0, "DB_ERROR"
        finally:
            conn.close()


def refund_free_ban_check(telegram_id: int):
    date = today_str()
    with _free_ban_quota_lock:
        conn = db_connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT checks_used FROM free_ban_usage WHERE user_id = ? AND usage_date = ?",
                (telegram_id, date),
            ).fetchone()
            if row:
                used = int(row["checks_used"])
                if used > 0:
                    conn.execute(
                        "UPDATE free_ban_usage SET checks_used = ? WHERE user_id = ? AND usage_date = ?",
                        (used - 1, telegram_id, date),
                    )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            log.exception("refund_free_ban_check failed")
        finally:
            conn.close()


def get_free_ban_usage(telegram_id: int) -> int:
    date = today_str()
    row = db_query_one(
        "SELECT checks_used FROM free_ban_usage WHERE user_id = ? AND usage_date = ?",
        (telegram_id, date),
    )
    return int(row["checks_used"]) if row else 0


def save_not_banned_device(device_id: str, account_id: int, zone_id: int,
                           created: str, country: str, checked_by: int) -> bool:
    try:
        with _db_lock:
            conn = db_connect()
            try:
                ts = now_iso()
                conn.execute(
                    "INSERT INTO not_banned_devices "
                    "(device_id, first_seen, last_checked, source_user_id, check_count) "
                    "VALUES (?, ?, ?, ?, 1) "
                    "ON CONFLICT(device_id) DO UPDATE SET "
                    "last_checked = excluded.last_checked, "
                    "source_user_id = excluded.source_user_id, "
                    "check_count = not_banned_devices.check_count + 1",
                    (device_id, ts, ts, checked_by),
                )
                conn.commit()
                return True
            finally:
                conn.close()
    except Exception:
        log.exception("save_not_banned_device failed")
        return False


# ═══════════════════════════════════════════════════════════════
#  ACCESS KEY SYSTEM (kept for admin, not enforced for users)
# ═══════════════════════════════════════════════════════════════

def get_user(telegram_id: int) -> Optional[sqlite3.Row]:
    return db_query_one("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))


def upsert_user(telegram_id: int, username: str = "", first_name: str = ""):
    existing = get_user(telegram_id)
    if existing:
        db_exec(
            "UPDATE users SET username = ?, first_name = ?, last_seen = ? WHERE telegram_id = ?",
            (username or existing["username"], first_name or existing["first_name"], now_iso(), telegram_id),
        )
    else:
        db_exec(
            "INSERT INTO users (telegram_id, username, first_name, access_key, status, created_at, last_seen) "
            "VALUES (?, ?, ?, NULL, 'active', ?, ?)",
            (telegram_id, username, first_name, now_iso(), now_iso()),
        )


def is_key_valid(key: str) -> Tuple[bool, str]:
    if not key:
        return False, "No key"
    row = db_query_one("SELECT * FROM access_keys WHERE key = ?", (key,))
    if not row:
        return False, "Key not found"
    if row["status"] != "active":
        return False, "Key revoked"
    if row["expires_at"]:
        try:
            exp = datetime.datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
            if datetime.datetime.utcnow() > exp:
                return False, "Key expired"
        except Exception:
            pass
    if row["max_uses"] and row["used_count"] >= row["max_uses"]:
        return False, "Key usage limit reached"
    return True, "OK"


def has_access(telegram_id: int) -> Tuple[bool, str]:
    # Free access — no key required
    if telegram_id == ADMIN_ID:
        return True, "Admin"
    user = get_user(telegram_id)
    if user and user["status"] == "banned":
        return False, "Banned"
    return True, "Free"


def redeem_key(telegram_id: int, key: str) -> Tuple[bool, str]:
    ok, reason = is_key_valid(key)
    if not ok:
        return False, reason

    user = get_user(telegram_id)
    if not user:
        upsert_user(telegram_id)

    old = get_user(telegram_id)
    old_key = old["access_key"] if old else None

    if old_key and old_key != key:
        db_exec(
            "UPDATE access_keys SET used_count = MAX(used_count - 1, 0) WHERE key = ?",
            (old_key,),
        )

    db_exec("UPDATE users SET access_key = ? WHERE telegram_id = ?", (key, telegram_id))
    db_exec("UPDATE access_keys SET used_count = used_count + 1 WHERE key = ?", (key,))
    log_action(telegram_id, "redeem_key", f"key={key[:8]}...")
    return True, "Key redeemed"


def generate_key(created_by: int, expires_days: Optional[int] = None,
                 max_uses: int = 0, count: int = 1) -> List[str]:
    keys = []
    expires_at = None
    if expires_days:
        exp = datetime.datetime.utcnow() + datetime.timedelta(days=expires_days)
        expires_at = exp.strftime("%Y-%m-%d %H:%M:%S")

    for _ in range(count):
        k = f"MLBB-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}"
        try:
            db_exec(
                "INSERT INTO access_keys (key, created_at, expires_at, max_uses, used_count, status, created_by) "
                "VALUES (?, ?, ?, ?, 0, 'active', ?)",
                (k, now_iso(), expires_at, max_uses, created_by),
            )
            keys.append(k)
        except sqlite3.IntegrityError:
            continue
    log_action(created_by, "generate_keys", f"count={len(keys)}")
    return keys


def revoke_key(key: str) -> bool:
    row = db_query_one("SELECT key FROM access_keys WHERE key = ?", (key,))
    if not row:
        return False
    db_exec("UPDATE access_keys SET status = 'revoked' WHERE key = ?", (key,))
    return True


def extend_key(key: str, days: int) -> bool:
    row = db_query_one("SELECT * FROM access_keys WHERE key = ?", (key,))
    if not row:
        return False
    now = datetime.datetime.utcnow()
    base = now
    if row["expires_at"]:
        try:
            cur = datetime.datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
            if cur > now:
                base = cur
        except Exception:
            pass
    new_exp = (base + datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    db_exec("UPDATE access_keys SET expires_at = ? WHERE key = ?", (new_exp, key))
    return True


def log_action(telegram_id: int, action: str, details: str = ""):
    try:
        db_exec(
            "INSERT INTO logs (telegram_id, action, details, created_at) VALUES (?, ?, ?, ?)",
            (telegram_id, action, details, now_iso()),
        )
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════
#  RATE LIMITING
# ═══════════════════════════════════════════════════════════════

_rate_lock = threading.Lock()
_rate_buckets: Dict[int, List[float]] = defaultdict(list)


def rate_ok(telegram_id: int) -> bool:
    if telegram_id == ADMIN_ID:
        return True
    now = time.time()
    with _rate_lock:
        bucket = _rate_buckets[telegram_id]
        bucket[:] = [t for t in bucket if now - t < 60]
        if len(bucket) >= RATE_LIMIT_PER_MIN:
            return False
        bucket.append(now)
        return True


# ═══════════════════════════════════════════════════════════════
#  ASYNC BRIDGE
# ═══════════════════════════════════════════════════════════════

_main_loop: Optional[asyncio.AbstractEventLoop] = None
_main_loop_lock = threading.Lock()


def set_main_loop(loop: asyncio.AbstractEventLoop):
    global _main_loop
    with _main_loop_lock:
        _main_loop = loop


def get_main_loop() -> Optional[asyncio.AbstractEventLoop]:
    with _main_loop_lock:
        return _main_loop


def run_telegram_async(coro, timeout: float = 30.0):
    loop = get_main_loop()
    if loop is None:
        log.error("Main asyncio loop not set; cannot run Telegram call")
        return None
    if loop.is_closed():
        log.error("Main asyncio loop is closed")
        return None
    try:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result(timeout=timeout)
    except Exception as e:
        log.debug("run_telegram_async failed: %s", e)
        return None


# ═══════════════════════════════════════════════════════════════
#  TELEGRAM UI
# ═══════════════════════════════════════════════════════════════

def main_menu_kb(telegram_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(_smallcaps_text("single check"), callback_data="single")],
        [InlineKeyboardButton(_smallcaps_text("check ban"), callback_data="checkban_info")],
        [InlineKeyboardButton(_smallcaps_text("bulk dev check"), callback_data="bulk")],
        [InlineKeyboardButton(_smallcaps_text("bulk ban check"), callback_data="bulkban_info")],
        [InlineKeyboardButton(_smallcaps_text("upload txt"), callback_data="upload")],
        [InlineKeyboardButton(_smallcaps_text("live stats"), callback_data="livestats"),
         InlineKeyboardButton(_smallcaps_text("skin statistics"), callback_data="skinstats")],
        [InlineKeyboardButton(_smallcaps_text("my results"), callback_data="myresults")],
        [InlineKeyboardButton(_smallcaps_text("my account"), callback_data="myaccount")],
    ]
    if telegram_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(_smallcaps_text("admin panel"), callback_data="admin")])
    return InlineKeyboardMarkup(rows)


def back_kb(target: str = "main") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(_smallcaps_text("back"), callback_data=target)]]
    )


def access_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(_smallcaps_text("enter access key"), callback_data="enterkey")],
        [InlineKeyboardButton(_smallcaps_text("back"), callback_data="main")],
    ])


def admin_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(_smallcaps_text("global stats"), callback_data="admin_stats"),
         InlineKeyboardButton(_smallcaps_text("users"), callback_data="admin_users")],
        [InlineKeyboardButton(_smallcaps_text("download valid dev ids"), callback_data="admin_valid_devids")],
        [InlineKeyboardButton(_smallcaps_text("generate keys"), callback_data="admin_genkeys")],
        [InlineKeyboardButton(_smallcaps_text("upload history"), callback_data="admin_uploads")],
        [InlineKeyboardButton(_smallcaps_text("logs"), callback_data="admin_logs")],
        [InlineKeyboardButton(_smallcaps_text("ban / unban"), callback_data="admin_ban")],
        [InlineKeyboardButton(_smallcaps_text("settings"), callback_data="admin_settings")],
        [InlineKeyboardButton(_smallcaps_text("back"), callback_data="main")],
    ]
    return InlineKeyboardMarkup(rows)


# ═══════════════════════════════════════════════════════════════
#  USER STATE
# ═══════════════════════════════════════════════════════════════

class UserState:
    def __init__(self):
        self.awaiting: Optional[str] = None
        self.data: Dict[str, Any] = {}
        self.pending_upload: Optional[Dict[str, Any]] = None
        self.pending_ban_upload: Optional[Dict[str, Any]] = None
        self.last_upload_lines: List[str] = []


_states: Dict[int, UserState] = {}
_state_lock = threading.Lock()


def get_state(telegram_id: int) -> UserState:
    with _state_lock:
        if telegram_id not in _states:
            _states[telegram_id] = UserState()
        return _states[telegram_id]


# ═══════════════════════════════════════════════════════════════
#  BULK DEV ENGINE
# ═══════════════════════════════════════════════════════════════

_bulk_jobs: Dict[int, Dict[str, Any]] = {}
_bulk_lock = threading.Lock()


def run_bulk_job(application: Application, telegram_id: int, chat_id: int,
                 devices: List[str], workers: int, upload_id: Optional[int]):
    t = threading.Thread(
        target=_bulk_worker,
        args=(application, telegram_id, chat_id, devices, workers, upload_id),
        daemon=True,
    )
    t.start()


def _bulk_worker(application: Application, telegram_id: int, chat_id: int,
                 devices: List[str], workers: int, upload_id: Optional[int]):
    total = len(devices)
    started = time.monotonic()

    state = {
        "total": total,
        "processed": 0,
        "valid": 0,
        "invalid": 0,
        "errors": 0,
        "sum_ms": 0.0,
        "valid_results": [],
        "invalid_results": [],
        "error_results": [],
        "started": started,
        "done": False,
        "message_id": None,
        "last_edit": 0.0,
        "last_text": "",
        "cancelled": False,
    }
    with _bulk_lock:
        _bulk_jobs[telegram_id] = state

    initial_text = _format_live(state)
    try:
        msg = run_telegram_async(
            application.bot.send_message(
                chat_id=chat_id,
                text=initial_text,
                parse_mode=ParseMode.HTML,
            ),
            timeout=20.0,
        )
        if msg is not None and hasattr(msg, "message_id"):
            state["message_id"] = msg.message_id
            state["last_edit"] = time.monotonic()
            state["last_text"] = initial_text
    except Exception as e:
        log.error("Failed to send initial live message: %s", e)

    counter_lock = threading.Lock()

    def update_live(force: bool = False):
        if state.get("cancelled"):
            return
        now = time.monotonic()
        if not force and (now - state["last_edit"]) < PROGRESS_UPDATE_INTERVAL:
            return

        new_text = _format_live(state)
        if new_text == state["last_text"]:
            return

        state["last_edit"] = now
        state["last_text"] = new_text

        if state.get("message_id") is None:
            return

        try:
            run_telegram_async(
                application.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=state["message_id"],
                    text=new_text,
                    parse_mode=ParseMode.HTML,
                ),
                timeout=15.0,
            )
        except Exception as e:
            err = str(e).lower()
            if "not modified" in err or "too many requests" in err or "retry after" in err:
                pass
            else:
                log.debug("edit_message_text failed: %s", e)

    def process_one(device_id: str):
        if state.get("cancelled"):
            return
        try:
            r = validate_dev_id(device_id)
        except Exception as e:
            log.exception("validate_dev_id crashed for %s", device_id)
            with counter_lock:
                state["processed"] += 1
                state["errors"] += 1
                state["error_results"].append((device_id, "UNKNOWN", str(e), 0.0))
            try:
                append_device_log(telegram_id, device_id, "ERROR")
            except Exception:
                pass
            update_live()
            return

        with counter_lock:
            state["processed"] += 1
            state["sum_ms"] += r.timings.get("total", 0)
            if r.valid:
                state["valid"] += 1
                state["valid_results"].append((device_id, r.info, r.timings.get("total", 0)))
                try:
                    append_device_log(telegram_id, device_id, "VALID")
                except Exception:
                    pass
            elif r.invalid:
                state["invalid"] += 1
                state["invalid_results"].append((device_id, r.timings.get("total", 0)))
                try:
                    append_device_log(telegram_id, device_id, "INVALID")
                except Exception:
                    pass
            else:
                state["errors"] += 1
                state["error_results"].append(
                    (device_id, r.error_type or "UNKNOWN", r.error or "", r.timings.get("total", 0))
                )
                try:
                    append_device_log(telegram_id, device_id, "ERROR")
                except Exception:
                    pass
        update_live()

    update_live(force=True)

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(process_one, d) for d in devices]
            for _ in as_completed(futures):
                pass
    except Exception as e:
        log.exception("Bulk worker error: %s", e)

    state["done"] = True
    update_live(force=True)

    elapsed = time.monotonic() - started
    avg_ms = state["sum_ms"] / state["processed"] if state["processed"] else 0

    try:
        with _db_lock:
            conn = db_connect()
            try:
                for device_id, info, ms in state["valid_results"]:
                    conn.execute(
                        "INSERT INTO checks (telegram_id, device_id, status, nickname, level, rank, skins, heroes, response_ms, checked_at) "
                        "VALUES (?, ?, 'VALID', ?, ?, ?, ?, ?, ?, ?)",
                        (telegram_id, device_id, info.get("nickname"), info.get("level"),
                         info.get("rank"), info.get("skins"), info.get("heroes"), ms, now_iso()),
                    )
                for device_id, ms in state["invalid_results"]:
                    conn.execute(
                        "INSERT INTO checks (telegram_id, device_id, status, response_ms, checked_at) "
                        "VALUES (?, ?, 'INVALID', ?, ?)",
                        (telegram_id, device_id, ms, now_iso()),
                    )
                for device_id, etype, err, ms in state["error_results"]:
                    conn.execute(
                        "INSERT INTO checks (telegram_id, device_id, status, response_ms, checked_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (telegram_id, device_id, etype, ms, now_iso()),
                    )

                conn.execute(
                    "UPDATE users SET total_checks = total_checks + ?, "
                    "successful_checks = successful_checks + ?, "
                    "failed_checks = failed_checks + ?, "
                    "total_processed = total_processed + ? "
                    "WHERE telegram_id = ?",
                    (total, state["valid"], state["invalid"] + state["errors"], total, telegram_id),
                )

                if upload_id:
                    conn.execute(
                        "UPDATE uploads SET processed = ?, valid = ?, invalid = ?, errors = ? WHERE id = ?",
                        (total, state["valid"], state["invalid"], state["errors"], upload_id),
                    )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        log.exception("Failed to persist bulk results")

    zip_path = _generate_result_zip(telegram_id, state, elapsed, avg_ms)
    if upload_id and zip_path:
        db_exec("UPDATE uploads SET result_file = ? WHERE id = ?", (os.path.basename(zip_path), upload_id))

    speed = state["processed"] / elapsed if elapsed > 0 else 0
    summary_lines = [
        "<b>ᴄʜᴇᴄᴋ ᴄᴏᴍᴘʟᴇᴛᴇ</b>",
        "",
        f"ᴛᴏᴛᴀʟ: {total}",
        f"ᴠᴀʟɪᴅ: {state['valid']}",
        f"ɪɴᴠᴀʟɪᴅ: {state['invalid']}",
        f"ᴇʀʀᴏʀꜱ: {state['errors']}",
        f"ᴀᴠɢ ꜱᴘᴇᴇᴅ: {speed:.2f}/ꜱᴇᴄ",
        f"ᴀᴠɢ ʀᴇꜱᴘᴏɴꜱᴇ: {avg_ms:.0f} ᴍꜱ",
        f"ᴅᴜʀᴀᴛɪᴏɴ: {_fmt_duration(elapsed)}",
    ]
    try:
        run_telegram_async(
            application.bot.send_message(
                chat_id=chat_id,
                text=sc("\n".join(summary_lines)),
                parse_mode=ParseMode.HTML,
            ),
            timeout=20.0,
        )
    except Exception:
        pass

    if zip_path and os.path.exists(zip_path):
        try:
            with open(zip_path, "rb") as f:
                file_data = f.read()
            filename = os.path.basename(zip_path)

            async def _send_doc():
                return await application.bot.send_document(
                    chat_id=chat_id,
                    document=io.BytesIO(file_data),
                    filename=filename,
                )

            run_telegram_async(_send_doc(), timeout=60.0)
        except Exception as e:
            log.error("Failed to send zip: %s", e)

    try:
        os.remove(zip_path)
    except Exception:
        pass

    log_action(telegram_id, "bulk_complete",
               f"total={total} valid={state['valid']} invalid={state['invalid']} errors={state['errors']}")


def _format_live(state: Dict[str, Any]) -> str:
    total = state["total"]
    processed = state["processed"]
    elapsed = max(time.monotonic() - state["started"], 0.001)
    speed = processed / elapsed
    avg_ms = state["sum_ms"] / processed if processed else 0
    progress = (processed / total * 100) if total else 0
    remaining = (total - processed) / speed if speed > 0 else 0

    return sc(
        "<b>ʟɪᴠᴇ ᴄʜᴇᴄᴋɪɴɢ</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"<b>ᴛᴏᴛᴀʟ:</b> {total:,}\n"
        f"<b>ᴠᴀʟɪᴅ:</b> {state['valid']:,}\n"
        f"<b>ɪɴᴠᴀʟɪᴅ:</b> {state['invalid']:,}\n"
        f"<b>ᴇʀʀᴏʀꜱ:</b> {state['errors']:,}\n\n"
        f"<b>ꜱᴘᴇᴇᴅ:</b> {speed:.1f}/ꜱᴇᴄ\n"
        f"<b>ᴀᴠɢ:</b> {avg_ms:.0f} ᴍꜱ\n"
        f"<b>ᴘʀᴏɢʀᴇꜱꜱ:</b> {progress:.1f}%\n"
        f"<b>ʀᴇᴍᴀɪɴɪɴɢ:</b> {_fmt_duration(remaining)}\n"
        "━━━━━━━━━━━━━━━━"
    )


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _generate_result_zip(telegram_id: int, state: Dict[str, Any],
                         elapsed: float, avg_ms: float) -> Optional[str]:
    try:
        os.makedirs(RESULTS_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_path = os.path.join(RESULTS_DIR, f"result_{telegram_id}_{ts}.zip")
        inner_dir = "results"

        valid_txt = io.StringIO()
        full_txt = io.StringIO()
        invalid_txt = io.StringIO()
        errors_txt = io.StringIO()

        for device_id, info, ms in state["valid_results"]:
            block = (
                f"DEVICE_ID: {device_id}\n"
                f"Account ID: {info.get('account_id')}\n"
                f"Zone ID: {info.get('zone_id')}\n"
                f"Role ID: {info.get('role_id')}\n"
                f"Nickname: {info.get('nickname')}\n"
                f"Level: {info.get('level')}\n"
                f"Rank: {info.get('rank')}\n"
                f"Rank Points: {info.get('rank_points')}\n"
                f"Created: {info.get('created')}\n"
                f"Last Login: {info.get('last_login')}\n"
                f"Heroes: {info.get('heroes')}\n"
                f"Skins: {info.get('skins')}\n"
                f"Collector: {info.get('collector')}\n"
                f"Server: {info.get('server')}\n"
                f"Win Rate: {info.get('win_rate')}\n"
                f"Matches: {info.get('matches')}\n"
                f"Response: {ms:.0f} ms\n"
                + "-" * 40 + "\n"
            )
            valid_txt.write(block)
            full_txt.write("[VALID]\n" + block)

        for device_id, ms in state["invalid_results"]:
            line = f"{device_id} | INVALID | {ms:.0f} ms\n"
            invalid_txt.write(line)
            full_txt.write("[INVALID] " + line)

        for device_id, etype, err, ms in state["error_results"]:
            line = f"{device_id} | {etype} | {err} | {ms:.0f} ms\n"
            errors_txt.write(line)
            full_txt.write("[ERROR] " + line)

        speed = state["processed"] / elapsed if elapsed > 0 else 0
        summary = (
            "SUMMARY\n"
            "=======\n"
            f"Total: {state['total']}\n"
            f"Valid: {state['valid']}\n"
            f"Invalid: {state['invalid']}\n"
            f"Errors: {state['errors']}\n"
            f"Average Speed: {speed:.2f}/sec\n"
            f"Average Response: {avg_ms:.0f} ms\n"
            f"Duration: {_fmt_duration(elapsed)}\n"
        )

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{inner_dir}/valid.txt", valid_txt.getvalue())
            zf.writestr(f"{inner_dir}/invalid.txt", invalid_txt.getvalue())
            zf.writestr(f"{inner_dir}/errors.txt", errors_txt.getvalue())
            zf.writestr(f"{inner_dir}/full_results.txt", full_txt.getvalue())
            zf.writestr(f"{inner_dir}/summary.txt", summary)

        return zip_path
    except Exception:
        log.exception("Failed to build result zip")
        return None


# ═══════════════════════════════════════════════════════════════
#  BULK BAN CHECK ENGINE
# ═══════════════════════════════════════════════════════════════

_bulkban_jobs: Dict[int, Dict[str, Any]] = {}
_bulkban_lock = threading.Lock()


def run_bulk_ban_job(application: Application, telegram_id: int, chat_id: int,
                     devices: List[str], filename: str,
                     original_total: int, duplicates_removed: int):
    t = threading.Thread(
        target=_bulk_ban_worker,
        args=(application, telegram_id, chat_id, devices, filename,
              original_total, duplicates_removed),
        daemon=True,
    )
    t.start()


def _bulk_ban_worker(application: Application, telegram_id: int, chat_id: int,
                     devices: List[str], filename: str,
                     original_total: int, duplicates_removed: int):
    total = len(devices)
    started = time.monotonic()

    job_id = None
    try:
        with _db_lock:
            conn = db_connect()
            try:
                cur = conn.execute(
                    "INSERT INTO bulk_ban_jobs (telegram_id, filename, started_at, total, status) "
                    "VALUES (?, ?, ?, ?, 'running')",
                    (telegram_id, filename, now_iso(), total),
                )
                job_id = cur.lastrowid
                conn.commit()
            finally:
                conn.close()
    except Exception:
        log.exception("Failed to insert bulk_ban_jobs row")

    state: Dict[str, Any] = {
        "total": total,
        "processed": 0,
        "pending": total,
        "not_banned": 0,
        "banned": 0,
        "unknown": 0,
        "errors": 0,
        "saved_to_db": 0,
        "started": started,
        "done": False,
        "cancelled": False,
        "message_id": None,
        "chat_id": chat_id,
        "last_edit": 0.0,
        "last_text": "",
        "current": "",
        "filename": filename,
        "original_total": original_total,
        "duplicates_removed": duplicates_removed,
        "workers": min(BULK_BAN_WORKERS, MAX_WORKERS),
        "completion_times": deque(maxlen=200),
        "results": {
            "not_banned": [],
            "banned": [],
            "unknown": [],
        },
        "job_id": job_id,
        "db_lock": threading.Lock(),
        "save_lock": threading.Lock(),
    }

    with _bulkban_lock:
        _bulkban_jobs[telegram_id] = state

    counter_lock = threading.Lock()

    initial_text = _format_bulk_ban_live(state)
    cancel_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_smallcaps_text("cancel"), callback_data="bulkban_cancel")]
    ])
    try:
        msg = run_telegram_async(
            application.bot.send_message(
                chat_id=chat_id,
                text=initial_text,
                parse_mode=ParseMode.HTML,
                reply_markup=cancel_kb,
            ),
            timeout=20.0,
        )
        if msg is not None and hasattr(msg, "message_id"):
            state["message_id"] = msg.message_id
            state["last_edit"] = time.monotonic()
            state["last_text"] = initial_text
    except Exception as e:
        log.error("Failed to send initial bulk-ban message: %s", e)

    def update_live(force: bool = False):
        if state.get("cancelled") and not force:
            return
        now = time.monotonic()
        if not force and (now - state["last_edit"]) < BULK_BAN_PROGRESS_INTERVAL:
            return
        new_text = _format_bulk_ban_live(state)
        if new_text == state["last_text"]:
            return
        state["last_edit"] = now
        state["last_text"] = new_text
        if state.get("message_id") is None:
            return
        try:
            run_telegram_async(
                application.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=state["message_id"],
                    text=new_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=cancel_kb,
                ),
                timeout=15.0,
            )
        except Exception as e:
            err = str(e).lower()
            if "not modified" in err or "too many requests" in err or "retry after" in err:
                pass
            else:
                log.debug("bulk-ban edit_message_text failed: %s", e)

    def save_not_banned(device_id: str, res: BanCheckResult):
        try:
            ensure_notban_entry(device_id)
        except Exception:
            log.exception("ensure_notban_entry failed for %s", device_id)
        ok = save_not_banned_device(
            device_id=device_id,
            account_id=res.account_id,
            zone_id=res.zone_id,
            created=res.created,
            country=res.country,
            checked_by=telegram_id,
        )
        if ok:
            with state["db_lock"]:
                state["saved_to_db"] += 1

    def process_one(device_id: str):
        if state.get("cancelled"):
            return
        try:
            res = check_device_ban(device_id)
        except Exception as e:
            log.exception("check_device_ban crashed for %s", device_id)
            with counter_lock:
                state["processed"] += 1
                state["errors"] += 1
                state["unknown"] += 1
                state["pending"] = max(0, state["total"] - state["processed"])
                state["completion_times"].append(time.monotonic())
                state["current"] = device_id
                state["results"]["unknown"].append((device_id, f"worker exception: {e}"))
            update_live()
            return

        with counter_lock:
            state["processed"] += 1
            state["pending"] = max(0, state["total"] - state["processed"])
            state["completion_times"].append(time.monotonic())
            state["current"] = device_id

            if res.status == "NOT BANNED":
                state["not_banned"] += 1
                state["results"]["not_banned"].append((device_id, res))
            elif res.status == "BANNED":
                state["banned"] += 1
                state["results"]["banned"].append((device_id, res))
            else:
                state["unknown"] += 1
                state["results"]["unknown"].append(
                    (device_id, res.error or "UNKNOWN")
                )

        if res.status == "NOT BANNED":
            try:
                save_not_banned(device_id, res)
            except Exception:
                log.exception("save_not_banned failed for %s", device_id)

        try:
            append_device_log(telegram_id, device_id, res.status.replace(" ", "_"))
        except Exception:
            pass

        update_live()

    update_live(force=True)

    workers = state["workers"]
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(process_one, d): d for d in devices}
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception:
                    log.exception("bulk-ban future raised")
                if state.get("cancelled"):
                    for f in futures:
                        if not f.done():
                            f.cancel()
                    break
    except Exception as e:
        log.exception("Bulk ban worker error: %s", e)

    state["done"] = True
    state["finished_at"] = time.monotonic()
    update_live(force=True)

    elapsed = time.monotonic() - started
    avg_speed = state["processed"] / elapsed if elapsed > 0 else 0

    summary_text = _format_bulk_ban_summary(state, elapsed, avg_speed)
    try:
        run_telegram_async(
            application.bot.edit_message_text(
                chat_id=chat_id,
                message_id=state["message_id"],
                text=summary_text,
                parse_mode=ParseMode.HTML,
                reply_markup=None,
            ),
            timeout=20.0,
        )
    except Exception as e:
        log.debug("Final edit failed, sending new message: %s", e)
        try:
            run_telegram_async(
                application.bot.send_message(
                    chat_id=chat_id,
                    text=summary_text,
                    parse_mode=ParseMode.HTML,
                ),
                timeout=20.0,
            )
        except Exception:
            pass

    zip_path = _generate_bulk_ban_zip(telegram_id, state, elapsed, avg_speed)
    if zip_path and os.path.exists(zip_path):
        try:
            with open(zip_path, "rb") as f:
                file_data = f.read()
            filename_out = os.path.basename(zip_path)

            async def _send_doc():
                return await application.bot.send_document(
                    chat_id=chat_id,
                    document=io.BytesIO(file_data),
                    filename=filename_out,
                )

            run_telegram_async(_send_doc(), timeout=60.0)
        except Exception as e:
            log.error("Failed to send bulk-ban zip: %s", e)

    try:
        with _db_lock:
            conn = db_connect()
            try:
                conn.execute(
                    "UPDATE bulk_ban_jobs SET finished_at=?, not_banned=?, banned=?, "
                    "unknown=?, errors=?, saved_to_db=?, status=?, result_zip=? WHERE id=?",
                    (now_iso(), state["not_banned"], state["banned"],
                     state["unknown"], state["errors"], state["saved_to_db"],
                     "cancelled" if state.get("cancelled") else "completed",
                     os.path.basename(zip_path) if zip_path else None,
                     job_id),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        log.exception("Failed to persist bulk_ban_jobs row")

    try:
        if zip_path:
            os.remove(zip_path)
    except Exception:
        pass

    log_action(
        telegram_id, "bulk_ban_complete",
        f"total={total} not_banned={state['not_banned']} "
        f"banned={state['banned']} unknown={state['unknown']} "
        f"errors={state['errors']} cancelled={state.get('cancelled')}"
    )


def _bulk_ban_smoothed_speed(state: Dict[str, Any]) -> Optional[float]:
    times = list(state["completion_times"])
    if len(times) < 2:
        return None
    now = time.monotonic()
    window_start = now - BULK_BAN_SPEED_WINDOW
    recent = [t for t in times if t >= window_start]
    if len(recent) < 2:
        elapsed = now - state["started"]
        if elapsed <= 0:
            return None
        return state["processed"] / elapsed
    span = recent[-1] - recent[0]
    if span <= 0:
        return None
    return (len(recent) - 1) / span


def _progress_bar(progress_pct: float, width: int = 20) -> str:
    progress_pct = max(0.0, min(100.0, progress_pct))
    filled = int(round(progress_pct / 100.0 * width))
    filled = max(0, min(width, filled))
    return "#" * filled + "-" * (width - filled)


def _format_bulk_ban_live(state: Dict[str, Any]) -> str:
    total = state["total"]
    processed = state["processed"]
    pending = state["pending"]
    elapsed = max(time.monotonic() - state["started"], 0.001)

    speed = _bulk_ban_smoothed_speed(state)
    if speed is None:
        speed = processed / elapsed if elapsed > 0 else 0.0

    progress_pct = (processed / total * 100.0) if total else 0.0

    if speed > 0:
        eta_seconds = pending / speed
        eta_str = _fmt_duration(eta_seconds)
    else:
        eta_str = "ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ..."

    bar = _progress_bar(progress_pct)
    current = state.get("current") or "—"

    lines = [
        "<b>ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"ꜰɪʟᴇ: <code>{_esc(state['filename'])}</code>",
        "",
        "<b>ʟɪᴠᴇ ᴘʀᴏɢʀᴇꜱꜱ</b>",
        "",
        f"ᴄʜᴇᴄᴋɪɴɢ: {processed:,} / {total:,}",
        "━━━━━━━━━━━━━━━━━━━━",
        f"ɴᴏᴛ ʙᴀɴɴᴇᴅ : {state['not_banned']:,}",
        f"ʙᴀɴɴᴇᴅ     : {state['banned']:,}",
        f"ᴜɴᴋɴᴏᴡɴ    : {state['unknown']:,}",
        f"ᴘᴇɴᴅɪɴɢ    : {pending:,}",
        "",
        f"ꜱᴘᴇᴇᴅ      : {speed:.1f}/ꜱ",
        f"ᴇʟᴀᴘꜱᴇᴅ    : {_fmt_duration(elapsed)}",
        f"ᴇᴛᴀ        : {eta_str}",
        "",
        f"ꜱᴀᴠᴇᴅ ᴛᴏ ᴅʙ: {state['saved_to_db']:,}",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"ᴡᴏʀᴋᴇʀꜱ: {state['workers']}",
        f"ᴘʀᴏɢʀᴇꜱꜱ: {progress_pct:.2f}%",
        "",
        f"<code>{bar}</code> {progress_pct:.0f}%",
        "",
        "ᴄᴜʀʀᴇɴᴛ:",
        f"<code>{_esc(current)}</code>",
    ]
    return sc("\n".join(lines))


def _format_bulk_ban_summary(state: Dict[str, Any], elapsed: float, avg_speed: float) -> str:
    cancelled = state.get("cancelled", False)
    header = "<b>ʙᴜʟᴋ ᴄʜᴇᴄᴋ ᴄᴀɴᴄᴇʟʟᴇᴅ</b>" if cancelled else "<b>ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ ᴄᴏᴍᴘʟᴇᴛᴇ</b>"

    lines = [
        header,
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "ꜰɪʟᴇ:",
        f"<code>{_esc(state['filename'])}</code>",
        "",
        "<b>ʀᴇꜱᴜʟᴛꜱ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"ᴛᴏᴛᴀʟ       : {state['total']:,}",
        f"ɴᴏᴛ ʙᴀɴɴᴇᴅ  : {state['not_banned']:,}",
        f"ʙᴀɴɴᴇᴅ      : {state['banned']:,}",
        f"ᴜɴᴋɴᴏᴡɴ     : {state['unknown']:,}",
        f"ᴇʀʀᴏʀꜱ      : {state['errors']:,}",
        "",
        f"ꜱᴀᴠᴇᴅ ᴛᴏ ᴅʙ : {state['saved_to_db']:,}",
        "ɴᴏᴛʙᴀɴ.ᴛxᴛ  : ᴜᴘᴅᴀᴛᴇᴅ",
        "",
        f"ᴀᴠɢ ꜱᴘᴇᴇᴅ   : {avg_speed:.1f}/ꜱ",
        f"ᴛᴏᴛᴀʟ ᴛɪᴍᴇ  : {_fmt_duration(elapsed)}",
        "",
        f"ᴡᴏʀᴋᴇʀꜱ     : {state['workers']}",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if state.get("original_total") and state.get("duplicates_removed"):
        lines.append(
            f"ᴅᴜᴘʟɪᴄᴀᴛᴇꜱ ʀᴇᴍᴏᴠᴇᴅ: {state['duplicates_removed']:,} "
            f"(ꜰʀᴏᴍ {state['original_total']:,})"
        )
    return sc("\n".join(lines))


def _generate_bulk_ban_zip(telegram_id: int, state: Dict[str, Any],
                           elapsed: float, avg_speed: float) -> Optional[str]:
    try:
        os.makedirs(RESULTS_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_path = os.path.join(RESULTS_DIR, f"bulk_ban_{telegram_id}_{ts}.zip")
        inner_dir = "bulk_results"

        notbanned_txt = io.StringIO()
        banned_txt = io.StringIO()
        unknown_txt = io.StringIO()

        for device_id, res in state["results"]["not_banned"]:
            notbanned_txt.write(f"{device_id}\n")

        for device_id, res in state["results"]["banned"]:
            ev = res.evidence
            reason = ""
            if ev:
                reason = ev.reason or "UNKNOWN_BAN_REASON"
                if ev.ban_code:
                    reason += f" (code {ev.ban_code})"
            banned_txt.write(f"{device_id} | {reason}\n")

        for device_id, err in state["results"]["unknown"]:
            unknown_txt.write(f"{device_id} | {err}\n")

        summary = (
            "BULK BAN CHECK SUMMARY\n"
            "=======================\n"
            f"File: {state['filename']}\n"
            f"Total: {state['total']}\n"
            f"Not Banned: {state['not_banned']}\n"
            f"Banned: {state['banned']}\n"
            f"Unknown: {state['unknown']}\n"
            f"Errors: {state['errors']}\n"
            f"Saved to DB: {state['saved_to_db']}\n"
            f"Avg Speed: {avg_speed:.2f}/s\n"
            f"Duration: {_fmt_duration(elapsed)}\n"
            f"Workers: {state['workers']}\n"
            f"Status: {'CANCELLED' if state.get('cancelled') else 'COMPLETED'}\n"
        )

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{inner_dir}/not_banned.txt", notbanned_txt.getvalue())
            zf.writestr(f"{inner_dir}/banned.txt", banned_txt.getvalue())
            zf.writestr(f"{inner_dir}/unknown.txt", unknown_txt.getvalue())
            zf.writestr(f"{inner_dir}/summary.txt", summary)

        return zip_path
    except Exception:
        log.exception("Failed to build bulk-ban zip")
        return None


# ═══════════════════════════════════════════════════════════════
#  LIVE STATS
# ═══════════════════════════════════════════════════════════════

def compute_live_stats(telegram_id: Optional[int] = None) -> Dict[str, Any]:
    if telegram_id:
        where = "WHERE status = 'VALID' AND telegram_id = ?"
        params = (telegram_id,)
    else:
        where = "WHERE status = 'VALID'"
        params = ()

    rows = db_query(f"SELECT level, skins FROM checks {where}", params)

    level_buckets = {"Lv 1-30": 0, "Lv 31-50": 0, "Lv 51-99": 0, "Lv 100+": 0}
    skin_buckets = {
        "1-50": 0, "51-99": 0, "100-250": 0,
        "251-300": 0, "301-400": 0, "400+": 0,
    }
    total_hits = 0
    total_skins = 0
    highest_skins = 0

    for r in rows:
        lvl = int(r["level"] or 0)
        sk = int(r["skins"] or 0)
        total_hits += 1
        total_skins += sk
        if sk > highest_skins:
            highest_skins = sk

        if lvl <= 30:
            level_buckets["Lv 1-30"] += 1
        elif lvl <= 50:
            level_buckets["Lv 31-50"] += 1
        elif lvl <= 99:
            level_buckets["Lv 51-99"] += 1
        else:
            level_buckets["Lv 100+"] += 1

        if sk <= 50:
            skin_buckets["1-50"] += 1
        elif sk <= 99:
            skin_buckets["51-99"] += 1
        elif sk <= 250:
            skin_buckets["100-250"] += 1
        elif sk <= 300:
            skin_buckets["251-300"] += 1
        elif sk <= 400:
            skin_buckets["301-400"] += 1
        else:
            skin_buckets["400+"] += 1

    if telegram_id:
        unreg_row = db_query_one(
            "SELECT COUNT(*) AS c FROM checks WHERE telegram_id = ? AND status = 'INVALID'",
            (telegram_id,),
        )
    else:
        unreg_row = db_query_one(
            "SELECT COUNT(*) AS c FROM checks WHERE status = 'INVALID'"
        )
    unreg = unreg_row["c"] if unreg_row else 0

    avg_skins = (total_skins / total_hits) if total_hits else 0

    return {
        "level_buckets": level_buckets,
        "skin_buckets": skin_buckets,
        "total_hits": total_hits,
        "unreg": unreg,
        "total_skins": total_skins,
        "avg_skins": avg_skins,
        "highest_skins": highest_skins,
    }


def format_live_stats(telegram_id: Optional[int] = None) -> str:
    stats = compute_live_stats(telegram_id)
    lb = stats["level_buckets"]
    sb = stats["skin_buckets"]

    lines = [
        "<b>ʟɪᴠᴇ ꜱᴛᴀᴛꜱ</b>",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "",
        "<b>ʟᴇᴠᴇʟ ᴅɪꜱᴛʀɪʙᴜᴛɪᴏɴ</b>",
        f"  ʟᴠ 1-30   : {lb['Lv 1-30']:,}",
        f"  ʟᴠ 31-50  : {lb['Lv 31-50']:,}",
        f"  ʟᴠ 51-99  : {lb['Lv 51-99']:,}",
        f"  ʟᴠ 100+   : {lb['Lv 100+']:,}",
        "",
        "<b>ꜱᴋɪɴ ᴅɪꜱᴛʀɪʙᴜᴛɪᴏɴ</b>",
        f"  1-50      : {sb['1-50']:,}",
        f"  51-99     : {sb['51-99']:,}",
        f"  100-250   : {sb['100-250']:,}",
        f"  251-300   : {sb['251-300']:,}",
        f"  301-400   : {sb['301-400']:,}",
        f"  400+      : {sb['400+']:,}",
        "",
        f"<b>ᴛᴏᴛᴀʟ ʜɪᴛꜱ</b>  : {stats['total_hits']:,}",
        f"<b>ᴜɴʀᴇɢ/ɴᴏᴀᴄᴄ</b> : {stats['unreg']:,}",
        "",
        "<b>ꜰʀᴇᴇ — ɴᴏ ᴄᴏᴏʟᴅᴏᴡɴ</b>",
    ]
    return sc("\n".join(lines))


# ═══════════════════════════════════════════════════════════════
#  TELEGRAM HANDLERS
# ═══════════════════════════════════════════════════════════════

def _esc(s: Any) -> str:
    if s is None:
        return "N/A"
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    upsert_user(user.id, user.username or "", user.first_name or "")
    log_action(user.id, "start")

    text = sc(
        f"ᴡᴇʟᴄᴏᴍᴇ, <b>{_esc(user.first_name)}</b>\n\n"
        "<b>ᴍʟʙʙ ᴅᴇᴠ ɪᴅ ᴄʜᴇᴄᴋᴇʀ ʙᴏᴛ</b>\n"
        "ᴜꜱᴇ ᴛʜᴇ ᴍᴇɴᴜ ʙᴇʟᴏᴡ ᴛᴏ ʙᴇɢɪɴ.\n\n"
        "ᴀᴄᴄᴇꜱꜱ: <b>ꜰʀᴇᴇ — ɴᴏ ᴋᴇʏ ʀᴇǫᴜɪʀᴇᴅ</b>"
    )
    await update.message.reply_text(
        text, parse_mode=ParseMode.HTML, reply_markup=main_menu_kb(user.id)
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    text = sc(
        "<b>ᴍʟʙʙ ᴅᴇᴠ ɪᴅ ᴄʜᴇᴄᴋᴇʀ ʙᴏᴛ</b>\n\n"
        "<b>ᴄᴏᴍᴍᴀɴᴅꜱ</b>\n"
        "/start — ᴍᴀɪɴ ᴍᴇɴᴜ\n"
        "/help — ᴛʜɪꜱ ᴍᴇꜱꜱᴀɢᴇ\n"
        "/cancel — ᴄᴀɴᴄᴇʟ ᴏᴘᴇʀᴀᴛɪᴏɴ\n"
        "/checkban &lt;device_id&gt; — ᴄʜᴇᴄᴋ ʙᴀɴ ꜱᴛᴀᴛᴜꜱ\n"
        "/user &lt;id&gt; — (ᴀᴅᴍɪɴ) ᴜꜱᴇʀ ɪɴꜰᴏ\n"
        "/key — (ᴀᴅᴍɪɴ) ᴍᴀɴᴀɢᴇ ᴋᴇʏꜱ\n"
        "/stats — (ᴀᴅᴍɪɴ) ɢʟᴏʙᴀʟ ꜱᴛᴀᴛꜱ\n\n"
        "<b>ꜰᴇᴀᴛᴜʀᴇꜱ</b>\n"
        "ꜱɪɴɢʟᴇ ᴄʜᴇᴄᴋ — ᴠᴀʟɪᴅᴀᴛᴇ ᴀ ᴅᴇᴠ ɪᴅ\n"
        "ᴄʜᴇᴄᴋ ʙᴀɴ — ᴄʜᴇᴄᴋ ᴅᴇᴠɪᴄᴇ ʙᴀɴ ꜱᴛᴀᴛᴜꜱ\n"
        "ʙᴜʟᴋ ᴅᴇᴠ ᴄʜᴇᴄᴋ — ᴄʜᴇᴄᴋ ᴍᴀɴʏ ᴅᴇᴠ ɪᴅꜱ\n"
        "ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ — ʙᴀɴ-ᴄʜᴇᴄᴋ ᴍᴀɴʏ ᴅᴇᴠ ɪᴅꜱ\n\n"
        "ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ: 10/ᴅᴀʏ ᴘᴇʀ ᴜꜱᴇʀ"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML,
                                    reply_markup=main_menu_kb(user.id))


async def cmd_checkban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg = update.message
    if not user or not msg:
        return

    upsert_user(user.id, user.username or "", user.first_name or "")

    ok, reason = has_access(user.id)
    if not ok:
        await msg.reply_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"))
        return

    args = context.args or []
    if not args:
        await msg.reply_text(
            sc(
                "ᴜꜱᴀɢᴇ: <code>/checkban &lt;device_id&gt;</code>\n\n"
                "ᴇxᴀᴍᴘʟᴇ:\n"
                "<code>/checkban and_233fcb31a349a031ea784937a4ffa5c9oye40wn3l1egx7g5638526e3</code>\n\n"
                "ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ: 10/ᴅᴀʏ"
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    device_id = args[0].strip()
    if not device_id or len(device_id) < 10:
        await msg.reply_text(sc("ɪɴᴠᴀʟɪᴅ ᴅᴇᴠɪᴄᴇ ɪᴅ ꜰᴏʀᴍᴀᴛ."))
        return

    reserved_ok, used_after, quota_reason = reserve_free_ban_check(user.id)
    if not reserved_ok:
        if quota_reason == "LIMIT_REACHED":
            await msg.reply_text(
                sc(
                    "<b>ᴅᴀɪʟʏ ꜰʀᴇᴇ ʙᴀɴ-ᴄʜᴇᴄᴋ ʟɪᴍɪᴛ ʀᴇᴀᴄʜᴇᴅ.</b>\n\n"
                    f"ʏᴏᴜ ʜᴀᴠᴇ ᴜꜱᴇᴅ {FREE_BAN_LIMIT}/{FREE_BAN_LIMIT} ꜰʀᴇᴇ ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ.\n"
                    "ᴄᴏᴍᴇ ʙᴀᴄᴋ ᴛᴏᴍᴏʀʀᴏᴡ ꜰᴏʀ ᴀ ꜰʀᴇꜱʜ 10 ꜰʀᴇᴇ ᴄʜᴇᴄᴋꜱ."
                ),
                parse_mode=ParseMode.HTML,
            )
        else:
            await msg.reply_text(sc("ᴄᴏᴜʟᴅ ɴᴏᴛ ᴘʀᴏᴄᴇꜱꜱ ǫᴜᴏᴛᴀ ʀɪɢʜᴛ ɴᴏᴡ. ᴛʀʏ ᴀɢᴀɪɴ ʟᴀᴛᴇʀ."))
        return

    status_msg = await msg.reply_text(
        sc(f"ᴄʜᴇᴄᴋɪɴɢ ʙᴀɴ ꜱᴛᴀᴛᴜꜱ ꜰᴏʀ:\n<code>{_esc(device_id)}</code>\n\nᴘʟᴇᴀꜱᴇ ᴡᴀɪᴛ..."),
        parse_mode=ParseMode.HTML,
    )

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, check_device_ban, device_id)
    except Exception as e:
        log.exception("checkban executor failed")
        refund_free_ban_check(user.id)
        try:
            await status_msg.edit_text(
                sc(f"ᴄʜᴇᴄᴋ ᴇʀʀᴏʀ\n\nᴜɴᴇxᴘᴇᴄᴛᴇᴅ ᴇʀʀᴏʀ: {_esc(str(e))}\nʏᴏᴜʀ ꜰʀᴇᴇ ᴄʜᴇᴄᴋ ʜᴀꜱ ʙᴇᴇɴ ʀᴇꜰᴜɴᴅᴇᴅ."),
                parse_mode=ParseMode.HTML,
            )
        except TelegramError:
            pass
        return

    ban_status = result.status

    if ban_status == "NOT BANNED":
        try:
            ensure_notban_entry(device_id)
        except Exception:
            log.exception("ensure_notban_entry failed")

        save_not_banned_device(
            device_id=device_id,
            account_id=result.account_id,
            zone_id=result.zone_id,
            created=result.created,
            country=result.country,
            checked_by=user.id,
        )

        try:
            append_device_log(user.id, device_id, "NOT_BANNED")
        except Exception:
            pass

    if ban_status == "UNKNOWN":
        refund_free_ban_check(user.id)

    used = get_free_ban_usage(user.id)
    left = max(0, FREE_BAN_LIMIT - used)

    lines = ["<b>ᴅᴇᴠɪᴄᴇ ʙᴀɴ ᴄʜᴇᴄᴋ</b>", ""]
    lines.append(f"ᴅᴇᴠɪᴄᴇ: <code>{_esc(device_id)}</code>")

    if ban_status == "BANNED":
        if result.account_id:
            lines.append(f"ᴀᴄᴄᴏᴜɴᴛ ɪᴅ: <code>{result.account_id}</code>")
        if result.zone_id:
            lines.append(f"ᴢᴏɴᴇ ɪᴅ: <code>{result.zone_id}</code>")
        lines.append(f"ᴄʀᴇᴀᴛᴇᴅ: {_esc(result.created)}")
        lines.append(f"ᴄᴏᴜɴᴛʀʏ: {_esc(result.country)}")
        lines.append(f"ʙᴀɴ ꜱᴛᴀᴛᴜꜱ: <b>ʙᴀɴɴᴇᴅ</b>")

        ev = result.evidence
        if ev:
            raw_reason = ev.ban_code or ""
            human = ev.reason or "UNKNOWN_BAN_REASON"
            if ev.ban_code and ev.reason and ev.reason != "UNKNOWN_BAN_REASON":
                lines.append(f"ʀᴇᴀꜱᴏɴ: {_esc(human)} (ᴄᴏᴅᴇ {_esc(raw_reason)})")
            else:
                lines.append(f"ʀᴇᴀꜱᴏɴ: {_esc(human)}")

            if ev.expires_at:
                lines.append(f"ʙᴀɴ ᴇɴᴅꜱ: {_esc(ev.expires_at)}")
            elif ev.permanent:
                lines.append("ʙᴀɴ ᴇɴᴅꜱ: <b>ᴘᴇʀᴍᴀɴᴇɴᴛ</b>")

    elif ban_status == "NOT BANNED":
        if result.account_id:
            lines.append(f"ᴀᴄᴄᴏᴜɴᴛ ɪᴅ: <code>{result.account_id}</code>")
        if result.zone_id:
            lines.append(f"ᴢᴏɴᴇ ɪᴅ: <code>{result.zone_id}</code>")
        lines.append(f"ᴄʀᴇᴀᴛᴇᴅ: {_esc(result.created)}")
        lines.append(f"ᴄᴏᴜɴᴛʀʏ: {_esc(result.country)}")
        lines.append(f"ʙᴀɴ ꜱᴛᴀᴛᴜꜱ: <b>ɴᴏᴛ ʙᴀɴɴᴇᴅ</b>")

    else:
        lines.append("ʙᴀɴ ꜱᴛᴀᴛᴜꜱ: <b>ᴜɴᴋɴᴏᴡɴ</b>")
        if result.error:
            lines.append(f"ᴇʀʀᴏʀ: {_esc(result.error)}")
        else:
            lines.append("ᴜɴᴀʙʟᴇ ᴛᴏ ᴄᴏɴꜰɪʀᴍ ʙᴀɴ ꜱᴛᴀᴛᴜꜱ.")
        lines.append("(ꜰʀᴇᴇ ᴄʜᴇᴄᴋ ʀᴇꜰᴜɴᴅᴇᴅ)")

    lines.append("")
    lines.append(f"ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {used}/{FREE_BAN_LIMIT} ({left} ʟᴇꜰᴛ)")

    output = sc("\n".join(lines))

    try:
        await status_msg.edit_text(output, parse_mode=ParseMode.HTML)
    except TelegramError:
        try:
            await msg.reply_text(output, parse_mode=ParseMode.HTML)
        except TelegramError:
            pass

    log_action(user.id, "checkban", f"device={device_id[:20]}... status={ban_status}")


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    await query.answer()
    data = query.data

    state = get_state(user.id)
    state.awaiting = None

    if data == "main":
        try:
            await query.edit_message_text(
                sc("<b>ᴍᴀɪɴ ᴍᴇɴᴜ</b>\nᴄʜᴏᴏꜱᴇ ᴀɴ ᴏᴘᴛɪᴏɴ:"),
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_kb(user.id),
            )
        except TelegramError:
            pass
        return

    if data == "enterkey":
        state.awaiting = "access_key"
        try:
            await query.edit_message_text(
                sc("ꜱᴇɴᴅ ʏᴏᴜʀ ᴀᴄᴄᴇꜱꜱ ᴋᴇʏ ᴀꜱ ᴀ ᴍᴇꜱꜱᴀɢᴇ."),
                reply_markup=back_kb(),
            )
        except TelegramError:
            pass
        return

    if data == "checkban_info":
        used = get_free_ban_usage(user.id)
        left = max(0, FREE_BAN_LIMIT - used)
        text = sc(
            "<b>ᴅᴇᴠɪᴄᴇ ʙᴀɴ ᴄʜᴇᴄᴋ</b>\n\n"
            "ᴜꜱᴇ:\n"
            "<code>/checkban &lt;device_id&gt;</code>\n\n"
            "ᴇxᴀᴍᴘʟᴇ:\n"
            "<code>/checkban and_233fcb31a349a031ea784937a4ffa5c9oye40wn3l1egx7g5638526e3</code>\n\n"
            f"ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {used}/{FREE_BAN_LIMIT} ({left} ʟᴇꜰᴛ)"
        )
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML,
                                          reply_markup=back_kb())
        except TelegramError:
            pass
        return

    if data == "bulkban_info":
        ok, reason = has_access(user.id)
        if not ok:
            try:
                await query.edit_message_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"),
                                              reply_markup=access_kb())
            except TelegramError:
                pass
            return

        with _bulkban_lock:
            job = _bulkban_jobs.get(user.id)
        if job and not job.get("done"):
            try:
                await query.edit_message_text(
                    _format_bulk_ban_live(job), parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton(_smallcaps_text("cancel"), callback_data="bulkban_cancel")],
                        [InlineKeyboardButton(_smallcaps_text("back"), callback_data="main")],
                    ]),
                )
            except TelegramError:
                pass
            return

        text = sc(
            "<b>ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ</b>\n\n"
            "ᴜᴘʟᴏᴀᴅ ᴀ .ᴛxᴛ ꜰɪʟᴇ ᴡɪᴛʜ ᴏɴᴇ ᴅᴇᴠɪᴄᴇ ɪᴅ ᴘᴇʀ ʟɪɴᴇ.\n\n"
            "ʀᴜʟᴇꜱ:\n"
            "ᴏɴᴇ ᴅᴇᴠɪᴄᴇ ɪᴅ ᴘᴇʀ ʟɪɴᴇ\n"
            "ʙʟᴀɴᴋ ʟɪɴᴇꜱ ɪɢɴᴏʀᴇᴅ\n"
            "ᴅᴜᴘʟɪᴄᴀᴛᴇꜱ ʀᴇᴍᴏᴠᴇᴅ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ\n"
            f"ᴍᴀx {MAX_LINES:,} ʟɪɴᴇꜱ\n"
            f"ᴍᴀx {MAX_FILE_SIZE // 1024 // 1024} ᴍʙ\n\n"
            "ᴜꜱᴇ ᴜᴘʟᴏᴀᴅ ᴛxᴛ ᴀɴᴅ ᴄʜᴏᴏꜱᴇ ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ ᴡʜᴇɴ ʀᴇᴀᴅʏ."
        )
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML,
                                          reply_markup=back_kb())
        except TelegramError:
            pass
        return

    if data == "bulkban_cancel":
        with _bulkban_lock:
            job = _bulkban_jobs.get(user.id)
        if job and not job.get("done"):
            job["cancelled"] = True
            try:
                await query.edit_message_text(
                    sc("ᴄᴀɴᴄᴇʟʟᴀᴛɪᴏɴ ʀᴇǫᴜᴇꜱᴛᴇᴅ. ᴡᴀɪᴛɪɴɢ ꜰᴏʀ ʀᴜɴɴɪɴɢ ᴄʜᴇᴄᴋꜱ ᴛᴏ ꜰɪɴɪꜱʜ..."),
                    reply_markup=None,
                )
            except TelegramError:
                pass
        else:
            try:
                await query.edit_message_text(sc("ɴᴏ ᴀᴄᴛɪᴠᴇ ʙᴜʟᴋ ʙᴀɴ ᴊᴏʙ."), reply_markup=back_kb())
            except TelegramError:
                pass
        return

    if data == "accesskey":
        user_row = get_user(user.id)
        key = user_row["access_key"] if user_row else None
        if not key:
            text = sc("<b>ᴀᴄᴄᴇꜱꜱ ᴋᴇʏ</b>\n\nɴᴏ ᴋᴇʏ ʟɪɴᴋᴇᴅ.\nᴛᴀᴘ ʙᴇʟᴏᴡ ᴛᴏ ᴇɴᴛᴇʀ ᴏɴᴇ.")
            kb = access_kb()
        else:
            ok, reason = is_key_valid(key)
            row = db_query_one("SELECT * FROM access_keys WHERE key = ?", (key,))
            expires = row["expires_at"] if row and row["expires_at"] else "ɴᴇᴠᴇʀ"
            max_uses = row["max_uses"] if row else 0
            used = row["used_count"] if row else 0
            uses_str = f"{used}/{max_uses}" if max_uses else f"{used}/∞"
            text = sc(
                "<b>ᴀᴄᴄᴇꜱꜱ ᴋᴇʏ</b>\n\n"
                f"ᴋᴇʏ: <code>{key}</code>\n"
                f"ꜱᴛᴀᴛᴜꜱ: {'ᴀᴄᴛɪᴠᴇ' if ok else reason}\n"
                f"ᴇxᴘɪʀᴇꜱ: {expires}\n"
                f"ᴜꜱᴇꜱ: {uses_str}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(_smallcaps_text("change key"), callback_data="enterkey")],
                [InlineKeyboardButton(_smallcaps_text("back"), callback_data="main")],
            ])
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except TelegramError:
            pass
        return

    if data == "myaccount":
        user_row = get_user(user.id)
        if not user_row:
            await query.edit_message_text(sc("ɴᴏ ᴀᴄᴄᴏᴜɴᴛ ʀᴇᴄᴏʀᴅ."), reply_markup=back_kb())
            return
        used_ban = get_free_ban_usage(user.id)
        left_ban = max(0, FREE_BAN_LIMIT - used_ban)

        text = sc(
            "<b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛ</b>\n\n"
            f"ᴛᴇʟᴇɢʀᴀᴍ ɪᴅ: <code>{user_row['telegram_id']}</code>\n"
            f"ᴜꜱᴇʀɴᴀᴍᴇ: @{user_row['username'] or 'ɴ/ᴀ'}\n"
            f"ᴀᴄᴄᴇꜱꜱ: ꜰʀᴇᴇ\n\n"
            f"ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋꜱ: {user_row['total_checks']}\n"
            f"ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟ: {user_row['successful_checks']}\n"
            f"ꜰᴀɪʟᴇᴅ: {user_row['failed_checks']}\n"
            f"ᴛᴏᴛᴀʟ ᴜᴘʟᴏᴀᴅꜱ: {user_row['total_uploaded']}\n"
            f"ᴛᴏᴛᴀʟ ᴘʀᴏᴄᴇꜱꜱᴇᴅ: {user_row['total_processed']}\n\n"
            f"ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {used_ban}/{FREE_BAN_LIMIT} ({left_ban} ʟᴇꜰᴛ)\n\n"
            f"ᴊᴏɪɴᴇᴅ: {user_row['created_at']}\n"
            f"ʟᴀꜱᴛ ᴀᴄᴛɪᴠᴇ: {user_row['last_seen']}"
        )
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_kb())
        except TelegramError:
            pass
        return

    ok, reason = has_access(user.id)
    if not ok:
        try:
            await query.edit_message_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"), reply_markup=access_kb())
        except TelegramError:
            pass
        return

    if data == "single":
        state.awaiting = "single_check"
        try:
            await query.edit_message_text(
                sc("<b>ꜱɪɴɢʟᴇ ᴄʜᴇᴄᴋ</b>\n\nꜱᴇɴᴅ ᴛʜᴇ ᴅᴇᴠ/ᴅᴇᴠɪᴄᴇ ɪᴅ:"),
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb(),
            )
        except TelegramError:
            pass
        return

    if data == "bulk":
        try:
            await query.edit_message_text(
                sc(
                    "<b>ʙᴜʟᴋ ᴅᴇᴠ ᴄʜᴇᴄᴋ</b>\n\n"
                    "ᴜᴘʟᴏᴀᴅ ᴀ .ᴛxᴛ ꜰɪʟᴇ ᴡɪᴛʜ ᴏɴᴇ ᴅᴇᴠ ɪᴅ ᴘᴇʀ ʟɪɴᴇ.\n"
                    f"ᴍᴀx ꜱɪᴢᴇ: {MAX_FILE_SIZE // 1024 // 1024} ᴍʙ\n"
                    f"ᴍᴀx ʟɪɴᴇꜱ: {MAX_LINES:,}"
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb(),
            )
        except TelegramError:
            pass
        return

    if data == "upload":
        try:
            await query.edit_message_text(
                sc(
                    "<b>ᴜᴘʟᴏᴀᴅ ᴛxᴛ</b>\n\n"
                    "ꜱᴇɴᴅ ᴀ .ᴛxᴛ ꜰɪʟᴇ ɴᴏᴡ.\n\n"
                    "ᴀꜰᴛᴇʀ ᴜᴘʟᴏᴀᴅ, ʏᴏᴜ ᴄᴀɴ ᴄʜᴏᴏꜱᴇ ʙᴇᴛᴡᴇᴇɴ:\n"
                    "• ʙᴜʟᴋ ᴅᴇᴠ ᴄʜᴇᴄᴋ\n"
                    "• ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ"
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb(),
            )
        except TelegramError:
            pass
        return

    if data == "livestats":
        with _bulk_lock:
            job = _bulk_jobs.get(user.id)
        if job and not job.get("done"):
            try:
                await query.edit_message_text(
                    _format_live(job), parse_mode=ParseMode.HTML, reply_markup=back_kb()
                )
            except TelegramError:
                pass
        else:
            try:
                await query.edit_message_text(
                    format_live_stats(user.id), parse_mode=ParseMode.HTML, reply_markup=back_kb()
                )
            except TelegramError:
                pass
        return

    if data == "skinstats":
        rows = db_query(
            "SELECT skins FROM checks WHERE telegram_id = ? AND status = 'VALID' AND skins > 0",
            (user.id,),
        )
        rows_all = db_query(
            "SELECT skins FROM checks WHERE telegram_id = ? AND status = 'VALID'",
            (user.id,),
        )
        total_checked = len(rows_all)
        with_skins = len(rows)
        total_skins = sum(int(r["skins"] or 0) for r in rows)
        avg = (total_skins / total_checked) if total_checked else 0
        highest = max((int(r["skins"] or 0) for r in rows_all), default=0)
        text = sc(
            "<b>ꜱᴋɪɴ ꜱᴛᴀᴛɪꜱᴛɪᴄꜱ</b>\n\n"
            f"ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋᴇᴅ: {total_checked:,}\n"
            f"ᴀᴄᴄᴏᴜɴᴛꜱ ᴡɪᴛʜ ꜱᴋɪɴꜱ: {with_skins:,}\n"
            f"ᴛᴏᴛᴀʟ ꜱᴋɪɴꜱ ꜰᴏᴜɴᴅ: {total_skins:,}\n"
            f"ᴀᴠɢ ꜱᴋɪɴꜱ/ᴀᴄᴄᴏᴜɴᴛ: {avg:.2f}\n"
            f"ʜɪɢʜᴇꜱᴛ ꜱᴋɪɴ ᴄᴏᴜɴᴛ: {highest}"
        )
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_kb())
        except TelegramError:
            pass
        return

    if data == "myresults":
        uploads = db_query(
            "SELECT * FROM uploads WHERE telegram_id = ? ORDER BY id DESC LIMIT 10",
            (user.id,),
        )
        if not uploads:
            try:
                await query.edit_message_text(
                    sc("ɴᴏ ʀᴇꜱᴜʟᴛꜱ ʏᴇᴛ. ʀᴜɴ ᴀ ʙᴜʟᴋ ᴄʜᴇᴄᴋ ꜰɪʀꜱᴛ."),
                    reply_markup=back_kb(),
                )
            except TelegramError:
                pass
            return
        lines = [sc("<b>ᴍʏ ʀᴇᴄᴇɴᴛ ᴜᴘʟᴏᴀᴅꜱ</b>"), ""]
        for u in uploads:
            lines.append(
                sc(
                    f"• <b>{_esc(u['filename'])}</b>\n"
                    f"  {u['processed']}/{u['total_lines']} ᴘʀᴏᴄᴇꜱꜱᴇᴅ | ᴠᴀʟɪᴅ {u['valid']} | ɪɴᴠᴀʟɪᴅ {u['invalid']} | ᴇʀʀ {u['errors']}\n"
                    f"  {u['uploaded_at']}"
                )
            )
        try:
            await query.edit_message_text(
                "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=back_kb()
            )
        except TelegramError:
            pass
        return

    if data == "admin":
        if user.id != ADMIN_ID:
            return
        try:
            await query.edit_message_text(
                sc("<b>ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ</b>"),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_kb(),
            )
        except TelegramError:
            pass
        return

    if data.startswith("admin_"):
        if user.id != ADMIN_ID:
            return
        await _handle_admin_callback(update, context, data)
        return


async def _handle_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    query = update.callback_query
    user = query.from_user
    state = get_state(user.id)

    if data == "admin_stats":
        totals = _global_stats()
        notban_count = db_query_one("SELECT COUNT(*) AS c FROM not_banned_devices")
        notban_c = notban_count["c"] if notban_count else 0
        text = sc(
            "<b>ɢʟᴏʙᴀʟ ꜱᴛᴀᴛɪꜱᴛɪᴄꜱ</b>\n\n"
            f"ᴛᴏᴛᴀʟ ᴜꜱᴇʀꜱ: {totals['total_users']}\n"
            f"ᴀᴄᴛɪᴠᴇ ᴜꜱᴇʀꜱ: {totals['active_users']}\n"
            f"ᴇxᴘɪʀᴇᴅ ᴜꜱᴇʀꜱ: {totals['expired_users']}\n"
            f"ᴛᴏᴛᴀʟ ᴜᴘʟᴏᴀᴅꜱ: {totals['total_uploads']}\n"
            f"ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋꜱ: {totals['total_checks']}\n"
            f"ᴠᴀʟɪᴅ: {totals['valid']}\n"
            f"ɪɴᴠᴀʟɪᴅ: {totals['invalid']}\n"
            f"ᴇʀʀᴏʀꜱ: {totals['errors']}\n"
            f"ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {totals['checks_today']}\n"
            f"ᴜᴘʟᴏᴀᴅꜱ ᴛᴏᴅᴀʏ: {totals['uploads_today']}\n"
            f"ɴᴏᴛ ʙᴀɴɴᴇᴅ ᴅᴇᴠɪᴄᴇꜱ: {notban_c}"
        )
        await query.edit_message_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")],
            ]),
        )
        return

    if data == "admin_users":
        rows = db_query("SELECT telegram_id, username, first_name, access_key, status FROM users ORDER BY last_seen DESC LIMIT 20")
        if not rows:
            await query.edit_message_text(
                sc("ɴᴏ ᴜꜱᴇʀꜱ ʏᴇᴛ."),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
                ),
            )
            return
        lines = [sc("<b>ʀᴇᴄᴇɴᴛ ᴜꜱᴇʀꜱ</b>"), ""]
        for r in rows:
            lines.append(
                sc(
                    f"• <code>{r['telegram_id']}</code> @{r['username'] or '-'} | "
                    f"{r['status']} | ᴋᴇʏ={'ʏᴇꜱ' if r['access_key'] else 'ɴᴏ'}"
                )
            )
        lines.append(sc("\nꜱᴇᴀʀᴄʜ ᴡɪᴛʜ /user &lt;id&gt;"))
        await query.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return

    if data == "admin_valid_devids":
        rows = db_query(
            "SELECT device_id, MAX(checked_at) AS last_seen "
            "FROM checks WHERE status = 'VALID' AND device_id != '' "
            "GROUP BY device_id ORDER BY last_seen DESC"
        )
        if not rows:
            await query.edit_message_text(
                sc("ɴᴏ ᴠᴀʟɪᴅ ᴅᴇᴠ ɪᴅꜱ ꜰᴏᴜɴᴅ ʏᴇᴛ."),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
                ),
            )
            return

        content = "\n".join(r["device_id"] for r in rows) + "\n"
        data_bytes = content.encode("utf-8")
        filename = f"valid_devids_{datetime.datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.txt"

        try:
            await query.edit_message_text(
                sc(f"ᴘʀᴇᴘᴀʀɪɴɢ {len(rows):,} ᴜɴɪǫᴜᴇ ᴠᴀʟɪᴅ ᴅᴇᴠ ɪᴅꜱ..."),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
                ),
            )
        except TelegramError:
            pass

        try:
            await context.bot.send_document(
                chat_id=query.message.chat_id,
                document=io.BytesIO(data_bytes),
                filename=filename,
                caption=sc(
                    "<b>ᴠᴀʟɪᴅ ᴅᴇᴠ ɪᴅꜱ</b>\n\n"
                    f"ᴜɴɪǫᴜᴇ ᴅᴇᴠɪᴄᴇꜱ: <b>{len(rows):,}</b>\n"
                    f"ꜰɪʟᴇ ꜱɪᴢᴇ: {len(data_bytes) / 1024:.1f} ᴋʙ"
                ),
                parse_mode=ParseMode.HTML,
            )
        except TelegramError as e:
            try:
                await context.bot.send_message(
                    chat_id=query.message.chat_id,
                    text=sc(
                        f"ᴜᴘʟᴏᴀᴅ ꜰᴀɪʟᴇᴅ: {_esc(str(e))}\n"
                        f"ᴅᴀᴛᴀ ꜱɪᴢᴇ: {len(data_bytes) / 1024:.1f} ᴋʙ"
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except TelegramError:
                pass
        return

    if data == "admin_genkeys":
        keys = generate_key(user.id, expires_days=30, max_uses=0, count=5)
        text = sc("<b>ɢᴇɴᴇʀᴀᴛᴇᴅ ᴋᴇʏꜱ (30ᴅ, ᴜɴʟɪᴍɪᴛᴇᴅ ᴜꜱᴇꜱ)</b>\n\n") + "\n".join(f"<code>{k}</code>" for k in keys)
        await query.edit_message_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return

    if data == "admin_uploads":
        rows = db_query("SELECT * FROM uploads ORDER BY id DESC LIMIT 15")
        if not rows:
            await query.edit_message_text(
                sc("ɴᴏ ᴜᴘʟᴏᴀᴅꜱ ʏᴇᴛ."),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
                ),
            )
            return
        lines = [sc("<b>ᴜᴘʟᴏᴀᴅ ʜɪꜱᴛᴏʀʏ</b>"), ""]
        for r in rows:
            lines.append(
                sc(
                    f"• {_esc(r['filename'])} ʙʏ <code>{r['telegram_id']}</code>\n"
                    f"  {r['processed']}/{r['total_lines']} | ᴠᴀʟɪᴅ {r['valid']} ɪɴᴠᴀʟɪᴅ {r['invalid']} ᴇʀʀ {r['errors']} | {r['uploaded_at']}"
                )
            )
        await query.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return

    if data == "admin_logs":
        rows = db_query("SELECT * FROM logs ORDER BY id DESC LIMIT 20")
        lines = [sc("<b>ʀᴇᴄᴇɴᴛ ʟᴏɢꜱ</b>"), ""]
        for r in rows:
            lines.append(
                sc(f"• <code>{r['telegram_id']}</code> | {r['action']} | {r['details']} | {r['created_at']}")
            )
        await query.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return

    if data == "admin_ban":
        state.awaiting = "admin_ban"
        await query.edit_message_text(
            sc("ꜱᴇɴᴅ: <code>ban &lt;telegram_id&gt;</code> ᴏʀ <code>unban &lt;telegram_id&gt;</code>"),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return

    if data == "admin_settings":
        text = sc(
            "<b>ꜱᴇᴛᴛɪɴɢꜱ</b>\n\n"
            f"ᴡᴏʀᴋᴇʀꜱ: {DEFAULT_WORKERS} (ᴍᴀx {MAX_WORKERS})\n"
            f"ʙᴜʟᴋ-ʙᴀɴ ᴡᴏʀᴋᴇʀꜱ: {min(BULK_BAN_WORKERS, MAX_WORKERS)}\n"
            f"ᴍᴀx ꜰɪʟᴇ ꜱɪᴢᴇ: {MAX_FILE_SIZE // 1024 // 1024} ᴍʙ\n"
            f"ᴍᴀx ʟɪɴᴇꜱ: {MAX_LINES:,}\n"
            f"ᴘʀᴏɢʀᴇꜱꜱ ᴜᴘᴅᴀᴛᴇ: {PROGRESS_UPDATE_INTERVAL}ꜱ\n"
            f"ʀᴇǫᴜᴇꜱᴛ ᴛɪᴍᴇᴏᴜᴛ: {REQUEST_TIMEOUT}ꜱ\n"
            f"ʀᴀᴛᴇ ʟɪᴍɪᴛ: {RATE_LIMIT_PER_MIN}/ᴍɪɴ\n"
            f"ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ: {FREE_BAN_LIMIT}/ᴅᴀʏ"
        )
        await query.edit_message_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(_smallcaps_text("back"), callback_data="admin")]]
            ),
        )
        return


async def cmd_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /user <telegram_id>")
        return
    try:
        tid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Invalid ID.")
        return
    row = get_user(tid)
    if not row:
        await update.message.reply_text(sc("ᴜꜱᴇʀ ɴᴏᴛ ꜰᴏᴜɴᴅ."))
        return
    used_ban = get_free_ban_usage(tid)
    text = sc(
        f"ᴜꜱᴇʀ {tid}\n\n"
        f"ᴜꜱᴇʀɴᴀᴍᴇ: @{row['username'] or 'ɴ/ᴀ'}\n"
        f"ɴᴀᴍᴇ: {row['first_name'] or 'ɴ/ᴀ'}\n"
        f"ꜱᴛᴀᴛᴜꜱ: {row['status']}\n"
        f"ᴀᴄᴄᴇꜱꜱ ᴋᴇʏ: <code>{row['access_key'] or 'ɴᴏɴᴇ'}</code>\n"
        f"ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋꜱ: {row['total_checks']}\n"
        f"ᴠᴀʟɪᴅ: {row['successful_checks']}\n"
        f"ꜰᴀɪʟᴇᴅ: {row['failed_checks']}\n"
        f"ᴜᴘʟᴏᴀᴅꜱ: {row['total_uploaded']}\n"
        f"ᴘʀᴏᴄᴇꜱꜱᴇᴅ: {row['total_processed']}\n"
        f"ꜰʀᴇᴇ ʙᴀɴ ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {used_ban}/{FREE_BAN_LIMIT}\n"
        f"ᴊᴏɪɴᴇᴅ: {row['created_at']}\n"
        f"ʟᴀꜱᴛ ꜱᴇᴇɴ: {row['last_seen']}"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_key(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text(
            sc(
                "ᴜꜱᴀɢᴇ:\n"
                "/key gen [count] [days] [max_uses]\n"
                "/key revoke <key>\n"
                "/key extend <key> <days>\n"
                "/key info <key>"
            )
        )
        return
    sub = context.args[0].lower()

    if sub == "gen":
        count = int(context.args[1]) if len(context.args) > 1 else 1
        days = int(context.args[2]) if len(context.args) > 2 else None
        max_uses = int(context.args[3]) if len(context.args) > 3 else 0
        count = max(1, min(50, count))
        keys = generate_key(user.id, expires_days=days, max_uses=max_uses, count=count)
        await update.message.reply_text(
            sc("ɢᴇɴᴇʀᴀᴛᴇᴅ:\n") + "\n".join(f"<code>{k}</code>" for k in keys),
            parse_mode=ParseMode.HTML,
        )
        return

    if sub == "revoke" and len(context.args) >= 2:
        key = context.args[1]
        ok = revoke_key(key)
        await update.message.reply_text(sc("ʀᴇᴠᴏᴋᴇᴅ." if ok else "ɴᴏᴛ ꜰᴏᴜɴᴅ."))
        return

    if sub == "extend" and len(context.args) >= 3:
        key = context.args[1]
        days = int(context.args[2])
        ok = extend_key(key, days)
        await update.message.reply_text(sc("ᴇxᴛᴇɴᴅᴇᴅ." if ok else "ɴᴏᴛ ꜰᴏᴜɴᴅ."))
        return

    if sub == "info" and len(context.args) >= 2:
        key = context.args[1]
        row = db_query_one("SELECT * FROM access_keys WHERE key = ?", (key,))
        if not row:
            await update.message.reply_text(sc("ɴᴏᴛ ꜰᴏᴜɴᴅ."))
            return
        text = sc(
            f"<code>{row['key']}</code>\n"
            f"ꜱᴛᴀᴛᴜꜱ: {row['status']}\n"
            f"ᴄʀᴇᴀᴛᴇᴅ: {row['created_at']}\n"
            f"ᴇxᴘɪʀᴇꜱ: {row['expires_at'] or 'ɴᴇᴠᴇʀ'}\n"
            f"ᴜꜱᴇꜱ: {row['used_count']}/{row['max_uses'] or '∞'}\n"
            f"ᴄʀᴇᴀᴛᴇᴅ ʙʏ: {row['created_by']}"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
        return

    await update.message.reply_text(sc("ᴜɴᴋɴᴏᴡɴ ꜱᴜʙᴄᴏᴍᴍᴀɴᴅ."))


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id != ADMIN_ID:
        return
    totals = _global_stats()
    text = sc(
        "<b>ɢʟᴏʙᴀʟ ꜱᴛᴀᴛɪꜱᴛɪᴄꜱ</b>\n\n"
        f"ᴛᴏᴛᴀʟ ᴜꜱᴇʀꜱ: {totals['total_users']}\n"
        f"ᴀᴄᴛɪᴠᴇ ᴜꜱᴇʀꜱ: {totals['active_users']}\n"
        f"ᴇxᴘɪʀᴇᴅ ᴜꜱᴇʀꜱ: {totals['expired_users']}\n"
        f"ᴛᴏᴛᴀʟ ᴜᴘʟᴏᴀᴅꜱ: {totals['total_uploads']}\n"
        f"ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋꜱ: {totals['total_checks']}\n"
        f"ᴠᴀʟɪᴅ: {totals['valid']}\n"
        f"ɪɴᴠᴀʟɪᴅ: {totals['invalid']}\n"
        f"ᴇʀʀᴏʀꜱ: {totals['errors']}\n"
        f"ᴄʜᴇᴄᴋꜱ ᴛᴏᴅᴀʏ: {totals['checks_today']}\n"
        f"ᴜᴘʟᴏᴀᴅꜱ ᴛᴏᴅᴀʏ: {totals['uploads_today']}"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


def _global_stats() -> Dict[str, int]:
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")

    total_users = db_query_one("SELECT COUNT(*) AS c FROM users")["c"]
    active_users = db_query_one(
        "SELECT COUNT(DISTINCT telegram_id) AS c FROM checks WHERE checked_at >= ?",
        (today + " 00:00:00",),
    )["c"]

    expired_users = db_query_one(
        "SELECT COUNT(*) AS c FROM users u WHERE u.access_key IS NULL"
    )["c"]

    total_uploads = db_query_one("SELECT COUNT(*) AS c FROM uploads")["c"]
    total_checks = db_query_one("SELECT COUNT(*) AS c FROM checks")["c"]
    valid = db_query_one("SELECT COUNT(*) AS c FROM checks WHERE status = 'VALID'")["c"]
    invalid = db_query_one("SELECT COUNT(*) AS c FROM checks WHERE status = 'INVALID'")["c"]
    errors = db_query_one(
        "SELECT COUNT(*) AS c FROM checks WHERE status NOT IN ('VALID','INVALID')"
    )["c"]
    checks_today = db_query_one(
        "SELECT COUNT(*) AS c FROM checks WHERE checked_at >= ?", (today + " 00:00:00",)
    )["c"]
    uploads_today = db_query_one(
        "SELECT COUNT(*) AS c FROM uploads WHERE uploaded_at >= ?", (today + " 00:00:00",)
    )["c"]

    return {
        "total_users": total_users,
        "active_users": active_users,
        "expired_users": expired_users,
        "total_uploads": total_uploads,
        "total_checks": total_checks,
        "valid": valid,
        "invalid": invalid,
        "errors": errors,
        "checks_today": checks_today,
        "uploads_today": uploads_today,
    }


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    state = get_state(user.id)
    upsert_user(user.id, user.username or "", user.first_name or "")

    if state.awaiting == "access_key":
        state.awaiting = None
        ok, reason = redeem_key(user.id, text)
        if ok:
            await update.message.reply_text(
                sc("ᴀᴄᴄᴇꜱꜱ ᴋᴇʏ ᴀᴄᴄᴇᴘᴛᴇᴅ!\nᴜꜱᴇ ᴛʜᴇ ᴍᴇɴᴜ ᴛᴏ ᴄᴏɴᴛɪɴᴜᴇ."),
                reply_markup=main_menu_kb(user.id),
            )
        else:
            await update.message.reply_text(
                sc(f"ᴋᴇʏ ʀᴇᴊᴇᴄᴛᴇᴅ: {reason}"),
                reply_markup=access_kb(),
            )
        return

    if state.awaiting == "admin_ban" and user.id == ADMIN_ID:
        state.awaiting = None
        parts = text.split()
        if len(parts) != 2:
            await update.message.reply_text(sc("ᴜꜱᴀɢᴇ: ban <id> | unban <id>"))
            return
        cmd, tid_str = parts[0].lower(), parts[1]
        try:
            tid = int(tid_str)
        except ValueError:
            await update.message.reply_text(sc("ɪɴᴠᴀʟɪᴅ ɪᴅ."))
            return
        if cmd == "ban":
            db_exec("UPDATE users SET status = 'banned' WHERE telegram_id = ?", (tid,))
            log_action(user.id, "ban_user", str(tid))
            await update.message.reply_text(sc(f"ʙᴀɴɴᴇᴅ {tid}"))
        elif cmd == "unban":
            db_exec("UPDATE users SET status = 'active' WHERE telegram_id = ?", (tid,))
            log_action(user.id, "unban_user", str(tid))
            await update.message.reply_text(sc(f"ᴜɴʙᴀɴɴᴇᴅ {tid}"))
        else:
            await update.message.reply_text(sc("ᴜɴᴋɴᴏᴡɴ ᴄᴏᴍᴍᴀɴᴅ."))
        return

    if state.awaiting == "single_check":
        state.awaiting = None
        ok, reason = has_access(user.id)
        if not ok:
            await update.message.reply_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"))
            return
        if not rate_ok(user.id):
            await update.message.reply_text(sc("ʀᴀᴛᴇ ʟɪᴍɪᴛ ᴇxᴄᴇᴇᴅᴇᴅ. ᴛʀʏ ᴀɢᴀɪɴ ʟᴀᴛᴇʀ."))
            return

        await update.message.reply_text(sc("ᴄʜᴇᴄᴋɪɴɢ, ᴘʟᴇᴀꜱᴇ ᴡᴀɪᴛ..."))
        result = await _run_check_async(text)

        if result.valid:
            info = result.info
            text_out = sc(
                "<b>ᴠᴀʟɪᴅ</b>\n\n"
                f"ᴅᴇᴠɪᴄᴇ ɪᴅ: <code>{_esc(info.get('device_id'))}</code>\n"
                f"ᴀᴄᴄᴏᴜɴᴛ ɪᴅ: <code>{info.get('account_id')}</code>\n"
                f"ᴢᴏɴᴇ ɪᴅ: <code>{info.get('zone_id')}</code>\n"
                f"ʀᴏʟᴇ ɪᴅ: <code>{info.get('role_id')}</code>\n"
                f"ɴɪᴄᴋɴᴀᴍᴇ: {_esc(info.get('nickname'))}\n"
                f"ʟᴇᴠᴇʟ: {info.get('level')}\n"
                f"ʀᴀɴᴋ: {_esc(info.get('rank'))}\n"
                f"ʀᴀɴᴋ ᴘᴏɪɴᴛꜱ: {info.get('rank_points')}\n"
                f"ᴄʀᴇᴀᴛᴇᴅ: {_esc(info.get('created'))}\n"
                f"ʟᴀꜱᴛ ʟᴏɢɪɴ: {_esc(info.get('last_login'))}\n"
                f"ʜᴇʀᴏᴇꜱ: {info.get('heroes')}\n"
                f"ꜱᴋɪɴꜱ: {info.get('skins')}\n"
                f"ᴄᴏʟʟᴇᴄᴛᴏʀ: {_esc(info.get('collector'))}\n"
                f"ꜱᴇʀᴠᴇʀ/ᴢᴏɴᴇ: {info.get('server')}/{info.get('zone_id')}\n"
                f"ᴡɪɴ ʀᴀᴛᴇ: {_esc(info.get('win_rate'))}\n"
                f"ᴍᴀᴛᴄʜᴇꜱ: {info.get('matches')}\n"
                f"ʀᴇꜱᴘᴏɴꜱᴇ: {result.timings['total']:.0f} ᴍꜱ"
            )
            _persist_single_check(user.id, info, result.timings["total"], "VALID")
            append_device_log(user.id, text, "VALID")
            await update.message.reply_text(text_out, parse_mode=ParseMode.HTML,
                                            reply_markup=back_kb())
        elif result.invalid:
            _persist_single_check(user.id, {"device_id": text}, result.timings["total"], "INVALID")
            append_device_log(user.id, text, "INVALID")
            await update.message.reply_text(
                sc(f"<b>ɪɴᴠᴀʟɪᴅ</b>\n\n<code>{_esc(text)}</code>"),
                parse_mode=ParseMode.HTML, reply_markup=back_kb(),
            )
        else:
            _persist_single_check(user.id, {"device_id": text}, result.timings["total"],
                                  result.error_type or "UNKNOWN")
            append_device_log(user.id, text, "ERROR")
            await update.message.reply_text(
                sc(
                    "<b>ᴄʜᴇᴄᴋ ᴇʀʀᴏʀ</b>\n\n"
                    f"ᴛʏᴘᴇ: {result.error_type or 'ᴜɴᴋɴᴏᴡɴ'}\n"
                    f"ᴍᴇꜱꜱᴀɢᴇ: {_esc(result.error or 'ᴜɴᴋɴᴏᴡɴ ᴇʀʀᴏʀ')}"
                ),
                parse_mode=ParseMode.HTML, reply_markup=back_kb(),
            )
        return

    if user.id == ADMIN_ID and text.startswith("/"):
        return

    await update.message.reply_text(sc("ᴜꜱᴇ /start ᴛᴏ ᴏᴘᴇɴ ᴛʜᴇ ᴍᴇɴᴜ."))


def _persist_single_check(telegram_id: int, info: Dict[str, Any], ms: float, status: str):
    try:
        db_exec(
            "INSERT INTO checks (telegram_id, device_id, status, nickname, level, rank, skins, heroes, response_ms, checked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                telegram_id, info.get("device_id", ""), status,
                info.get("nickname"), info.get("level"), info.get("rank"),
                info.get("skins"), info.get("heroes"), ms, now_iso(),
            ),
        )
        success = 1 if status == "VALID" else 0
        fail = 0 if status == "VALID" else 1
        db_exec(
            "UPDATE users SET total_checks = total_checks + 1, "
            "successful_checks = successful_checks + ?, "
            "failed_checks = failed_checks + ? WHERE telegram_id = ?",
            (success, fail, telegram_id),
        )
    except Exception:
        log.exception("persist_single_check failed")


async def _run_check_async(device_id: str) -> CheckResult:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, validate_dev_id, device_id)


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg = update.message
    if not user or not msg or not msg.document:
        return

    state = get_state(user.id)
    upsert_user(user.id, user.username or "", user.first_name or "")

    ok, reason = has_access(user.id)
    if not ok:
        await msg.reply_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"))
        return

    doc = msg.document
    fname = (doc.file_name or "upload.txt").strip()

    base = os.path.basename(fname)
    if not base.lower().endswith(".txt"):
        await msg.reply_text(sc("ᴏɴʟʏ .ᴛxᴛ ꜰɪʟᴇꜱ ᴀʀᴇ ᴀʟʟᴏᴡᴇᴅ."))
        return
    if doc.file_size and doc.file_size > MAX_FILE_SIZE:
        await msg.reply_text(sc(f"ꜰɪʟᴇ ᴛᴏᴏ ʟᴀʀɢᴇ. ᴍᴀx {MAX_FILE_SIZE // 1024 // 1024} ᴍʙ."))
        return

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    local_path = os.path.join(UPLOAD_DIR, f"{user.id}_{int(time.time())}_{safe_name}")

    try:
        tg_file = await context.bot.get_file(doc.file_id)
        await tg_file.download_to_drive(local_path)
    except TelegramError as e:
        await msg.reply_text(sc(f"ᴅᴏᴡɴʟᴏᴀᴅ ꜰᴀɪʟᴇᴅ: {e.message}"))
        return

    try:
        with open(local_path, "r", encoding="utf-8", errors="ignore") as f:
            raw_content = f.read()
    except Exception as e:
        await msg.reply_text(sc(f"ᴄᴏᴜʟᴅ ɴᴏᴛ ʀᴇᴀᴅ ꜰɪʟᴇ: {e}"))
        try:
            os.remove(local_path)
        except Exception:
            pass
        return

    raw_lines = raw_content.splitlines()
    entries = [ln.strip() for ln in raw_lines if ln.strip()]
    if not entries:
        await msg.reply_text(sc("ꜰɪʟᴇ ᴄᴏɴᴛᴀɪɴꜱ ɴᴏ ᴅᴇᴠɪᴄᴇ ɪᴅꜱ."))
        try:
            os.remove(local_path)
        except Exception:
            pass
        return
    if len(entries) > MAX_LINES:
        await msg.reply_text(sc(f"ᴛᴏᴏ ᴍᴀɴʏ ʟɪɴᴇꜱ. ᴍᴀx {MAX_LINES:,}."))
        try:
            os.remove(local_path)
        except Exception:
            pass
        return

    try:
        saved_path = save_uploaded_txt(user.id, raw_content, base)
        log.info("Saved upload to %s", saved_path)
    except Exception:
        log.exception("Failed to save uploaded TXT permanently")

    seen = set()
    unique_entries = []
    for d in entries:
        if d not in seen:
            seen.add(d)
            unique_entries.append(d)
    duplicates_removed = len(entries) - len(unique_entries)

    state.pending_upload = {
        "path": local_path,
        "filename": safe_name,
        "size": os.path.getsize(local_path),
        "entries": entries,
        "unique": unique_entries,
        "duplicates_removed": duplicates_removed,
    }

    size_mb = os.path.getsize(local_path) / (1024 * 1024)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_smallcaps_text("bulk dev check"), callback_data="start_bulk")],
        [InlineKeyboardButton(_smallcaps_text("bulk ban check"), callback_data="start_bulkban")],
        [InlineKeyboardButton(_smallcaps_text("cancel"), callback_data="cancel_bulk")],
    ])
    await msg.reply_text(
        sc(
            "<b>ꜰɪʟᴇ ʀᴇᴄᴇɪᴠᴇᴅ</b>\n\n"
            f"ꜰɪʟᴇɴᴀᴍᴇ: <code>{_esc(safe_name)}</code>\n"
            f"ꜱɪᴢᴇ: {size_mb:.2f} ᴍʙ\n"
            f"ʟᴏᴀᴅᴇᴅ: {len(entries):,}\n"
            f"ᴅᴜᴘʟɪᴄᴀᴛᴇꜱ ʀᴇᴍᴏᴠᴇᴅ: {duplicates_removed:,}\n"
            f"ᴜɴɪǫᴜᴇ ᴅᴇᴠɪᴄᴇꜱ: {len(unique_entries):,}\n\n"
            "ᴄʜᴏᴏꜱᴇ ᴀ ᴄʜᴇᴄᴋ ᴍᴏᴅᴇ:"
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def on_start_bulk(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    await query.answer()
    state = get_state(user.id)

    if query.data == "cancel_bulk":
        if state.pending_upload:
            try:
                os.remove(state.pending_upload["path"])
            except Exception:
                pass
            state.pending_upload = None
        try:
            await query.edit_message_text(sc("ᴄᴀɴᴄᴇʟʟᴇᴅ."), reply_markup=back_kb())
        except TelegramError:
            pass
        return

    if query.data == "start_bulkban":
        if not state.pending_upload:
            try:
                await query.edit_message_text(sc("ɴᴏ ᴘᴇɴᴅɪɴɢ ᴜᴘʟᴏᴀᴅ."), reply_markup=back_kb())
            except TelegramError:
                pass
            return
        ok, reason = has_access(user.id)
        if not ok:
            try:
                await query.edit_message_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"))
            except TelegramError:
                pass
            return
        if not rate_ok(user.id):
            try:
                await query.edit_message_text(sc("ʀᴀᴛᴇ ʟɪᴍɪᴛ ᴇxᴄᴇᴇᴅᴇᴅ."))
            except TelegramError:
                pass
            return

        upload = state.pending_upload
        state.pending_upload = None

        try:
            await query.edit_message_text(
                sc(
                    f"ꜱᴛᴀʀᴛɪɴɢ ʙᴜʟᴋ ʙᴀɴ ᴄʜᴇᴄᴋ ꜰᴏʀ {len(upload['unique']):,} ᴜɴɪǫᴜᴇ ɪᴅꜱ...\n"
                    f"({upload['duplicates_removed']:,} ᴅᴜᴘʟɪᴄᴀᴛᴇꜱ ʀᴇᴍᴏᴠᴇᴅ)"
                )
            )
        except TelegramError:
            pass

        try:
            os.remove(upload["path"])
        except Exception:
            pass

        run_bulk_ban_job(
            context.application, user.id, query.message.chat_id,
            upload["unique"], upload["filename"],
            len(upload["entries"]), upload["duplicates_removed"],
        )
        return

    if query.data == "start_bulk":
        if not state.pending_upload:
            try:
                await query.edit_message_text(sc("ɴᴏ ᴘᴇɴᴅɪɴɢ ᴜᴘʟᴏᴀᴅ."), reply_markup=back_kb())
            except TelegramError:
                pass
            return
        ok, reason = has_access(user.id)
        if not ok:
            try:
                await query.edit_message_text(sc(f"ᴀᴄᴄᴇꜱꜱ ᴅᴇɴɪᴇᴅ: {reason}"))
            except TelegramError:
                pass
            return
        if not rate_ok(user.id):
            try:
                await query.edit_message_text(sc("ʀᴀᴛᴇ ʟɪᴍɪᴛ ᴇxᴄᴇᴇᴅᴇᴅ."))
            except TelegramError:
                pass
            return

        upload = state.pending_upload
        state.pending_upload = None

        devices = upload["unique"]

        db_exec(
            "INSERT INTO uploads (telegram_id, filename, file_size, uploaded_at, total_lines) "
            "VALUES (?, ?, ?, ?, ?)",
            (user.id, upload["filename"], upload["size"], now_iso(), len(upload["entries"])),
        )
        row = db_query_one(
            "SELECT id FROM uploads WHERE telegram_id = ? ORDER BY id DESC LIMIT 1",
            (user.id,),
        )
        upload_id = row["id"] if row else None

        db_exec(
            "UPDATE users SET total_uploaded = total_uploaded + 1 WHERE telegram_id = ?",
            (user.id,),
        )

        try:
            await query.edit_message_text(
                sc(
                    f"ꜱᴛᴀʀᴛɪɴɢ ʙᴜʟᴋ ᴅᴇᴠ ᴄʜᴇᴄᴋ ꜰᴏʀ {len(devices):,} ᴜɴɪǫᴜᴇ ɪᴅꜱ "
                    f"({upload['duplicates_removed']:,} ᴅᴜᴘʟɪᴄᴀᴛᴇꜱ ʀᴇᴍᴏᴠᴇᴅ)..."
                )
            )
        except TelegramError:
            pass

        try:
            os.remove(upload["path"])
        except Exception:
            pass

        run_bulk_job(context.application, user.id, query.message.chat_id,
                     devices, DEFAULT_WORKERS, upload_id)


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    state = get_state(user.id)
    state.awaiting = None
    if state.pending_upload:
        try:
            os.remove(state.pending_upload["path"])
        except Exception:
            pass
        state.pending_upload = None

    with _bulkban_lock:
        job = _bulkban_jobs.get(user.id)
    if job and not job.get("done"):
        job["cancelled"] = True

    await update.message.reply_text(sc("ᴄᴀɴᴄᴇʟʟᴇᴅ."))


# ═══════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════

async def _post_init(application: Application):
    set_main_loop(asyncio.get_running_loop())
    await application.bot.set_my_commands([
        BotCommand("start", _smallcaps_text("main menu")),
        BotCommand("help", _smallcaps_text("help")),
        BotCommand("checkban", _smallcaps_text("check device ban status")),
        BotCommand("cancel", _smallcaps_text("cancel operation")),
    ])
    log.info("Bot started")
    log.info("Database ready")
    log.info("Bulk checker ready")


def main():
    if BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        print("Set BOT_TOKEN at the top of bot.py before running.")
        sys.exit(1)

    ensure_dirs()
    init_db()
    _load_notban_cache()
    log.info("Database initialized.")

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(_post_init)
        .build()
    )

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("checkban", cmd_checkban))
    application.add_handler(CommandHandler("cancel", cmd_cancel))
    application.add_handler(CommandHandler("user", cmd_user))
    application.add_handler(CommandHandler("key", cmd_key))
    application.add_handler(CommandHandler("stats", cmd_stats))
    application.add_handler(MessageHandler(filters.Document.ALL, on_document))
    application.add_handler(CallbackQueryHandler(
        on_start_bulk, pattern="^(start_bulk|start_bulkban|cancel_bulk)$"
    ))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    log.info("Starting bot polling...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nShutting down...")
