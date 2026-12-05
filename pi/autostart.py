import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(os.environ.get("ROBOT_ROOT", Path.home() / "robot"))
CONFIG = ROOT / "config"
FLAGS = CONFIG / "autostart.json"
LAUNCHER = CONFIG / "autostart.py"


def saved_flags():
    if not FLAGS.exists():
        return []
    flags = json.loads(FLAGS.read_text(encoding="utf-8"))
    if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
        raise ValueError(f"{FLAGS} must contain a list of command-line arguments")
    return flags


def validate_flags(app, flags):
    sys.path.insert(0, str(app))
    from robot.runner import argument_parser

    args = argument_parser(add_help=False).parse_args(["--task", *flags])
    if args.no_serial:
        raise ValueError("Autostart requires Serial for the Mega start button")
    return args


def store_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(source.read_bytes())
            file.flush()
            os.fsync(file.fileno())
            temporary.chmod(0o644)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def configure(flags):
    app = (ROOT / "current" / "app").resolve(strict=True)
    args = validate_flags(app, flags)
    from robot.files import write_json
    from robot.runner import camera_settings, load_settings

    os.chdir(app)
    settings, *_ = load_settings(args)
    camera_settings(settings, args)

    unit_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"
    source = Path(__file__).resolve()
    store_file(source, LAUNCHER)
    store_file(source.with_name("robot.service"), unit_dir / "robot.service")
    write_json(FLAGS, flags)

    subprocess.run(["loginctl", "--no-ask-password", "enable-linger"], check=True)
    systemctl = ["systemctl", "--user"]
    subprocess.run([*systemctl, "daemon-reload"], check=True)
    subprocess.run([*systemctl, "enable", "robot.service"], check=True)
    subprocess.run([*systemctl, "restart", "--no-block", "robot.service"], check=True)
    print(f"Autostart: {shlex.join(['--task', *flags])}")


def run():
    with (ROOT / ".debug.lock").open("a") as manual, (ROOT / ".run.lock").open("a") as running:
        # A panel session holds the exclusive debug lock through the whole run.
        fcntl.flock(manual, fcntl.LOCK_SH)
        fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(manual, fcntl.LOCK_UN)

        app = (ROOT / "current" / "app").resolve(strict=True)
        flags = saved_flags()
        validate_flags(app, flags)
        os.chdir(app)
        os.environ["ROBOT_ROOT"] = str(ROOT)
        os.environ["ROBOT_AUTOSTART"] = "1"
        os.environ["PYTHONUNBUFFERED"] = "1"
        os.environ.pop("DISPLAY", None)
        python = ROOT / ".venv" / "bin" / "python3"
        if not os.access(python, os.X_OK):
            python = sys.executable
        os.set_inheritable(running.fileno(), True)
        print(f"Robot autostart | {app.parent.name} | {shlex.join(['--task', *flags])}", flush=True)
        os.execv(python, [str(python), "-m", "robot.runner", "--task", *flags])


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["run"]:
            run()
        elif sys.argv[1:] in ([], ["show"]):
            print(shlex.join(["--task", *saved_flags()]))
        elif sys.argv[1] == "set":
            configure([flag for flag in sys.argv[2:] if flag != "--task"])
        else:
            raise ValueError("Usage: autostart.py show | set [FLAGS...]")
    except (ImportError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Autostart: {error}")
