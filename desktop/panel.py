#!/usr/bin/env python3
import os
import shlex
from dataclasses import dataclass
from datetime import datetime
from time import monotonic

try:
    import tkinter as tk
    from tkinter import messagebox, ttk

    from PIL import Image, ImageTk

    from transport import HOST_PATTERN, Command, Video, local_ports
except ImportError as error:
    raise SystemExit(f"Для панели нужны Python, Tk и Pillow на ноутбуке ({error}).") from error


BG = "#111926"
SURFACE = "#1a2738"
PAPER = "#0b121d"
TEXT = "#eef3fa"
MUTED = "#a9bbce"
MINT = "#65dfb5"
AMBER = "#ffca80"
RED = "#ff9c9c"


@dataclass
class Task:
    command: Command
    tab: str
    output: str = ""


class Panel:
    def __init__(self, root):
        self.root = root
        self.host = ""
        self.connected = False
        self.was_connected = False
        self.failure = ""
        self.state = {}
        self.next_probe = 0.0
        self.next_logs = 0.0
        self.tasks = {}
        self.retiring = []
        self.video = None
        self.app_video = None
        self.app_video_port = None
        self.video_started_at = 0.0
        self.image = None
        self.frame_at = 0.0
        self.frame_from_app = False
        self.close_at = None
        self.buttons = []

        root.title("Пульт Raspberry Pi")
        root.geometry("1080x735")
        root.minsize(890, 600)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.style()
        self.address = tk.StringVar(value=os.environ.get("ROBOT_HOST") or "robot-pi")
        self.pages = {}
        self.texts = {}
        self.build()
        self.connect()
        self.tick()

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("TkDefaultFont", 10), background=BG, foreground=TEXT)
        style.configure("TButton", padding=(10, 6), borderwidth=0, background="#30435a", foreground=TEXT)
        style.map("TButton", background=[("active", "#405875")], foreground=[("disabled", "#8190a4")])
        style.configure("Accent.TButton", background=MINT, foreground=PAPER)
        style.map("Accent.TButton", background=[("disabled", "#365450"), ("active", "#a0efcf")])
        style.configure("Title.TLabel", font=("TkDefaultFont", 21, "bold"))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("TEntry", fieldbackground=SURFACE, foreground=TEXT, insertcolor=TEXT, padding=4)
        style.configure("TCombobox", fieldbackground=SURFACE, foreground=TEXT, padding=3)
        style.map("TCombobox", fieldbackground=[("readonly", SURFACE)], foreground=[("readonly", TEXT)])
        style.configure("TNotebook", borderwidth=0, tabmargins=(0, 0, 0, 5))
        style.configure("TNotebook.Tab", padding=(15, 8), background=SURFACE)
        style.map("TNotebook.Tab", background=[("selected", "#385571")])

    def button(self, row, text, action, enabled=None, *, accent=False):
        button = ttk.Button(row, text=text, command=action, style="Accent.TButton" if accent else "TButton")
        button.pack(side="left", padx=(0, 6), pady=2)
        if enabled:
            self.buttons.append((button, enabled))
        return button

    def row(self, parent, *, top=0, bottom=0):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(top, bottom))
        return row

    def build(self):
        body = ttk.Frame(self.root, padding=(22, 16))
        body.pack(fill="both", expand=True)
        header = self.row(body, bottom=9)
        ttk.Label(header, text="Пульт Raspberry Pi", style="Title.TLabel").pack(side="left", padx=(0, 18))
        ttk.Label(header, text="SSH", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        entry = ttk.Entry(header, textvariable=self.address, width=23)
        entry.pack(side="left", padx=(0, 8))
        entry.bind("<Control-a>", self.select_address)
        entry.bind("<Control-A>", self.select_address)
        entry.bind("<Return>", lambda _event: self.connect())
        self.button(header, "Подключить", self.connect)
        self.link_label = tk.Label(header, background=SURFACE, foreground=MUTED, padx=10, pady=5)
        self.link_label.pack(side="right")

        self.status_label = ttk.Label(body, style="Muted.TLabel")
        self.status_label.pack(fill="x", pady=(0, 8))
        controls = self.row(body, bottom=12)
        self.button(controls, "Загрузить код", lambda: self.operation("deploy", timeout=240), self.can_operate, accent=True)
        self.button(controls, "Откатить", lambda: self.operation("rollback"), self.has_release_and_idle)
        self.button(controls, "Диагностика", lambda: self.operation("doctor", timeout=30), self.can_operate)
        ttk.Label(controls, text="Сервис", style="Muted.TLabel").pack(side="left", padx=(14, 8))
        self.button(controls, "Запуск", lambda: self.control("start"), self.can_start_service)
        self.button(controls, "Перезапуск", lambda: self.control("restart"), self.can_restart_service)
        self.button(controls, "Стоп", lambda: self.control("stop"), self.can_stop_service)

        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill="both", expand=True)
        for key, name in (("camera", "Камера"), ("console", "Консоль"), ("logs", "Логи сервиса"),
                          ("ops", "Операции"), ("gpio", "GPIO")):
            page = ttk.Frame(self.tabs, padding=8)
            self.tabs.add(page, text=name)
            self.pages[key] = page
        self.build_camera(self.pages["camera"])
        self.build_console(self.pages["console"])
        self.build_gpio(self.pages["gpio"])
        for key in ("console", "logs", "ops", "gpio"):
            self.build_text(self.pages[key], key)

    def build_text(self, parent, key):
        actions = self.row(parent, bottom=6)
        self.button(actions, "Очистить экран", lambda: self.clear_output(key))
        self.button(actions, "Копировать", lambda: self.copy_output(key))
        self.button(actions, "К концу", lambda: self.texts[key].see("end"))
        if key == "logs":
            self.button(actions, "Очистить файл на Pi", self.clear_service_log, self.can_clear_service_log)
        region = ttk.Frame(parent)
        region.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(region)
        scroll.pack(side="right", fill="y")
        text = tk.Text(region, wrap="word", borderwidth=0, highlightthickness=0, padx=12, pady=10,
                       bg=PAPER, fg=TEXT, selectbackground="#385571", font="TkFixedFont",
                       yscrollcommand=scroll.set, state="disabled")
        text.pack(fill="both", expand=True)
        scroll.configure(command=text.yview)
        text.tag_configure("run-divider", foreground=MINT)
        text.bind("<Control-l>", lambda _event: self.clear_output(key))
        self.texts[key] = text

    def build_console(self, page):
        row = self.row(page, bottom=7)
        ttk.Label(row, text="Аргументы программы").pack(side="left", padx=(0, 7))
        self.arguments = ttk.Entry(row, width=23)
        self.arguments.pack(side="left", padx=(0, 8))
        self.button(row, "Ручной запуск", lambda: self.debug(False), self.can_debug, accent=True)
        self.button(row, "Запуск с X11", lambda: self.debug(True), self.can_debug)
        self.button(row, "Стоп отладки", self.stop_debug, self.can_stop_debug)
        row = self.row(page, bottom=7)
        self.button(row, "Сохранить для автозапуска", self.save_autostart,
                    lambda: self.connected and self.state.get("release") and "autostart" not in self.tasks)
        ttk.Label(page, text="Стрелки или WASD для ручного управления. Добавьте --task для запуска задания. Esc — выход.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

    def build_camera(self, page):
        row = self.row(page, bottom=6)
        self.source = self.select(row, "Источник", ("csi", "usb", "synthetic"), 9)
        ttk.Label(row, text="Устройство").pack(side="left", padx=(0, 5))
        self.device = ttk.Entry(row, width=11)
        self.device.insert(0, "0")
        self.device.pack(side="left", padx=(0, 10))
        self.size = self.select(row, "Размер", ("320×240", "640×480"), 8)
        self.fps = self.select(row, "Кадр/с", ("4", "8", "12", "16", "24"), 4)
        self.mode = self.select(row, "Кадры", ("both", "raw", "processed", "bottom"), 9)
        row = self.row(page, bottom=9)
        self.button(row, "Проверка камеры", lambda: self.start_video(True), self.can_start_camera, accent=True)
        self.button(row, "Кадры программы", lambda: self.start_video(False), self.can_open_video)
        self.button(row, "Закрыть видео", self.stop_video, lambda: "video" in self.tasks)
        self.camera_status = ttk.Label(row, style="Muted.TLabel")
        self.camera_status.pack(side="left", padx=8)
        area = tk.Frame(page, background=PAPER)
        area.pack(fill="both", expand=True)
        self.view = tk.Label(area, background=PAPER, foreground=MUTED, text="Проверка камеры или кадры программы")
        self.view.place(relwidth=1, relheight=1)

    def select(self, row, label, values, width):
        ttk.Label(row, text=label).pack(side="left", padx=(0, 5))
        select = ttk.Combobox(row, state="readonly", values=values, width=width)
        select.current(0)
        select.pack(side="left", padx=(0, 10))
        return select

    def build_gpio(self, page):
        row = self.row(page, bottom=7)
        self.button(row, "Карта пинов", lambda: self.gpio("pinout"), self.can_gpio)
        self.button(row, "Проверить настройки", lambda: self.gpio("check"), self.can_gpio)
        self.button(row, "Проверить кнопку", lambda: self.gpio("watch", seconds=True), self.can_gpio_test)
        self.button(row, "Мигнуть LED", lambda: self.gpio("blink"), self.can_gpio_test)
        ttk.Label(row, text="Имя из pins.toml").pack(side="left", padx=(10, 5))
        self.pin = ttk.Entry(row, width=17)
        self.pin.insert(0, "start")
        self.pin.pack(side="left")
        ttk.Label(page, text="Тест кнопки длится 10 с. Для LED укажите имя выхода с mode = \"led\".",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

    def write(self, tab, text, *, clear=False):
        output = self.texts[tab]
        at_bottom = output.yview()[1] >= 0.99
        output.configure(state="normal")
        if clear:
            output.delete("1.0", "end")
        if "-----" in text:
            for line in text.splitlines(keepends=True):
                output.insert("end", line, ("run-divider",) if line.startswith("-----") else ())
        else:
            output.insert("end", text)
        last_line = int(output.index("end-1c").split(".")[0])
        if last_line > 2200:
            output.delete("1.0", f"{last_line - 2000}.0")
        if output.compare("1.0", "<", "end - 192000 chars"):
            output.delete("1.0", "end - 160000 chars")
        if at_bottom or clear:
            output.see("end")
        output.configure(state="disabled")

    def clear_output(self, tab):
        self.write(tab, "", clear=True)
        return "break"

    def copy_output(self, tab):
        output = self.texts[tab]
        if output.tag_ranges("sel"):
            text = output.get("sel.first", "sel.last")
        else:
            text = output.get("1.0", "end-1c")
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

    def can_clear_service_log(self):
        return (self.connected and self.state.get("service_load") == "loaded"
                and "clear-logs" not in self.tasks)

    def clear_service_log(self):
        if not self.can_clear_service_log():
            return
        if not messagebox.askyesno(
            "Очистить файл журнала",
            f"Удалить накопленный лог на {self.host}?",
            parent=self.root,
        ):
            return
        if self.can_clear_service_log() and self.launch("clear-logs", ("logs-clear",), "ops", timeout=15):
            self.show_command("ops", ("logs-clear",))

    def show_command(self, tab, args):
        self.write(tab, f"\n[{datetime.now():%H:%M:%S}] $ robotctl {shlex.join(args)}\n")

    def connect(self):
        host = self.address.get().strip()
        if not HOST_PATTERN.fullmatch(host):
            self.write("ops", "Укажите SSH-алиас или user@hostname.\n")
            self.tabs.select(self.pages["ops"])
            return
        if self.host == host:
            if pending := self.tasks.pop("probe", None):
                pending.command.cancel()
                self.retiring.append(pending.command)
            self.failure = ""
            self.write("ops", f"Повторное подключение к {host}\n")
            self.start_probe()
            self.update_status()
            return
        for task in self.tasks.values():
            task.command.cancel()
            self.retiring.append(task.command)
        self.tasks.clear()
        self.clear_video()
        self.host = host
        self.connected = self.was_connected = False
        self.failure = ""
        self.state = {}
        self.next_logs = 0.0
        for tab in self.texts:
            self.write(tab, "", clear=True)
        self.write("ops", f"Подключение к {host}\n")
        self.start_probe()
        self.update_status()

    @staticmethod
    def select_address(event):
        event.widget.selection_range(0, "end")
        event.widget.icursor("end")
        return "break"

    def start_probe(self):
        self.next_probe = monotonic() + 4
        if not self.launch("probe", ("probe",), "ops", timeout=12):
            self.connection_failed("Не удалось запустить проверку SSH.")

    def launch(self, key, args, tab, **options):
        if key in self.tasks:
            return False
        try:
            command = Command(self.host, args, **options)
        except OSError as error:
            self.write("ops", f"{error}\n")
            return False
        self.tasks[key] = Task(command, tab)
        return True

    def operation(self, action, *, timeout=20):
        self.tabs.select(self.pages["ops"])
        if self.launch("ops", (action,), "ops", timeout=timeout):
            self.show_command("ops", (action,))

    def control(self, action):
        if self.launch("control", (action,), "ops", timeout=25):
            self.show_command("ops", (action,))
            if action != "stop" and self.tabs.select() != str(self.pages["camera"]):
                self.tabs.select(self.pages["logs"])

    def debug(self, x11):
        try:
            args = shlex.split(self.arguments.get())
        except ValueError as error:
            self.write("console", f"Аргументы программы: {error}\n")
            return
        if x11 and not os.environ.get("DISPLAY"):
            self.write("console", "Нет X11 DISPLAY на ноутбуке. Используйте ручной запуск или вкладку «Камера».\n")
            return
        options = ("--x11",) if x11 else ()
        command = ("debug", *options, "--", *args)
        if self.launch("console", command, "console", lease=True):
            self.show_command("console", command)

    def save_autostart(self):
        try:
            args = shlex.split(self.arguments.get())
        except ValueError as error:
            self.write("console", f"Аргументы программы: {error}\n")
            return
        command = ("autostart", "set", *args)
        if self.launch("autostart", command, "console", timeout=15):
            self.show_command("console", command)

    def stop_debug(self):
        if task := self.tasks.get("console"):
            task.command.cancel()
        if self.connected and self.state.get("debug") == "1":
            self.launch("control", ("debug-stop",), "ops", timeout=15)
        self.next_probe = 0.0

    def start_video(self, test):
        try:
            ports = local_ports(2 if test else 1)
        except OSError as error:
            self.camera_status.configure(text=f"Локальный порт недоступен: {error}")
            return
        port = ports[0]
        app_port = ports[-1]
        if test:
            width, height = self.size.get().split("×")
            args = ("preview", "--source", self.source.get(), "--device", self.device.get().strip() or "0",
                    "--width", width, "--height", height, "--fps", self.fps.get(), "--mode", self.mode.get())
        else:
            args = ("app-preview",)
        if self.launch("video", args, "ops", lease=test, port=port, app_port=app_port if test else None):
            self.video = Video(port) if test else None
            self.app_video_port = app_port
            self.video_started_at = monotonic()
            self.view.configure(text="Ожидание кадра", image="")
            self.camera_status.configure(text="Открываю SSH-туннель…")

    def stop_video(self):
        if task := self.tasks.get("video"):
            task.command.cancel()
        self.clear_video()

    def clear_video(self, message="Проверка камеры или кадры программы"):
        for reader in (self.video, self.app_video):
            if reader:
                reader.stop.set()
        self.video = None
        self.app_video = None
        self.app_video_port = None
        self.image = None
        self.frame_at = 0.0
        self.frame_from_app = False
        self.view.configure(text=message, image="")
        self.camera_status.configure(text="")

    def gpio(self, action, *, seconds=False):
        options = ()
        if action in ("watch", "blink"):
            pin = self.pin.get().strip()
            if not pin or pin.startswith("-"):
                self.write("gpio", "Введите имя пина из pins.toml.\n")
                return
            options = (pin, "--seconds", "10") if seconds else (pin,)
        args = ("gpio", action, *options)
        if self.launch("gpio", args, "gpio", timeout=24):
            self.show_command("gpio", args)

    def can_operate(self):
        return self.connected and "ops" not in self.tasks

    def has_release_and_idle(self):
        return self.can_operate() and self.state.get("release")

    def can_debug(self):
        return (self.connected and self.state.get("release") and self.state.get("debug") == "0"
                and (self.state.get("busy") == "0" or self.state.get("service") == "active")
                and "console" not in self.tasks and "gpio" not in self.tasks
                and "control" not in self.tasks)

    def can_stop_debug(self):
        return ("console" in self.tasks
                or (self.connected and "control" not in self.tasks and self.state.get("debug") == "1"))

    def can_start_service(self):
        return self.can_debug() and self.state.get("busy") == "0" and self.state.get("service_load") == "loaded"

    def can_stop_service(self):
        return (self.connected and "control" not in self.tasks and self.state.get("service_load") == "loaded"
                and self.state.get("service") in {"active", "activating", "reloading", "failed"})

    def can_restart_service(self):
        return self.can_start_service() or (
            self.can_stop_service() and self.state.get("service") == "active"
            and self.state.get("debug") == "0"
        )

    def can_open_video(self):
        return self.connected and self.state.get("release") and "video" not in self.tasks

    def can_start_camera(self):
        return (self.can_open_video() and self.state.get("camera_tools") == "1"
                and self.state.get("camera_debug") != "1")

    def can_gpio(self):
        return self.connected and self.state.get("release") and "gpio" not in self.tasks

    def can_gpio_test(self):
        return self.can_gpio() and self.can_debug() and self.state.get("busy") == "0"

    def handle_probe(self, task, code):
        state = dict(line.split("=", 1) for line in task.output.splitlines() if "=" in line)
        if code == 0 and state.get("reachable") == "1":
            self.state = state
            if not self.connected:
                self.write("ops", f"Связь с {self.host} установлена.\n")
            self.connected = self.was_connected = True
            self.failure = ""
            return
        reason = task.output.strip() or "Нет ответа от SSH"
        self.connection_failed(reason)

    def connection_failed(self, reason):
        if self.connected:
            self.root.bell()
            self.write("ops", f"Проверка SSH для {self.host} не прошла. Состояние платы неизвестно.\n")
            # The manual run has its own SSH session and heartbeat.
            for key in ("video", "logs"):
                if key in self.tasks:
                    self.tasks[key].command.cancel()
            self.clear_video("Связь потеряна")
        self.connected = False
        self.state = {}
        if reason and self.failure != reason:
            self.failure = reason
            self.write("ops", reason + "\n")

    def update_status(self):
        if self.connected:
            self.link_label.configure(text="SSH подключён", foreground=MINT)
            service = self.state.get("service")
            labels = {"active": "работает", "inactive": "остановлен", "failed": "ошибка",
                      "activating": "запускается", "deactivating": "останавливается"}
            service_text = labels.get(service, service or "неизвестно")
            if self.state.get("service_load") != "loaded":
                service_text = "не установлен" if self.state.get("service_load") == "not-found" else "недоступен"
            debug = "   |   Отладка запущена" if self.state.get("debug") == "1" else ""
            self.status_label.configure(
                text=f"{self.host} · {self.state.get('model') or 'Raspberry Pi'}"
                     f"   |   Версия: {self.state.get('release') or 'не загружена'}"
                     f"   |   Сервис: {service_text}{debug}"
            )
        else:
            message = "Подключаюсь…"
            if self.failure:
                message = "Проверка SSH не прошла" if self.was_connected else "SSH недоступен"
            self.link_label.configure(text=message, foreground=RED if self.failure else AMBER)
            self.status_label.configure(text=f"{self.host}   |   Состояние программы неизвестно")

    def update_video(self, now):
        if self.app_video_port is None:
            if self.connected and self.state.get("camera_tools") != "1":
                self.camera_status.configure(text="Для проверки камеры нажмите «Загрузить код»")
            elif self.connected and "video" not in self.tasks:
                other_session = self.state.get("camera_debug") == "1"
                self.camera_status.configure(text="Проверка открыта в другом сеансе" if other_session else "")
            return

        app_available = self.state.get("app_preview") == "1"
        if app_available and self.app_video is None:
            self.app_video = Video(self.app_video_port)
        elif not app_available and self.app_video is not None:
            self.app_video.stop.set()
            self.app_video = None

        app_frame = self.app_video.frame() if self.app_video else None
        camera_frame = self.video.frame() if self.video else None
        keep_app_frame = app_available and self.frame_from_app and now - self.frame_at < 2
        frame = app_frame or (None if keep_app_frame else camera_frame)
        if frame:
            self.frame_at, image = frame
            self.frame_from_app = app_frame is not None
            image.thumbnail((max(1, self.view.winfo_width()), max(1, self.view.winfo_height())),
                            Image.Resampling.BILINEAR)
            self.image = ImageTk.PhotoImage(image)
            self.view.configure(image=self.image, text="")
        if self.frame_at and now - self.frame_at <= 3:
            self.camera_status.configure(text="Кадры программы" if self.frame_from_app else "Кадры камеры")
        elif not app_available and (self.video is None or self.state.get("camera_app") == "1"):
            self.camera_status.configure(text="Программа ещё не публикует кадры")
            self.view.configure(image="", text="Ожидание Preview.publish()")
        elif self.frame_at:
            self.camera_status.configure(text="Ожидание новых кадров")
            self.view.configure(image="", text="Последний кадр устарел")
        elif now - self.video_started_at > 6:
            self.camera_status.configure(text="Кадров пока нет · см. «Операции»")
        else:
            self.camera_status.configure(text="Ожидание кадров")

    def tick(self):
        now = monotonic()
        if self.close_at is not None and (now >= self.close_at or (not self.tasks and not self.retiring)):
            self.root.destroy()
            return
        for command in self.retiring[:]:
            command.update(now)
            command.drain()
            if command.result() is not None:
                self.retiring.remove(command)
        for key, task in list(self.tasks.items()):
            command = task.command
            command.update(now)
            output = command.drain()
            if output:
                if key == "probe":
                    task.output = (task.output + output)[-8192:]
                else:
                    self.write(task.tab, output)
            code = command.result()
            if code is None:
                continue
            # The reader can finish just after the earlier drain.
            remaining = command.drain()
            del self.tasks[key]
            if key == "probe":
                task.output += remaining
                self.handle_probe(task, code)
            else:
                if remaining:
                    self.write(task.tab, remaining)
                if key == "clear-logs":
                    if code == 0:
                        if tail := self.tasks.pop("logs", None):
                            tail.command.cancel()
                            self.retiring.append(tail.command)
                        self.clear_output("logs")
                        self.next_logs = 0.0
                    else:
                        self.tabs.select(self.pages["ops"])
                if key == "video":
                    message = "Видео прервалось · см. «Операции»"
                    if not self.connected:
                        message = "Связь потеряна"
                    elif code == 0 or command.cancelled_at is not None:
                        message = "Видео закрыто"
                    self.clear_video(message)
                if key != "logs":
                    if command.timed_out:
                        result = "Истекло время ожидания"
                    elif command.cancelled_at is not None:
                        result = "Остановлено"
                    elif code == 255 and key == "console":
                        result = "Сеанс SSH прервался"
                    else:
                        result = "Готово" if code == 0 else f"Завершено, код {code}"
                    self.write(task.tab, f"\n[{result}]\n")
                    self.next_probe = 0.0
                else:
                    self.next_logs = now + 4
                if code == 255 and command.cancelled_at is None:
                    self.next_probe = 0.0
        if self.close_at is None:
            if self.host and now >= self.next_probe and "probe" not in self.tasks:
                self.start_probe()
            if (self.connected and self.state.get("service_load") == "loaded"
                    and "logs" not in self.tasks and "clear-logs" not in self.tasks and now >= self.next_logs):
                self.next_logs = now + 4
                if self.launch("logs", ("logs",), "logs"):
                    self.write("logs", "", clear=True)
            self.update_status()
            self.update_video(now)
            for button, enabled in self.buttons:
                button.state(("!disabled",) if enabled() else ("disabled",))
        self.root.after(85, self.tick)

    def close(self):
        self.root.withdraw()
        self.close_at = monotonic() + 3.2
        self.clear_video()
        for task in self.tasks.values():
            task.command.cancel()


def main():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SystemExit(f"Запустите панель из графической сессии ноутбука: {error}") from error
    Panel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
