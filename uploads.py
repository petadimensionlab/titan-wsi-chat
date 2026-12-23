"""Temporary per-browser images on a Linux tmpfs. Never join the slide index."""
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Timer
import hashlib
import os
import secrets
import shutil
import tempfile

from flask import request, session
import openslide
from PIL import Image


class UploadFull(ValueError):
    pass


def memory_mount(path):
    """Check the configured directory itself is mounted as tmpfs."""
    if not path.is_dir() or not Path("/proc/self/mountinfo").exists():
        return False
    resolved = str(path.resolve())
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount, _, details = line.partition(" - ")
        fields = mount.split()
        if len(fields) > 4 and fields[4] == resolved:
            fs, _, options = details.split()
            if fs != "tmpfs":
                return False
            swaps = Path("/proc/swaps")
            cgroup_swap = Path("/sys/fs/cgroup/memory.swap.max")
            return ("noswap" in options.split(",")
                    or (cgroup_swap.is_file() and cgroup_swap.read_text().strip() == "0")
                    or (swaps.is_file() and len(swaps.read_text().splitlines()) == 1))
    return False


class RasterSlide(openslide.ImageSlide):
    def __init__(self, image, mpp):
        super().__init__(image)
        self.mpp = mpp

    @property
    def properties(self):
        if self.mpp is None:
            return {}
        return {openslide.PROPERTY_NAME_MPP_X: str(self.mpp),
                openslide.PROPERTY_NAME_MPP_Y: str(self.mpp)}


@dataclass
class Upload:
    file: object
    slide: object
    record: dict
    size: int
    timer: Timer | None = None

    def __del__(self):
        self.slide.close()
        self.file.close()


class Uploads:
    def __init__(self, app, access):
        self.dir = Path(os.getenv("TITAN_UPLOAD_DIR", "/run/titan-uploads"))
        self.enabled = (os.getenv("TITAN_CONTAINER") == "1" and memory_mount(self.dir)
                        and (not access.host or os.getenv("TITAN_PUBLIC_UPLOADS") == "1"))
        self.max_bytes = int(os.getenv("TITAN_UPLOAD_LIMIT_MB", "512")) * 1024**2
        if access.host:
            self.max_bytes = min(self.max_bytes, 95 * 1024**2)
        self.ttl = 30 * 60
        self.lock = Lock()
        self.images = {}
        self.in_progress = 0
        self.access = access
        if self.enabled:
            app.secret_key = secrets.token_bytes(32)
            app.config.update(SESSION_COOKIE_SECURE=bool(access.host),
                              SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
            # Waitress uses TemporaryFile when incoming/outgoing data exceeds its RAM buffer.
            tempfile.tempdir = str(self.dir)

    def owner(self, create=False):
        token = session.get("upload_browser")
        if not token and create:
            token = session["upload_browser"] = secrets.token_urlsafe(24)
        if token and self.access.host:
            jwt = request.headers.get("Cf-Access-Jwt-Assertion", "")
            token += ":" + hashlib.sha256(jwt.encode()).hexdigest()
        return token

    def _remove(self, owner, sid):
        with self.lock:
            image = self.images.get(owner)
            if image and image.record["id"] == sid:
                self.images.pop(owner)
                if image.timer:
                    image.timer.cancel()
                return True
        return False

    def remove(self, sid):
        return self._remove(self.owner(), sid)

    def get(self, sid=None):
        if self.enabled:
            with self.lock:
                image = self.images.get(self.owner())
                if image and (sid is None or image.record["id"] == sid):
                    return image

    def add(self, stream, size, mpp):
        owner = self.owner(create=True)
        with self.lock:
            used = sum(image.size for image in self.images.values()) + self.in_progress
            if used + size > 2 * self.max_bytes:
                raise UploadFull("一時画像のメモリ枠が一杯です。画像を削除してから再試行してください。")
            self.in_progress += size
        file = None
        slide = None
        try:
            file = tempfile.TemporaryFile(dir=self.dir)
            shutil.copyfileobj(stream, file, length=1024**2)
            if file.tell() != size:
                raise ValueError("アップロードが途中で終了しました。")
            file.flush()
            path = f"/proc/self/fd/{file.fileno()}"
            try:
                slide = openslide.OpenSlide(path)
                if mpp is not None:
                    raise ValueError("WSIの画素サイズには画像メタデータを使用してください。")
            except openslide.OpenSlideUnsupportedFormatError:
                file.seek(0)
                with Image.open(file, formats=["PNG", "JPEG", "TIFF"]) as source:
                    if source.width * source.height > 25_000_000:
                        raise ValueError("このサイズの画像にはピラミッド型のWSIを使用してください。")
                    slide = RasterSlide(source.convert("RGB"), mpp)
            sid = 2**48 + secrets.randbits(48)
            rec = dict(id=sid, key="temporary", name="一時画像", label="",
                       cohort="一時アップロード", uploaded=True, has_image=True, has_h5=False,
                       has_report=False, h5=None, n_patches=None)
            image = Upload(file, slide, rec, size)
            file = slide = None
            image.timer = Timer(self.ttl, self._remove, args=(owner, sid))
            image.timer.daemon = True
            with self.lock:
                existing = self.images.get(owner)
                if existing and existing.timer:
                    existing.timer.cancel()
                self.images[owner] = image
                self.in_progress -= size
                size = 0
            image.timer.start()
            return rec
        finally:
            with self.lock:
                self.in_progress -= size
            if slide is not None:
                slide.close()
            if file is not None:
                file.close()
