"""Geometry, lighting, and lens effects for the two simulated phone-photo presets."""
from __future__ import annotations

import math


def _frame_quad(quad, rng, np):
    """Crop two adjacent sides with a uniform scale that preserves the camera roll."""
    limits = []
    for _ in range(2):
        near, far = rng.uniform(0.012, 0.027), rng.uniform(0.006, 0.019)
        limits.append((near, far, rng.random() < 0.5))
    low, high = quad.min(axis=0), quad.max(axis=0)
    scale = min(1, min((1.085 - far) / float(high[i] - low[i])
                       for i, (_, far, _) in enumerate(limits)))
    shifts = []
    for i, (near, far, crop_start) in enumerate(limits):
        if crop_start:
            shifts.append(min(-near - scale * low[i], 1 - far - scale * high[i]))
        else:
            shifts.append(max(far - scale * low[i], 1 + near - scale * high[i]))
    shift = np.float32(shifts)
    return quad * scale + shift


def _keep_ink_in_frame(quad, size, ink_box, rise, cv2, np):
    if not ink_box:
        return quad
    w, h = size
    pixels = np.float32([w - 1, h - 1])
    source = np.float32([(0, 0), (w - 1, 0), (w - 1, h - 1), (0, h - 1)])
    target = quad * pixels
    transform = cv2.getPerspectiveTransform(source, target)
    left, top, right, bottom = ink_box
    # Reserve the maximum plausible arch shift around the actual ink rectangle.
    dx = w * 0.021
    bounds = np.float32([[(max(0, left - dx), max(0, top - rise)),
                         (min(w - 1, right + dx), max(0, top - rise)),
                         (min(w - 1, right + dx), min(h - 1, bottom)),
                         (max(0, left - dx), min(h - 1, bottom))]])
    mapped = cv2.perspectiveTransform(bounds, transform)[0]
    low, high = mapped.min(axis=0), mapped.max(axis=0)
    margin = pixels * 0.004
    if np.all(low >= margin) and np.all(high <= pixels - margin):
        return quad
    center = (low + high) / 2
    scale = min(1, float(((pixels - 2 * margin) / np.maximum(high - low, 1)).min()))
    low, high = (low - center) * scale + center, (high - center) * scale + center
    shift = np.maximum(margin - low, 0) - np.maximum(high - pixels + margin, 0)
    return ((target - center) * scale + center + shift) / pixels


def photo_camera(size, ink_box, rng, cv2, np):
    w, h = size
    taper = rng.uniform(0.03, 0.06)
    narrow_top = rng.random() < 0.55
    if narrow_top:
        quad = [(taper, 0), (1 - taper, 0), (1, 1), (0, 1)]
    else:
        quad = [(0, taper), (1, 0), (1, 1), (0, 1 - taper)]
    rotation = rng.uniform(1.8, 3.8) * rng.choice((-1, 1))
    radians = math.radians(rotation)
    c, s = math.cos(radians), math.sin(radians)
    pixels = np.float32([w - 1, h - 1])
    # Rotate in pixel space. Rotating in normalized space distorts the angle on A4.
    spin = np.float32([[c, s], [-s, c]])
    rotated = (np.float32(quad) - 0.5) * pixels @ spin / pixels + 0.5
    target = _frame_quad(rotated, rng, np)
    rise = min(h * rng.uniform(0.014, 0.020), w * 0.027)
    target = _keep_ink_in_frame(target, size, ink_box, rise, cv2, np)

    light_x = rng.choice((rng.uniform(0.03, 0.27), rng.uniform(0.73, 0.97)))
    light_y = rng.uniform(-0.18, 0.06)
    angle = math.degrees(math.atan2(0.5 - light_y, 0.5 - light_x))
    low, high = target.min(axis=0), target.max(axis=0)
    edges = [name for name, clipped in (
        ("left", low[0] < 0), ("top", low[1] < 0), ("right", high[0] > 1), ("bottom", high[1] > 1)
    ) if clipped]
    return {
        "version": 2, "corners": [[round(float(x), 6), round(float(y), 6)] for x, y in target],
        "rotation_deg": rotation,
        "perspective": "top_narrow" if narrow_top else "left_narrow",
        "perspective_offset": taper, "clipped_edges": edges,
        "light": [light_x, light_y], "light_angle_deg": round(angle, 4),
        "curl_px": rise, "arch_angle_rad": rng.uniform(0.32, 0.54),
        "desk": rng.choice(("wood", "dark_gray")),
    }


def prepare_paper(image, lighting, rng, np):
    """Apply paper white balance and shallow folds to reflectance before laying down ink."""
    h, w = image.shape[:2]
    sample = image[::max(1, h // 64), ::max(1, w // 64)]
    base = np.asarray(np.percentile(sample, 88, axis=(0, 1)), dtype=np.float32)
    target = np.float32([246, 244, 242] if lighting == "natural" else [240, 244, 248])
    image *= np.clip(target / np.maximum(base, 1), 0.84, 1.16)

    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    shade = np.zeros((h, w), dtype=np.float32)
    for _ in range(rng.randint(1, 2)):
        slope = rng.uniform(0.19, 0.62) * rng.choice((-1, 1))
        distance = (y - (rng.uniform(0.25, 0.75) + slope * (x - 0.5))) / rng.uniform(0.011, 0.023)
        ridge = np.exp(-((distance - 0.6) ** 2)) - 0.88 * np.exp(-((distance + 0.7) ** 2))
        envelope = np.exp(-((x - rng.uniform(0.24, 0.76)) / rng.uniform(0.31, 0.54)) ** 2)
        shade += ridge * envelope * rng.uniform(0.014, 0.028)
    np.clip(shade, -0.03, 0.03, out=shade)
    image *= 1 + shade[:, :, None]


def arch_paper(image, camera, cv2, np):
    h, w = image.shape[:2]
    u = np.linspace(0, 1, w, dtype=np.float32)
    theta = camera["arch_angle_rad"]
    # The inverse cylindrical projection accounts for horizontal foreshortening.
    source_x = (1 + np.arcsin((2 * u - 1) * math.sin(theta)) / theta) * (w - 1) / 2
    lift = (1 - np.cos(math.tau * u)) * (camera["curl_px"] / 2)
    map_x, map_y = np.meshgrid(source_x, np.arange(h, dtype=np.float32))
    map_y += lift
    return cv2.remap(image, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _desk_scene(image, camera, transform, rng, cv2, np):
    h, w = image.shape[:2]
    mask = cv2.warpPerspective(np.full((h, w), 255, dtype=np.uint8), transform, (w, h))
    coverage = mask.astype(np.float32) / 255
    outside = 1 - coverage
    scale = min(w, h) / 2480
    angle = math.radians(camera["light_angle_deg"])
    for distance, blur, opacity in ((7, 3.5, 0.46), (25, 15, 0.30)):
        shift = distance * scale
        offset = np.float32([[1, 0, math.cos(angle) * shift], [0, 1, math.sin(angle) * shift]])
        cast = cv2.warpAffine(coverage, offset, (w, h), borderMode=cv2.BORDER_REPLICATE)
        cast = cv2.GaussianBlur(cast, (0, 0), max(0.6, blur * scale))
        outside *= 1 - cast * opacity

    if camera["desk"] == "wood":
        y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
        axis = y + rng.uniform(-0.21, 0.21) * x
        phase = rng.uniform(0, math.tau)
        grain = 6 * np.sin(axis * 168 + 3 * np.sin(2 * x + phase))
        grain += 2.6 * np.sin(axis * 520 + 2 * np.sin(x * 13 + phase))
        base = (54, 68, 87)
    else:
        grain = 0
        value = rng.randint(53, 72)
        base = (value + 3, value, value - 2)
    for channel, value in enumerate(base):
        image[:, :, channel] *= coverage
        image[:, :, channel] += (value + grain) * outside


def _phone_shadow(size, rng, cv2, np):
    w, h = size
    top = round(h * 0.40)
    shade = np.zeros((h - top, w), dtype=np.float32)
    side = rng.choice((-1, 1))
    cx = w * (0.5 + side * rng.uniform(0.14, 0.24))
    cy = h * rng.uniform(0.70, 0.77) - top
    half_w, half_h = w * rng.uniform(0.099, 0.124), h * rng.uniform(0.105, 0.135)
    turn = math.radians(side * rng.uniform(14, 27))
    c, s = math.cos(turn), math.sin(turn)

    def rotate(points):
        return np.int32([(round(cx + c * x - s * y), round(cy + s * x + c * y))
                         for x, y in points])

    radius = min(half_w, half_h) * 0.22
    corners = [(half_w - radius, half_h - radius), (-half_w + radius, half_h - radius),
               (-half_w + radius, -half_h + radius), (half_w - radius, -half_h + radius)]
    rounded = [(x + radius * math.cos(a), y + radius * math.sin(a))
               for k, (x, y) in enumerate(corners)
               for a in np.linspace(k * math.pi / 2, (k + 1) * math.pi / 2, 7)]
    cv2.fillConvexPoly(shade, rotate(rounded), 1.0)
    grip = rotate([(side * half_w * 0.43, half_h * 0.69)])[0]
    grip_x, grip_y = int(grip[0]), int(grip[1])
    cv2.ellipse(shade, (grip_x, grip_y),
                (max(1, round(w * 0.11)), max(1, round(h * 0.073))),
                math.degrees(turn), 0, 360, 1.0, -1)
    end_x, end_y = grip_x + side * w * rng.uniform(0.055, 0.15), h * 1.08 - top
    arm = np.int32([(grip_x - 0.078 * w, grip_y), (grip_x + 0.078 * w, grip_y),
                    (end_x + 0.13 * w, end_y), (end_x - 0.13 * w, end_y)])
    cv2.fillConvexPoly(shade, arm, 1.0)
    sigma = max(3, min(55, min(w, h) * 0.021))
    return top, cv2.GaussianBlur(shade, (251, 251), sigma, borderType=cv2.BORDER_REPLICATE)


def _lens_dof(image, cv2, np):
    h, w = image.shape[:2]
    x = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    radius = np.sqrt((x ** 2 + y ** 2) * 0.5)
    fade = np.clip((radius - 0.65) / 0.35, 0, 1)
    fade = 0.88 * fade ** 2 * (3 - 2 * fade)
    blur = cv2.GaussianBlur(image, (0, 0), 0.8)
    for channel in range(3):
        image[:, :, channel] += (blur[:, :, channel] - image[:, :, channel]) * fade


def finish_photo(image, camera, transform, lighting, rng, noise_rng, cv2, np):
    """Light the complete camera frame and produce the final raster that previews crop."""
    h, w = image.shape[:2]
    _desk_scene(image, camera, transform, rng, cv2, np)
    natural = lighting == "natural"
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    light_x, light_y = camera["light"]
    distance = np.sqrt((x - light_x) ** 2 + (y - light_y) ** 2)
    strength = rng.uniform(0.046, 0.078) if natural else rng.uniform(0.13, 0.19)
    light = 1 - strength * (distance / distance.max()) ** 1.45
    image *= light[:, :, None]

    top, shadow = _phone_shadow((w, h), rng, cv2, np)
    transmittance = rng.uniform(0.72, 0.80)
    for channel, strength in enumerate((0.93, 1, 1.07)):
        image[top:, :, channel] *= 1 - shadow * ((1 - transmittance) * strength)
    camera["shadow_transmittance"] = transmittance

    _lens_dof(image, cv2, np)
    dark = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) < 170
    luma = noise_rng.standard_normal((h, w), dtype=np.float32) * 1.35
    luma[dark] *= 1.45
    image += luma[:, :, None]
    chroma = noise_rng.standard_normal((h, w), dtype=np.float32) * 0.38
    image[:, :, 0] += chroma
    image[:, :, 2] -= chroma
    camera["jpeg_quality"] = rng.randint(87, 93)
    np.clip(image, 0, 255, out=image)
    ok, jpeg = cv2.imencode(".jpg", image.astype(np.uint8),
                            [int(cv2.IMWRITE_JPEG_QUALITY), camera["jpeg_quality"]])
    decoded = cv2.imdecode(jpeg, cv2.IMREAD_COLOR) if ok else None
    if decoded is None:
        raise ValueError("实拍模式 JPEG 内存编码或解码失败")
    return decoded
