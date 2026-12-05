import cv2


DISTANCE_ERRORS = {
    -1: "-1 No data",
    -2: "-2 No mux",
    -3: "-3 No sensor",
    -4: "-4 Init fail",
    -5: "-5 Bus error",
    -6: "-6 Waiting",
    -7: "-7 Bad range",
    -8: "-8 Timeout",
    -9: "-9 Wrong ID",
    -10: "-10 Start fail",
}


def bottom_third(frame):
    """Turn the camera image upright and take its bottom third."""
    rotated = cv2.rotate(frame, cv2.ROTATE_180)
    height = rotated.shape[0]
    return rotated[2 * height // 3:, :]


def process_frame(frame):
    """Example pipeline. Return a BGR debug image from a BGR input frame."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 60, 160)
    return cv2.cvtColor(edges, cv2.COLOR_GRAY2BGR)


def color_mask(frame, lower, upper):
    """Mask a BGR frame with OpenCV HSV limits, supporting hue wrap for red."""
    return hsv_mask(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV), lower, upper)


def hsv_mask(hsv, lower, upper):
    low_h, low_s, low_v = lower
    high_h, high_s, high_v = upper
    if low_h <= high_h:
        return cv2.inRange(hsv, (low_h, low_s, low_v), (high_h, high_s, high_v))
    high_range = cv2.inRange(hsv, (low_h, low_s, low_v), (179, high_s, high_v))
    low_range = cv2.inRange(hsv, (0, low_s, low_v), (high_h, high_s, high_v))
    return cv2.bitwise_or(high_range, low_range)


def guess_color(region, *, hue, min_saturation, min_value, min_color_percent,
                blue_split_percent=25, blue_max_green_percent=5):
    """Classify the camera's color shares using the measured blue/green split."""
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    colors = ("orange", "red", "blue", "green")
    masks = {}
    for color in colors:
        low, high = hue[color]
        masks[color] = hsv_mask(hsv, (low, min_saturation, min_value), (high, 255, 255))

    outside_orange = cv2.bitwise_not(masks["orange"])
    for color in colors[1:]:
        masks[color] = cv2.bitwise_and(masks[color], outside_orange)

    height, width = region.shape[:2]
    pixel_count = height * width
    shares = {color: 100 * cv2.countNonZero(mask) / pixel_count for color, mask in masks.items()}
    blue, green = shares["blue"], shares["green"]
    if blue > max(blue_split_percent, min_color_percent) and green < blue_max_green_percent:
        return "blue", shares, masks["blue"]

    # On this camera a green marker also contributes to the blue HSV mask.
    if blue < blue_split_percent and green > 0:
        marker_mask = cv2.bitwise_or(masks["blue"], masks["green"])
        if 100 * cv2.countNonZero(marker_mask) / pixel_count > min_color_percent:
            return "green", shares, marker_mask

    color = max(shares, key=shares.get)
    if (color in ("blue", "green") or shares[color] <= min_color_percent
            or list(shares.values()).count(shares[color]) > 1):
        return "unknown", shares, masks[color]
    return color, shares, masks[color]


def draw_camera_status(frame, color, shares, *, telemetry=None, powers=None, mask=None):
    height = frame.shape[0]
    frame = cv2.copyMakeBorder(frame, 0, 62, 0, 0, cv2.BORDER_CONSTANT)
    scores = "  ".join(f"{name[0].upper()}{value:.1f}%" for name, value in shares.items())
    lines = [f"{color}   {scores}"]
    if powers is not None:
        distances = telemetry[1:] if telemetry is not None else (None, None)
        first, second = [DISTANCE_ERRORS.get(value, f"{value:g} mm") if value is not None else "--"
                         for value in distances]
        lines.append(f"D1 R {first}   D2 L {second}")
        left, right = powers
        lines.append(f"Motors L {left:+d}   R {right:+d}")

    for index, line in enumerate(lines):
        cv2.putText(frame, line, (5, height + 15 + 18 * index), cv2.FONT_HERSHEY_SIMPLEX,
                    0.43, (240, 240, 240), 1, cv2.LINE_AA)
    if mask is None:
        return frame
    mask = cv2.copyMakeBorder(mask, 0, 62, 0, 0, cv2.BORDER_CONSTANT)
    return cv2.hconcat((frame, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)))
