import cv2


def process_frame(frame):
    """Example pipeline. Return a BGR debug image from a BGR input frame."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 60, 160)
    return cv2.cvtColor(edges, cv2.COLOR_GRAY2BGR)


def color_mask(frame, lower, upper):
    """Mask a BGR frame with OpenCV HSV limits, supporting hue wrap for red."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    low_h, low_s, low_v = lower
    high_h, high_s, high_v = upper
    if low_h <= high_h:
        return cv2.inRange(hsv, (low_h, low_s, low_v), (high_h, high_s, high_v))
    high_range = cv2.inRange(hsv, (low_h, low_s, low_v), (179, high_s, high_v))
    low_range = cv2.inRange(hsv, (0, low_s, low_v), (high_h, high_s, high_v))
    return cv2.bitwise_or(high_range, low_range)
