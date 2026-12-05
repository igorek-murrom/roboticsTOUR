from Xlib import XK, display, error

from .serial_link import STOPPED


KEYS = (
    ("Up", "w", "Cyrillic_tse"),
    ("Down", "s", "Cyrillic_yeru"),
    ("Left", "a", "Cyrillic_ef"),
    ("Right", "d", "Cyrillic_ve"),
    ("space",),
)


class X11Controls:
    """Read held keys through the same X11 server as the OpenCV window."""

    def __init__(self, title):
        self.title = title
        self.focus = None
        self.focused = False
        self.armed = False

    def __enter__(self):
        XK.load_keysym_group("cyrillic")
        try:
            self.display = display.Display()
        except error.DisplayError as failure:
            raise RuntimeError(f"Cannot connect X11 keyboard: {failure}") from failure
        self.root = self.display.screen().root
        self.keycodes = [
            {code for name in names
             for code, _ in self.display.keysym_to_keycodes(XK.string_to_keysym(name))}
            for names in KEYS
        ]
        return self

    def __exit__(self, *_error):
        self.display.close()

    def has_focus(self):
        window = self.display.get_input_focus().focus
        if window != self.focus:
            self.focused = False
            # HighGUI can give focus to a child of the named top-level window.
            parent = window
            while not isinstance(parent, int) and parent != self.root:
                if parent.get_wm_name() == self.title:
                    self.focused = True
                    break
                parent = parent.query_tree().parent
            self.focus = window
        return self.focused

    def powers(self, limit):
        try:
            if not self.has_focus():
                self.armed = False
                return STOPPED
            state = self.display.query_keymap()
        except error.BadWindow:
            self.focus = None
            self.armed = False
            return STOPPED
        except error.ConnectionClosedError as failure:
            raise RuntimeError(f"X11 keyboard disconnected: {failure}") from failure

        forward, backward, left, right, space = (
            any(state[code // 8] & (1 << (code % 8)) for code in codes)
            for codes in self.keycodes
        )
        if space:
            self.armed = False
        elif not (forward or backward or left or right):
            self.armed = True
        if not self.armed:
            return STOPPED

        throttle = forward - backward
        turn = right - left
        first = max(-1, min(1, throttle + turn))
        second = max(-1, min(1, throttle - turn))
        return first * limit, second * limit
