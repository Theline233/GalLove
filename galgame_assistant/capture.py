from __future__ import annotations

import os
import tempfile
from pathlib import Path

import mss
from PIL import Image

from .win32_utils import WindowInfo


def _save_grabbed(sct_img, save_path: str | Path, max_width: int = 1400) -> str:
    img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
    if img.width > max_width:
        ratio = max_width / float(img.width)
        new_height = max(1, int(img.height * ratio))
        img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path), format="PNG", optimize=True)
    return str(out_path)


def make_temp_capture_path() -> str:
    fd, path = tempfile.mkstemp(prefix="gallove_cap_", suffix=".png")
    os.close(fd)
    return path


def capture_rect(
    left: int,
    top: int,
    width: int,
    height: int,
    save_path: str | Path | None = None,
    max_width: int = 1400,
) -> str:
    """Capture a physical screen rectangle into a PNG file."""
    target_path = save_path or make_temp_capture_path()
    with mss.mss() as sct:
        virtual = sct.monitors[0]
        v_left = int(virtual["left"])
        v_top = int(virtual["top"])
        v_right = v_left + int(virtual["width"])
        v_bottom = v_top + int(virtual["height"])

        x1 = max(v_left, int(left))
        y1 = max(v_top, int(top))
        x2 = min(v_right, int(left + width))
        y2 = min(v_bottom, int(top + height))

        if x2 - x1 < 8 or y2 - y1 < 8:
            raise ValueError("截图区域过小，请重新框选。")

        monitor = {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}
        sct_img = sct.grab(monitor)
        return _save_grabbed(sct_img, target_path, max_width=max_width)


def capture_window(
    win_info: WindowInfo,
    save_path: str | Path | None = None,
    max_width: int = 1400,
) -> str:
    """Capture the given window's screen rectangle into a PNG file."""
    return capture_rect(
        left=win_info.left,
        top=win_info.top,
        width=win_info.width,
        height=win_info.height,
        save_path=save_path,
        max_width=max_width,
    )
