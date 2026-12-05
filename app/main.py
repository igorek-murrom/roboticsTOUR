import time

import cv2
import logging
from robot.vision import draw_camera_status, guess_color


def millis():
    return time.monotonic_ns() // 1_000_000


def main(robot):
    vision = robot.vision.copy()
    upside_down = vision.pop("upside_down")
    bottom_fraction = vision.pop("bottom_fraction")
    confirm_ms = 6_000    # Сколько ждём подтверждения после метки.
    distance_ratio = 2.0  # Дальномер со стороны поворота должен видеть более чем вдвое дальше.
    turn_ms = 3_000       # Сколько длится поворот.

    state = "straight"
    marker_seen_at = 0
    turn_started_at = None
    last_color = None

    # Как void loop() в Arduino. Esc, Q или пробел завершат цикл в окне X11.
    while not robot.stopped:
        frame = robot.read_frame()  # Один кадр для распознавания и окна.
        if frame is None:
            break

        if upside_down:
            frame = cv2.rotate(frame, cv2.ROTATE_180)
        height = frame.shape[0]
        bottom = frame[height - max(1, round(height * bottom_fraction)):]
        color, shares, mask = guess_color(bottom, **vision)
        fresh = robot.read_serial(fresh=True)
        if robot.stopped:
            break
        telemetry = robot.telemetry

        left_open = right_open = False
        if fresh is not None:
            _, d1, d2 = fresh  # D1 справа, D2 слева.
            if d1 > 0 and d2 > 0:
                left_open = d2 > d1 * distance_ratio
                right_open = d1 > d2 * distance_ratio

        now = millis()
        # Новую метку принимаем только на прямой. Старую ждём, пока она уйдёт из кадра.
        if state == "straight" and color != last_color:
            logging.info(color)
            last_color = color
            if color in ("green", "blue"):
                state = color
                marker_seen_at = now
                turn_started_at = None

        if state == "straight":
            robot.move(100, 100)
        elif state == "green":
            # Ждём левую развилку на 80, затем поворачиваем налево.
            if turn_started_at is None:
                if now - marker_seen_at >= confirm_ms:
                    state = "straight"
                    robot.move(100, 100)
                elif left_open:
                    logging.info("turn left")
                    turn_started_at = now
                    robot.move(45, 100)
                else:
                    robot.move(80, 80)
            elif now - turn_started_at < turn_ms:
                robot.move(45, 100)
            else:
                state = "straight"
                robot.move(100, 100)
        elif state == "blue":
            # Ждём правую развилку на 80, затем поворачиваем направо.
            if turn_started_at is None:
                if now - marker_seen_at >= confirm_ms:
                    state = "straight"
                    robot.move(100, 100)
                elif right_open:
                    logging.info("turn right")
                    turn_started_at = now
                    robot.move(100, 45)
                else:
                    robot.move(80, 80)
            elif now - turn_started_at < turn_ms:
                robot.move(100, 45)
            else:
                state = "straight"
                robot.move(100, 100)

        robot.send_serial()

        image = draw_camera_status(bottom, color, shares, telemetry=telemetry,
                                   powers=robot.sent_powers, mask=mask if robot.show_mask else None)
        robot.show_frame(image)  # Здесь явно передаём готовый кадр в окно.

    robot.stop_motors()
    robot.send_serial()


if __name__ == "__main__":
    from robot.runner import run

    run(main)
