import json
import logging
from pathlib import Path

import cv2

from .vision import color_mask


def calibrate_frames(frames):
    window = "HSV calibration (Q/Esc: close, S: save thresholds)"
    path = Path("config/hsv.json")
    limits = (179, 255, 255)
    settings = {"lower": [0, 0, 0], "upper": list(limits)}
    if path.is_file():
        settings = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError(f"{path}: expected an object with lower and upper HSV limits")
        for bound in ("lower", "upper"):
            values = settings.get(bound)
            if not isinstance(values, list) or len(values) != 3 or any(
                type(value) is not int or not 0 <= value <= limit
                for value, limit in zip(values, limits)
            ):
                raise ValueError(f"{path}: invalid HSV {bound} limits")

    labels = {bound: [f"{channel} {bound}" for channel in "HSV"] for bound in ("lower", "upper")}

    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    try:
        for bound in ("lower", "upper"):
            for label, value, limit in zip(labels[bound], settings[bound], limits):
                cv2.createTrackbar(label, window, value, limit, lambda _: None)

        for frame in frames:
            for bound in ("lower", "upper"):
                settings[bound] = [cv2.getTrackbarPos(label, window) for label in labels[bound]]
            mask = color_mask(frame, settings["lower"], settings["upper"])
            cv2.imshow(window, cv2.hconcat((frame, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR))))
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("s"):
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
                temporary.replace(path)
                logging.info("Saved %s", path)
    finally:
        cv2.destroyAllWindows()
