"""Compose paper and ink, then apply the selected camera or scan pipeline."""
from __future__ import annotations

import math
import random

from PIL import Image, ImageChops

if __package__:
    from . import photo_capture
    from .handwriting_layout import draw_ink
else:
    import photo_capture
    from handwriting_layout import draw_ink


def require_opencv() -> None:
    # Import on demand so the legacy path and typography-only options work as before.
    import cv2  # noqa: F401
    import numpy  # noqa: F401


def _ink_color(fill):
    if fill is None:
        return (20, 25, 35)  # blue-black, expressed in RGB at the Pillow boundary
    if isinstance(fill, int):
        return (fill, fill, fill)
    return tuple(fill[:3])


def _uint8(values, np):
    np.clip(values, 0, 255, out=values)
    return values.astype(np.uint8)


def _multiply(paper, alpha, color_bgr, np):
    # Compute channel by channel to keep the largest temporary buffer at one plane.
    ink = np.asarray(color_bgr, dtype=np.float32) / 255.0
    for channel in range(3):
        paper[:, :, channel] *= 1 - alpha + alpha * ink[channel]


def _ink_density(mask, rng, cv2, np):
    alpha = mask.astype(np.float32) / 255.0
    grain = rng.standard_normal(mask.shape, dtype=np.float32)
    grain = cv2.GaussianBlur(grain, (3, 3), 0.65)
    alpha *= 1 - np.clip((grain - 0.14) * 0.24, 0, 0.15)
    del grain
    eroded = cv2.erode(mask, np.ones((3, 3), dtype=np.uint8))
    y, x = np.nonzero((mask > 195) & (eroded < 130))
    count = round(x.size * 0.005)
    if count:
        picks = rng.choice(x.size, count, replace=False)
        dots = np.zeros_like(mask)
        dots[y[picks], x[picks]] = 255
        pools = cv2.GaussianBlur(dots, (5, 5), 0.72).astype(np.float32)
        alpha += pools * (0.54 / 255.0)
    np.clip(alpha, 0, 1, out=alpha)
    return alpha * 0.92


def _backside(source, size, rng, cv2, np):
    mirror = source.resize(size, Image.Resampling.BILINEAR).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    ghost = Image.new("L", size)
    shift = max(1, size[1] // 100)
    ghost.paste(mirror, (0, rng.randint(-shift, shift)))
    opacity = rng.uniform(0.04, 0.06)
    blurred = cv2.GaussianBlur(np.asarray(ghost), (5, 5), 0)
    return blurred.astype(np.float32) * (opacity / 255), opacity


def _gutter(image, side, cv2, np):
    h, w = image.shape[:2]
    edge = max(1, round(w * 0.06))
    x = np.arange(edge, dtype=np.float32)
    distance = x if side == "left" else edge - 1 - x
    fade = 1 - distance / max(1, edge - 1)
    offset = 0.48 * distance * fade ** 2
    source_x = x + offset if side == "left" else x - offset
    map_x, map_y = np.meshgrid(source_x, np.arange(h, dtype=np.float32))
    strip = image[:, :edge] if side == "left" else image[:, -edge:]
    bend = cv2.remap(strip, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    strip[:] = bend * (1 - 0.25 * fade[None, :, None] ** 2.65)


def _curvature(image, gamma, cv2, np):
    h, w = image.shape[:2]
    map_x, map_y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    map_y += gamma * np.sin(math.pi * np.arange(w, dtype=np.float32) / w)
    return cv2.remap(image, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _scanner_camera(rng):
    low, high = 0.015, 0.035
    quad = [(rng.uniform(low, high), rng.uniform(low, high)),
            (1 - rng.uniform(low, high), rng.uniform(low, high)),
            (1 - rng.uniform(low, high), 1 - rng.uniform(low, high)),
            (rng.uniform(low, high), 1 - rng.uniform(low, high))]
    left = rng.random() < 0.5
    light_x = rng.uniform(0.03, 0.28) if left else rng.uniform(0.72, 0.97)
    light_y = rng.uniform(-0.18, 0.10)
    angle = math.degrees(math.atan2(0.5 - light_y, 0.5 - light_x))
    return {"corners": [[round(x, 6), round(y, 6)] for x, y in quad],
            "light": [light_x, light_y], "light_angle_deg": round(angle, 4),
            "curl_px": rng.uniform(4.0, 12.0)}


def _perspective(image, camera, cv2, np):
    h, w = image.shape[:2]
    source = np.float32([(0, 0), (w - 1, 0), (w - 1, h - 1), (0, h - 1)])
    target = np.asarray(camera["corners"], dtype=np.float32) * np.float32([w - 1, h - 1])
    transform = cv2.getPerspectiveTransform(source, target)
    warped = cv2.warpPerspective(image, transform, (w, h), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_REPLICATE)
    return warped, transform


def _light_field(shape, light, strength, np):
    h, w = shape
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    distance = np.sqrt((x - light[0]) ** 2 + (y - light[1]) ** 2)
    return 1 - strength * distance / max(float(distance.max()), 0.01)


def _cam_scanner(image, camera, cv2, np):
    h, w = image.shape[:2]
    # Rectify the capture without leaving a black border or changing the output size.
    bx, by = int(w * 0.04), int(h * 0.04)
    if bx or by:
        image = cv2.resize(image[by:h - by, bx:w - bx], (w, h), interpolation=cv2.INTER_LINEAR)
    light = _light_field((h, w), camera["light"], 0.045, np)
    image *= light[:, :, None]
    sample = image[h // 5:4 * h // 5:12, w // 5:4 * w // 5:12]
    if sample.size:
        white = np.asarray(np.percentile(sample, 92, axis=(0, 1)), dtype=np.float32)
        image *= np.clip(248 / np.maximum(white, 1), 0.90, 1.36)
    x = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    corners = 1 - 0.037 * (x ** 4) * (y ** 4)
    for channel in range(3):
        tone = np.clip((image[:, :, channel] - 8) / 238, 0, 1)
        image[:, :, channel] = (0.28 * tone + 0.72 * tone ** 2 * (3 - 2 * tone)) * 255 * corners
    smooth = cv2.GaussianBlur(image, (3, 3), 0.82)
    return _uint8(cv2.addWeighted(image, 1.22, smooth, -0.22, 0), np)


def render_page(pair, *, font, fallbacks, geometry, effects):
    page, previous = pair
    mask, stats = draw_ink(page, font, fallbacks, geometry, effects)
    with Image.open(page.paper) as image:
        paper = image.convert("RGBA")
    if paper.getchannel("A").getextrema()[0] < 255:
        paper = Image.alpha_composite(Image.new("RGBA", page.size, "white"), paper)
    color = _ink_color(geometry["fill"])
    metadata = {
        "page_seed": page.seed, "baseline_phase": page.phase,
        "fatigue_start": page.fatigue_start, "fatigue_end": page.fatigue_end,
        **stats,
    }
    if not effects.needs_opencv:
        filter_image = Image.composite(Image.new("RGB", page.size, color),
                                       Image.new("RGB", page.size, "white"),
                                       mask.point(lambda value: round(value * 0.92)))
        return ImageChops.multiply(paper.convert("RGB"), filter_image), metadata

    import cv2
    import numpy as np

    rng = random.Random(page.seed ^ 0xD62EBA6B7CB95D65)
    noise_rng = np.random.default_rng(page.seed ^ 0x21CF985E8A8013A3)
    image = cv2.cvtColor(np.array(paper), cv2.COLOR_RGBA2BGR).astype(np.float32)
    if effects.capture_style == "dorm_photo":
        camera = photo_capture.photo_camera(page.size, mask.getbbox(), rng, cv2, np)
        photo_capture.prepare_paper(image, effects.photo_lighting, rng, np)
    if effects.enable_bleed_through:
        source = draw_ink(previous, font, fallbacks, geometry, effects)[0] if previous else mask
        ghost_rng = random.Random(page.seed ^ 0x85822D1E9C6B89F7)
        ghost, opacity = _backside(source, page.size, ghost_rng, cv2, np)
        _multiply(image, ghost, (136, 115, 106), np)
        metadata["bleed_opacity"] = opacity
        metadata["bleed_source"] = "previous_page" if previous else "mirrored_current_page"
        del ghost
    alpha = _ink_density(np.asarray(mask), noise_rng, cv2, np)
    _multiply(image, alpha, color[::-1], np)
    del alpha
    if effects.gutter_side != "none":
        _gutter(image, effects.gutter_side, cv2, np)
    if effects.capture_style == "plain":
        captured = _uint8(image, np)
    elif effects.capture_style == "dorm_photo":
        image = photo_capture.arch_paper(image, camera, cv2, np)
        image, transform = _perspective(image, camera, cv2, np)
        camera["lighting"] = effects.photo_lighting
        captured = photo_capture.finish_photo(
            image, camera, transform, effects.photo_lighting, rng, noise_rng, cv2, np)
        metadata["camera"] = camera
    else:
        camera = _scanner_camera(rng)
        image = _curvature(image, camera["curl_px"], cv2, np)
        image, _ = _perspective(image, camera, cv2, np)
        captured = _cam_scanner(image, camera, cv2, np)
        metadata["camera"] = camera
    return Image.fromarray(cv2.cvtColor(captured, cv2.COLOR_BGR2RGB)), metadata
