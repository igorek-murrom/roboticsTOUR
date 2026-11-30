import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
import tomllib

DEFAULT_CONFIG = Path("config/pins.toml")

# Physical header numbers run left-to-right, top-to-bottom for these pairs.
HEADER = (
    ("3V3", "5V"), ("GPIO2", "5V"), ("GPIO3", "GND"), ("GPIO4", "GPIO14"),
    ("GND", "GPIO15"), ("GPIO17", "GPIO18"), ("GPIO27", "GND"), ("GPIO22", "GPIO23"),
    ("3V3", "GPIO24"), ("GPIO10", "GND"), ("GPIO9", "GPIO25"), ("GPIO11", "GPIO8"),
    ("GND", "GPIO7"), ("ID_SD", "ID_SC"), ("GPIO5", "GND"), ("GPIO6", "GPIO12"),
    ("GPIO13", "GND"), ("GPIO19", "GPIO16"), ("GPIO26", "GPIO20"), ("GND", "GPIO21"),
)
PHYSICAL = {
    int(label[4:]): number
    for number, label in enumerate((pin for pair in HEADER for pin in pair), start=1)
    if label.startswith("GPIO")
}


@dataclass(frozen=True)
class Pin:
    bcm: int
    mode: str
    pull: str
    active_high: bool
    debounce_ms: int

    @classmethod
    def parse(cls, name, entry):
        if not isinstance(entry, dict):
            raise ValueError(f"{name}: expected a pin table")
        bcm = entry.get("bcm")
        if type(bcm) is not int or bcm not in PHYSICAL:
            raise ValueError(f"{name}: select a BCM GPIO from 2 to 27")
        mode = entry.get("mode", "pin")
        if mode not in ("pin", "button", "input", "led", "output"):
            raise ValueError(f"{name}: mode must be pin, button, input, led or output")

        fields = {"bcm", "mode"}
        pull = entry.get("pull", "up")
        active_high = entry.get("active_high", True)
        debounce_ms = entry.get("debounce_ms", 50 if mode == "button" else 0)
        if mode in ("button", "input"):
            fields.update(("pull", "debounce_ms"))
            if pull not in ("up", "down", "external"):
                raise ValueError(f"{name}: pull must be up, down or external")
            if type(debounce_ms) is not int or not 0 <= debounce_ms <= 1000:
                raise ValueError(f"{name}: debounce_ms must be an integer from 0 to 1000")
            if pull == "external":
                fields.add("active_high")
                if "active_high" not in entry:
                    raise ValueError(f"{name}: external pull requires active_high")
        elif mode in ("led", "output"):
            fields.add("active_high")

        if type(active_high) is not bool:
            raise ValueError(f"{name}: active_high must be true or false")
        unexpected = entry.keys() - fields
        if unexpected:
            raise ValueError(f"{name}: unexpected fields {', '.join(sorted(unexpected))}")
        return cls(bcm, mode, pull, active_high, debounce_ms)


class Pins:
    """Translate application names to BCM numbers and GPIO Zero devices."""

    def __init__(self, pins):
        self.pins = pins

    @classmethod
    def load(cls, path=DEFAULT_CONFIG):
        with Path(path).open("rb") as file:
            data = tomllib.load(file)
        entries = data.get("pins")
        if not isinstance(entries, dict):
            raise ValueError("Expected named pin tables, for example [pins.start]")

        pins = {}
        used = {}
        for name, entry in entries.items():
            pin = Pin.parse(name, entry)
            if pin.bcm in used:
                raise ValueError(f"{name}: BCM {pin.bcm} already assigned to {used[pin.bcm]}")
            pins[name] = pin
            used[pin.bcm] = name
        return cls(pins)

    def spec(self, name, *modes):
        try:
            pin = self.pins[name]
        except KeyError:
            raise ValueError(f"Unknown pin name: {name}") from None
        if modes and pin.mode not in modes:
            raise ValueError(f"{name}: requires mode {' or '.join(modes)}, found {pin.mode}")
        return pin

    def bcm(self, name):
        return self.spec(name).bcm

    def button(self, name):
        return self._input(self.spec(name, "button"), "Button")

    def input(self, name):
        return self._input(self.spec(name, "input"), "DigitalInputDevice")

    def _input(self, pin, device):
        pull_up = {"up": True, "down": False, "external": None}[pin.pull]
        return open_device(
            device,
            pin.bcm,
            pull_up=pull_up,
            active_state=pin.active_high if pull_up is None else None,
            bounce_time=pin.debounce_ms / 1000 or None,
        )

    @contextmanager
    def output(self, name):
        pin = self.spec(name, "output", "led")
        device = "LED" if pin.mode == "led" else "DigitalOutputDevice"
        with open_device(device, pin.bcm, active_high=pin.active_high, initial_value=False) as line:
            try:
                yield line
            finally:
                line.off()


def open_device(device, bcm, **options):
    try:
        import gpiozero
        from gpiozero.exc import GPIOZeroError
    except ImportError as error:
        raise RuntimeError("GPIO Zero unavailable. Install it with ./robotctl setup.") from error
    try:
        return getattr(gpiozero, device)(bcm, **options)
    except GPIOZeroError as error:
        raise RuntimeError(f"Cannot open BCM GPIO {bcm}: {error}") from error


def show_header(pins):
    names = {f"GPIO{pin.bcm}": name for name, pin in pins.pins.items()}
    for left, (odd, even) in enumerate(HEADER, start=1):
        left_pin = 2 * left - 1
        left_label = f"{odd} ({names[odd]})" if odd in names else odd
        right_label = f"{even} ({names[even]})" if even in names else even
        print(f"{left_label:>23} [{left_pin:2}] [{left_pin + 1:2}] {right_label}")


def watch_input(pins, name, seconds, stop):
    pin = pins.spec(name, "button", "input")
    deadline = monotonic() + seconds
    opener = pins.button if pin.mode == "button" else pins.input
    with opener(name) as device:
        print(f"{name}: BCM {pin.bcm}, header pin {PHYSICAL[pin.bcm]}", flush=True)
        previous = None
        while not stop.is_set() and monotonic() < deadline:
            active = device.is_active
            if active != previous:
                print("active" if active else "inactive", flush=True)
                previous = active
            stop.wait(0.02)


def blink_led(pins, name, stop):
    pin = pins.spec(name, "led")
    print(f"{name}: three LED pulses on BCM {pin.bcm}, header pin {PHYSICAL[pin.bcm]}", flush=True)
    with pins.output(name) as led:
        for _ in range(3):
            if stop.is_set():
                break
            led.on()
            stop.wait(0.2)
            led.off()
            stop.wait(0.2)


def main():
    from .lifecycle import stop_event

    parser = argparse.ArgumentParser(description="Pi Zero GPIO map and bench checks")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, description in (
        ("pinout", "show the physical header"), ("check", "validate named pin assignments"),
        ("watch", "watch one named button or input"), ("blink", "pulse one named LED"),
    ):
        command = commands.add_parser(action, help=description)
        command.add_argument("--config", type=Path, help="Defaults to config/pins.toml")
        if action in ("watch", "blink"):
            command.add_argument("name")
        if action == "watch":
            command.add_argument("--seconds", type=int, default=10, choices=range(1, 61),
                                 metavar="1..60")
    args = parser.parse_args()
    try:
        if args.action == "pinout" and args.config is None and not DEFAULT_CONFIG.exists():
            pins = Pins({})
        else:
            pins = Pins.load(args.config or DEFAULT_CONFIG)
        if args.action == "pinout":
            show_header(pins)
        elif args.action == "check":
            print(f"Config OK: {len(pins.pins)} named pins")
            for name, pin in sorted(pins.pins.items()):
                print(f"{name}: BCM {pin.bcm}, header pin {PHYSICAL[pin.bcm]}, {pin.mode}")
        elif args.action == "watch":
            watch_input(pins, args.name, args.seconds, stop_event())
        else:
            blink_led(pins, args.name, stop_event())
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"GPIO: {error}\n")


if __name__ == "__main__":
    main()
