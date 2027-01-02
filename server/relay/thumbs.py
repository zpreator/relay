"""Small copies of collected photos, so a page of cards loads quickly. Made once, kept in MEDIA_DIR/thumbs."""
import os
import pathlib
import re
import threading

from PIL import Image, ImageOps

WIDTHS = (640, 1080)  # a photo in a grid, a photo on its own
PREFIX = "/media/Relay/social/"
NAME = re.compile(r"[0-9a-f]{2}/[0-9a-f]{64}\.(?:jpg|jpeg|png|webp)")
_slots = threading.Semaphore(3)  # decoding a 12-megapixel photo is heavy; don't do many at once


def thumb_url(url: str | None) -> str | None:
    """The address of a photo's small copies ("?w=" picks the size); None when it has none."""
    name = (url or "").removeprefix(PREFIX)
    return f"/api/thumb/{name}" if name != url and NAME.fullmatch(name) else None


def make(media_dir: pathlib.Path, name: str, width: int) -> pathlib.Path | None:
    """The file to serve: a WebP at most `width` wide, or the original if it can't be read as an image."""
    src = media_dir / "social" / name
    out = media_dir / "thumbs" / str(width) / f"{name}.webp"
    if out.exists():
        return out
    if not src.is_file():
        return None
    try:
        with _slots:
            if out.exists():
                return out
            with Image.open(src) as im:
                if getattr(im, "is_animated", False):
                    return src
                im.draft("RGB", (width, width))  # JPEG: decode at a reduced size, several times faster
                im = ImageOps.exif_transpose(im)
                im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
                im.thumbnail((width, width * 4))
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
                im.save(tmp, "WEBP", quality=80)
            tmp.replace(out)
        return out
    except (OSError, ValueError, Image.DecompressionBombError):
        return src
