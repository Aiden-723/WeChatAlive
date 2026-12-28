"""只为已确认的 @ 读取同群图片，优先匹配本地可直接解码的图片。"""

import base64
import hashlib
import io
from pathlib import Path
import threading
import time
from collections import OrderedDict

from .chat_memory import sender_key


class ImagePairs:
    """轮询线程关联消息，等待发生在群工作线程，不阻塞其他群。"""

    def __init__(self):
        self.previous = {}

    def observe(self, group, message, prompt, previous=None):
        last = self.previous.pop(group, previous)
        waiting = last.get("_waiting") if last else None
        if "quoted_image_id" in message and prompt:
            message["_picture"] = ("quote", message["quoted_image_id"])
        elif (last and last.get("create_time") and message.get("create_time")
              and sender_key(last) and sender_key(last) == sender_key(message)):
            gap = message["create_time"] - last["create_time"]
            if 0 <= gap <= 3:
                if waiting and message["type"] == "图片":
                    last["_picture"] = ("after", message.get("image_id", ""))
                    last["image_identity"] = message.get("image_identity")
                elif prompt and "reply_title" not in message and last["type"] == "图片":
                    message["_picture"] = ("before", last.get("image_id", ""))
                    message["image_identity"] = last.get("image_identity")
        if waiting:
            waiting.set()
        if prompt and "reply_title" not in message and "_picture" not in message:
            message["_waiting"] = threading.Event()
            self.previous[group] = message
        elif message["type"] == "图片" and not (waiting and "_picture" in last):
            self.previous[group] = {k: message.get(k) for k in
                                    ("type", "sender_id", "sender_username", "create_time", "image_id", "image_identity")}


def _local_picture(account_dir, group, identity):
    """只接受当前群目录下、文件内容与消息标识相符的普通图片。"""
    if not identity:
        return None
    from PIL import Image, ImageOps

    when, digests = identity
    root = Path(account_dir).resolve()
    month = time.strftime("%Y-%m", time.localtime(when))
    room = hashlib.md5(group.encode(), usedforsecurity=False).hexdigest()
    folders = (root / "msg" / "attach" / room / month / "Img",
               root / "cache" / month / "Message" / room / "Bubble")
    for folder in folders:
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for path in folder.iterdir():
            try:
                if not path.is_file() or path.is_symlink():
                    continue
                stat = path.stat()
                # 文件名可能是客户端内部编号，时间只用于缩小候选范围。
                if path.stem.lower() not in digests and abs(stat.st_mtime - when) > 300:
                    continue
                if stat.st_size > 16 * 1024 * 1024:
                    continue
                with path.open("rb") as f:
                    head = f.read(12)
                    if not head.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF", b"BM")):
                        continue
                    raw = head + f.read(16 * 1024 * 1024)
                if hashlib.md5(raw, usedforsecurity=False).hexdigest() not in digests:
                    continue
                with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "GIF", "WEBP", "BMP"]) as im:
                    if im.width * im.height > 32_000_000:
                        continue
                    im.thumbnail((1536, 1536))
                    image = ImageOps.exif_transpose(im).convert("RGB")
                    image.info.clear()
                    out = io.BytesIO()
                    image.save(out, "JPEG", quality=90)
                    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
    return None


def _match(items, title, direction):
    def norm(text):
        return " ".join(text.split())

    matches = []
    for index, item in enumerate(items):
        if item.ClassName != "mmui::ChatTextItemView":
            continue
        text, sep, ref = item.Name.rpartition("\n引用 ")
        if direction == "quote":
            if sep and ref.rstrip().endswith("图片") and norm(text) == norm(title):
                matches.append(item)
        elif norm(item.Name) == norm(title):
            neighbor = index + (1 if direction == "after" else -1)
            if 0 <= neighbor < len(items) and items[neighbor].ClassName == "mmui::ChatImageItemView":
                matches.append(items[neighbor])
    return matches[0] if len(matches) == 1 else None


def _picture_only(row, quoted, scale):
    """从收到的消息行分离图片，拒绝头像、文本框、群昵称及无法唯一定位的区域。"""
    import cv2
    import numpy as np

    pixels = np.asarray(row.convert("RGB"), dtype=np.int16)
    mask = (np.max(abs(pixels - pixels[:, :1]), axis=2) > 8).astype("uint8")
    boxes = cv2.connectedComponentsWithStats(mask)[2][1:]
    candidates = []
    for x, y, width, height, area in boxes:
        if area < width * height * 0.68:
            continue
        left, top, w, h = (v / scale for v in (x, y, width, height))
        bottom = (row.height - y - height) / scale
        if quoted:
            # 引用条有竖线，缩略图位于原作者昵称右侧。
            if not (82 <= left <= 380 and top >= 56 and 9 <= bottom <= 34
                    and 36 <= max(w, h) <= 44 and min(w, h) >= 12):
                continue
            if not any(58 <= bx / scale <= 67 and bw <= 4 * scale
                       and by <= y + 2 * scale and by + bh >= y + height - 2 * scale
                       for bx, by, bw, bh, _ in boxes):
                continue
        elif not (57 <= left <= 68 and 23 <= top <= 36 and 6 <= bottom <= 20
                  and min(w, h) >= 30 and max(w, h) >= 70):
            continue
        candidates.append((int(x), int(y), int(x + width), int(y + height)))
    if len(candidates) != 1:
        return None
    image = row.crop(candidates[0])
    if quoted:
        image = image.resize((image.width * 5, image.height * 5))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _preview(window, name, title, direction):
    import ctypes
    import win32gui
    from .background import _is_group
    from .utils.win32 import capture

    hwnd = window.NativeWindowHandle
    if win32gui.IsIconic(hwnd) or not _is_group(window, name):
        return None
    listing = window.ListControl(AutomationId="chat_message_list")
    if not listing.Exists(0.2):
        return None

    def locate():
        item = _match(listing.GetChildren(), title, direction)
        if not item:
            return None
        r = item.BoundingRectangle
        outer = listing.BoundingRectangle
        if r.top < outer.top or r.bottom > outer.bottom or r.left < outer.left or r.right > outer.right:
            return None
        return item.Element.GetRuntimeId(), (r.left, r.top, r.right, r.bottom)

    located = locate()
    if not located:
        return None
    row = capture(hwnd, located[1])
    if locate() != located or not _is_group(window, name):
        return None
    scale = (ctypes.windll.user32.GetDpiForWindow(hwnd) or 96) / 96
    return _picture_only(row, direction == "quote", scale)


class ImageReader:
    """单个账号的本地图片缓存。调用方用发送锁串行访问，不写入磁盘。"""

    def __init__(self, account_dir):
        self.account_dir = account_dir
        self.cache = OrderedDict()

    def _remember(self, key, data):
        self.cache[key] = (time.monotonic(), data)
        self.cache.move_to_end(key)
        while len(self.cache) > 16:
            self.cache.popitem(last=False)

    def preload(self, group, name, message):
        """收到图时只读本地和当前可见会话，不切群、不点击、不调用模型。"""
        server_id = message.get("image_id")
        if not server_id or server_id == "0" or sender_key(message) == "self":
            return False
        key = (group, server_id)
        if key in self.cache and time.monotonic() - self.cache[key][0] <= 600:
            return True
        data = _local_picture(self.account_dir, group, message.get("image_identity"))
        anchor = message.get("_previous_text")
        if not data and anchor and name:
            from . import uia
            from .background import account_window
            with uia.UIAutomationInitializerInThread():
                window = account_window(uia, self.account_dir)
                data = _preview(window, name, anchor, "after")
        if not data:
            return False
        self._remember(key, data)
        return True

    def read(self, group, name, title, picture, identity=None):
        direction, server_id = picture
        key = (group, server_id)
        now = time.monotonic()
        while self.cache and now - next(iter(self.cache.values()))[0] > 600:
            self.cache.popitem(last=False)
        if key in self.cache:
            return self.cache[key][1]
        try:
            local = _local_picture(self.account_dir, group, identity)
        except OSError:
            local = None
        if local:
            print("图片来源：微信本地文件，已核对内容标识", flush=True)
            return local
        from . import uia
        from .background import account_window, _open_group

        with uia.UIAutomationInitializerInThread():
            window = account_window(uia, self.account_dir)
            _open_group(window, name)
            for _ in range(3):
                data = _preview(window, name, title, direction)
                if data:
                    if direction != "quote" and server_id and server_id != "0":
                        self._remember(key, data)
                    return data
                time.sleep(0.15)
        return None
