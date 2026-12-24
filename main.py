import json
import locale
import os
import queue
import hashlib
import ipaddress
import shutil
import urllib.request
import tempfile
import re
import subprocess
import threading
import sys
import time
import socket
import webbrowser
import tkinter as tk
try:
    from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageTk
except ImportError:  # без Pillow приложение работает, но без картинки
    Image = None
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    import psutil
except ImportError:
    psutil = None

DATA = Path(os.getenv("APPDATA", str(Path.home()))) / "Pristal-Pilot"
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / "servers.json"
APP_VERSION = "0.8.9"
GITHUB_RELEASE_API = "https://api.github.com/repos/spotarmihail-eng/Pristal-Pilot/releases/latest"
BG, PANEL, PANEL2 = "#060e13", "#0b1a21", "#10262e"
FG, MUTED, BLUE, GREEN, RED = "#e8fbf6", "#7fa3a5", "#0f9d8c", "#6dff9c", "#e0526d"
ACC2, LINE = "#5ff5d6", "#14383f"


def asset_path(name):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name


def render_backdrop(src, width, height, focus=(0.5, 0.45), dark=0.7,
                    left_fade=0.9, bottom_fade=True, fade=(6, 14, 19)):
    """Обрезает картинку под размер, затемняет и плавно растворяет в цвет панели."""
    scale = max(width / src.width, height / src.height)
    size = (max(1, round(src.width * scale)), max(1, round(src.height * scale)))
    img = src.resize(size, Image.LANCZOS)
    left = round((size[0] - width) * focus[0])
    top = round((size[1] - height) * focus[1])
    img = ImageEnhance.Brightness(img.crop((left, top, left + width, top + height))).enhance(dark)
    grad = Image.linear_gradient("L")
    mask = ImageOps.invert(grad.transpose(Image.Transpose.ROTATE_90)).resize((width, height))
    mask = mask.point(lambda v: int(v * left_fade))
    if bottom_fade:
        vert = grad.resize((width, height)).point(lambda v: 0 if v < 110 else min(255, (v - 110) * 255 // 120))
        mask = ImageChops.lighter(mask, vert)
    return Image.composite(Image.new("RGB", (width, height), fade), img, mask)


class App:
    def __init__(self, root):
        self.root = root
        self.processes = {}
        self.playit_processes = {}
        self.queue = queue.Queue()
        self.selected = None
        self.metrics = {}
        self.adaptive_state = {}
        try:
            self.items = json.loads(DB.read_text(encoding="utf-8"))
        except Exception:
            self.items = []
        self.root.title("Pristal-Pilot by MrSkrenh")
        self.root.geometry("1440x850")
        self.root.minsize(1180, 700)
        self.root.configure(bg=BG)
        self.build_ui()
        self.refresh_servers()
        self.root.after(150, self.poll)
        self.root.after(1000, self.update_metrics)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def save(self):
        DATA.mkdir(parents=True, exist_ok=True)
        temp_db = DB.with_suffix(".tmp")
        temp_db.write_text(json.dumps(self.items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp_db, DB)

    def current(self):
        if self.selected is None or self.selected >= len(self.items):
            return None
        return self.items[self.selected]

    def running(self, profile):
        proc = self.processes.get(profile["id"])
        return bool(proc and proc.poll() is None)

    def card(self, parent, title, value="—", color=FG, bar=True):
        frame = tk.Frame(parent, bg=PANEL2, padx=12, pady=6,
                         highlightthickness=1, highlightbackground=LINE)
        tk.Label(frame, text=title.upper(), bg=PANEL2, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        val = tk.Label(frame, text=value, bg=PANEL2, fg=color,
                       font=("Segoe UI", 14, "bold"))
        val.pack(anchor="w")
        frame.bar = None
        if bar:
            frame.bar = tk.Canvas(frame, height=5, bg=LINE, highlightthickness=0)
            frame.bar.pack(fill="x", pady=(3, 0))
            frame.bar.fill = frame.bar.create_rectangle(0, 0, 0, 5, fill=ACC2, width=0)
        return frame, val

    def set_bar(self, card, frac, color=ACC2):
        try:
            if not card.bar or not card.bar.winfo_exists():
                return
            frac = max(0.0, min(1.0, frac))
            card.bar.coords(card.bar.fill, 0, 0, card.bar.winfo_width() * frac, 5)
            card.bar.itemconfig(card.bar.fill, fill=color)
        except tk.TclError:
            pass

    def update_bars(self):
        def num(label):
            m = re.search(r"[0-9]+(?:\.[0-9]+)?", str(label.cget("text")))
            return float(m.group()) if m else 0.0
        profile = self.current()
        try:
            cap = float(profile.get("ram", 4)) if profile else 4.0
        except (TypeError, ValueError):
            cap = 4.0
        ram = num(self.ram_value) / max(cap, 0.1)
        self.set_bar(self.ram_card, ram, RED if ram > .9 else ACC2)
        cpu = num(self.cpu_value) / 100
        self.set_bar(self.cpu_card, cpu, RED if cpu > .85 else ACC2)
        tps = num(self.tps_value) / 20
        self.set_bar(self.tps_card, tps, GREEN if tps > .9 else "#ffb454")

    def _mix(self, color, amt=0.14):
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return "#%02x%02x%02x" % tuple(int(c + (255 - c) * amt) for c in (r, g, b))

    def polish(self, widget):
        """Курсор-рука и подсветка при наведении для всех кнопок."""
        try:
            for child in widget.winfo_children():
                if isinstance(child, tk.Button) and not getattr(child, "_pp", False):
                    base = str(child.cget("bg"))
                    if base.startswith("#") and len(base) == 7:
                        hov = self._mix(base)
                        child._pp = True
                        child.config(cursor="hand2", activebackground=hov)
                        child.bind("<Enter>", lambda e, b=child, h=hov: b.config(bg=h) if str(b.cget("state")) != "disabled" else None)
                        child.bind("<Leave>", lambda e, b=child, n=base: b.config(bg=n))
                self.polish(child)
        except tk.TclError:
            pass

    def backdrop(self, width, height, **kw):
        if Image is None:
            return None
        key = (width, height, tuple(sorted(kw.items())))
        cache = self.__dict__.setdefault("_bg_cache", {})
        if key in cache:
            return cache[key]
        try:
            if not hasattr(self, "_bg_src"):
                self._bg_src = Image.open(asset_path("bg.jpg")).convert("RGB")
            photo = ImageTk.PhotoImage(render_backdrop(self._bg_src, width, height, **kw))
        except Exception:
            return None
        if len(cache) > 12:
            cache.clear()
        cache[key] = photo
        return photo

    def make_hero(self, parent, title, subtitle="", height=140, focus=(0.5, 0.42)):
        """Шапка с арт-фоном: текст рисуется прямо на картинке, кнопки — в hero.actions."""
        cv = tk.Canvas(parent, height=height, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        cv.pack(fill="x", pady=(0, 14))
        cv.actions = []
        cv.job = None

        def draw():
            cv.job = None
            width = cv.winfo_width()
            if width < 60 or not cv.winfo_exists():
                return
            cv.delete("all")
            photo = self.backdrop(width, height, focus=focus, dark=0.75)
            if photo:
                cv.photo = photo
                cv.create_image(0, 0, anchor="nw", image=photo)
            ty = height - 64
            for i, color in enumerate((ACC2, BLUE, GREEN)):
                cv.create_rectangle(30 + i * 13, ty - 34, 39 + i * 13, ty - 25, fill=color, width=0)
            cv.create_text(30, ty, anchor="w", text=title, fill=FG, font=("Segoe UI", 24, "bold"))
            if subtitle:
                cv.create_text(32, height - 28, anchor="w", text=subtitle, fill="#a9cfcb", font=("Segoe UI", 10))
            cv.create_rectangle(0, height - 2, width, height, fill=ACC2, width=0, stipple="gray50")
            x = width - 20
            for widget in cv.actions:
                cv.create_window(x, 20, anchor="ne", window=widget)
                x -= widget.winfo_reqwidth() + 10

        def schedule(_e=None):
            if cv.job:
                cv.after_cancel(cv.job)
            cv.job = cv.after(40, draw)
        cv.bind("<Configure>", schedule)
        return cv

    def core_color(self, core):
        core = str(core).lower()
        if any(x in core for x in ("forge", "fabric", "quilt")):
            return ("#7c3aed", "#a78bfa", "#4c1d95")
        if "vanilla" in core:
            return ("#2563eb", "#60a5fa", "#1e3a8a")
        return ("#3f9d3b", "#6fd45f", "#7a5232")

    def server_card(self, index, profile):
        run = self.running(profile)
        card = tk.Frame(self.list_frame, bg=PANEL, highlightthickness=1,
                        highlightbackground=LINE, cursor="hand2")
        card.pack(fill="x", pady=5)
        ico = tk.Canvas(card, width=52, height=52, bg=PANEL, highlightthickness=0)
        ico.pack(side="left", padx=14, pady=12)
        base, light, dark = self.core_color(profile.get("core", ""))
        seed = sum(ord(c) for c in profile["name"])
        for row in range(4):
            for col in range(4):
                shade = light if row == 0 else (base if (seed + row * 3 + col * 5) % 3 else dark)
                ico.create_rectangle(col * 13, row * 13, col * 13 + 13, row * 13 + 13, fill=shade, width=0)
        info = tk.Frame(card, bg=PANEL)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=profile["name"], bg=PANEL, fg=FG, anchor="w",
                 font=("Segoe UI", 13, "bold")).pack(fill="x")
        tk.Label(info, text=f'{profile.get("core", "—")}  •  Minecraft {profile.get("version", "—")}  •  порт {profile.get("port", "25565")}',
                 bg=PANEL, fg=MUTED, anchor="w", font=("Segoe UI", 9)).pack(fill="x", pady=(2, 0))
        pill = tk.Label(card, text="●  Онлайн" if run else "○  Остановлен",
                        bg="#12402a" if run else "#12262c", fg=GREEN if run else MUTED,
                        padx=12, pady=4, font=("Segoe UI", 9, "bold"))
        pill.pack(side="right", padx=18)

        def enter(_e):
            card.config(highlightbackground=BLUE)

        def leave(_e):
            x, y = card.winfo_pointerxy()
            w = card.winfo_containing(x, y)
            if w is None or not str(w).startswith(str(card)):
                card.config(highlightbackground=LINE)

        def open_it(_e, i=index):
            self.selected = i
            self.show_server_page("console")
        for w in (card, ico, info, pill, *info.winfo_children()):
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", open_it)

    def build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, rowheight=38, borderwidth=0)
        style.map("Treeview", background=[("selected", "#124a4a")],
                  foreground=[("selected", FG)])
        self.root.configure(bg=BG)

        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        # Постоянная левая навигация: на главном экране — разделы приложения,
        # внутри сервера — навигация по разделам выбранного сервера.
        self.sidebar = tk.Frame(shell, bg=PANEL, width=218)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self.nav_header = tk.Frame(self.sidebar, bg=PANEL)
        self.nav_header.pack(fill="x", pady=(0, 14))
        banner = tk.Canvas(self.nav_header, width=218, height=150, bg=PANEL, highlightthickness=0)
        banner.pack()
        photo = self.backdrop(218, 150, focus=(0.5, 0.4), dark=0.9, left_fade=0.0, fade=(11, 26, 33))
        if photo:
            banner.photo = photo
            banner.create_image(0, 0, anchor="nw", image=photo)
        banner.create_polygon(26, 96, 38, 103, 26, 110, 14, 103, fill=ACC2, outline="")
        banner.create_polygon(14, 103, 26, 110, 26, 124, 14, 117, fill=BLUE, outline="")
        banner.create_polygon(38, 103, 26, 110, 26, 124, 38, 117, fill="#0a7f73", outline="")
        banner.create_text(50, 108, anchor="w", text="Pristal-Pilot", fill=FG, font=("Segoe UI", 15, "bold"))
        banner.create_text(16, 138, anchor="w", text="by MrSkrenh", fill=MUTED, font=("Segoe UI", 8))

        self.nav_area = tk.Frame(self.sidebar, bg=PANEL)
        self.nav_area.pack(fill="both", expand=True, padx=9)
        self.sidebar_footer = tk.Frame(self.sidebar, bg=PANEL)
        self.sidebar_footer.pack(fill="x", padx=12, pady=12)

        self.workspace = tk.Frame(shell, bg=BG)
        self.workspace.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.workspace, bg=BG)
        self.content.pack(fill="both", expand=True, padx=20, pady=18)

        self.monitor = tk.Frame(shell, bg=PANEL, width=218)
        self.monitor.pack(side="right", fill="y")
        self.monitor.pack_propagate(False)
        tk.Label(self.monitor, text="МОНИТОРИНГ", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(20, 14))
        self.ip_card = tk.Frame(self.monitor, bg=PANEL2, padx=10, pady=10,
                                highlightthickness=1, highlightbackground=LINE)
        self.ip_card.pack(fill="x", padx=10, pady=(0, 7))
        tk.Label(self.ip_card, text="IP-АДРЕСА СЕТИ", bg=PANEL2, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.local_ip_value = tk.Label(self.ip_card, text="Локальный: выберите сервер",
                                        bg=PANEL2, fg=FG, justify="left",
                                        wraplength=180, font=("Segoe UI", 9, "bold"))
        self.local_ip_value.pack(anchor="w", pady=(7, 2))
        self.local_ip_copy = tk.Button(self.ip_card, text="Копировать",
                                        state="disabled", bg="#16424a", fg=FG,
                                        relief="flat", padx=7, pady=4)
        self.local_ip_copy.pack(anchor="w", pady=(0, 6))
        self.public_ip_value = tk.Label(self.ip_card, text="Внешний: —",
                                        bg=PANEL2, fg=FG, justify="left",
                                        wraplength=180, font=("Segoe UI", 9, "bold"))
        self.public_ip_value.pack(anchor="w", pady=(0, 2))
        self.public_ip_copy = tk.Button(self.ip_card, text="Копировать",
                                        state="disabled", bg="#16424a", fg=FG,
                                        relief="flat", padx=7, pady=4)
        self.public_ip_copy.pack(anchor="w")
        self.ram_card, self.ram_value = self.card(self.monitor, "RAM процесса")
        self.ram_card.pack(fill="x", padx=10, pady=3)
        self.cpu_card, self.cpu_value = self.card(self.monitor, "CPU · % одного ядра")
        self.cpu_card.pack(fill="x", padx=10, pady=3)
        self.disk_card, self.disk_value = self.card(self.monitor, "Диск сервера", bar=False)
        self.disk_card.pack(fill="x", padx=10, pady=3)
        self.tps_card, self.tps_value = self.card(self.monitor, "TPS")
        self.tps_card.pack(fill="x", padx=10, pady=3)
        self.players_card, self.players_value = self.card(self.monitor, "Игроки", bar=False)
        self.players_card.pack(fill="x", padx=10, pady=3)
        self.adaptive_label = tk.Label(self.monitor, text="АВТОРЕЖИМ: ожидание",
                                       bg=PANEL, fg=MUTED,
                                       font=("Segoe UI", 8, "bold"))
        self.adaptive_label.pack(anchor="w", padx=13, pady=(12, 2))

        self.tree = None
        self.server_title = None
        self.server_info = None
        self.status = None
        self.output = None
        self.command = None
        self.limit_label = None
        self.current_section = "home"
        self.show_home()

    def clear_content(self):
        for child in self.content.winfo_children():
            child.destroy()
        self.root.after(60, lambda: self.polish(self.root))

    def nav_button(self, label, command, active=False):
        return tk.Button(
            self.nav_area, text=label, command=command, anchor="w",
            bg="#0f3a3f" if active else PANEL, fg=FG if active else MUTED,
            activebackground="#0f3a3f", activeforeground=FG,
            relief="flat", bd=0, padx=14, pady=11,
            font=("Segoe UI", 10, "bold")
        )

    def show_home(self):
        self.selected = None
        self.current_section = "home"
        for child in self.nav_area.winfo_children():
            child.destroy()
        self.nav_button("▦  Сервера", self.show_home, True).pack(fill="x", pady=3)
        self.nav_button("ⓘ  О нас", self.show_about).pack(fill="x", pady=3)
        for child in self.sidebar_footer.winfo_children():
            child.destroy()
        tk.Label(self.sidebar_footer, text=f"●  Приложение активно\nВерсия {APP_VERSION}", justify="left",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")
        self.monitor.pack_forget()
        self.monitor.pack(side="right", fill="y")
        self.clear_content()

        hero = self.make_hero(self.content, "Мои сервера",
                              "Все созданные и добавленные серверы находятся здесь.", 150, focus=(0.5, 0.4))
        hero.actions.append(tk.Button(hero, text="↻ Проверить обновления", command=self.check_updates,
                                      bg="#0f2d33", fg=ACC2, relief="flat", padx=12, pady=9))

        actions = tk.Frame(self.content, bg=BG)
        actions.pack(fill="x", pady=(0, 12))
        tk.Button(actions, text="+  Создать сервер",
                  command=self.create_server_wizard, bg=BLUE, fg="white",
                  relief="flat", padx=18, pady=11,
                  font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 8))
        tk.Button(actions, text="Добавить существующий",
                  command=self.add, bg="#0f3a3f", fg=FG,
                  relief="flat", padx=16, pady=11).pack(side="left")
        tk.Button(actions, text="☁  Виртуальный сервер",
                  command=self.show_virtual_plans, bg="#16424a", fg=ACC2,
                  relief="flat", padx=16, pady=11).pack(side="left", padx=(8, 0))
        self.limit_label = tk.Label(actions, text="Одновременно: 0 / 3",
                                    bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.limit_label.pack(side="right")

        canvas = tk.Canvas(self.content, bg=BG, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        self.list_frame = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(window, width=e.width))
        self.list_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Enter>", lambda e: canvas.bind_all(
            "<MouseWheel>", lambda ev: canvas.yview_scroll(int(-ev.delta / 120), "units")))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        self.tree = canvas
        self.refresh_servers()

    def show_virtual_plans(self):
        """Бесплатный виртуальный тариф. Реальная выдача требует подключения облачного хостинга."""
        self.current_section = "virtual_plans"
        self.selected = None
        self.monitor.pack_forget()
        self.clear_content()
        for child in self.nav_area.winfo_children():
            child.destroy()
        self.nav_button("←  Назад к серверам", self.show_home).pack(fill="x", pady=(0, 12))
        self.nav_button("☁  Виртуальные серверы", self.show_virtual_plans, True).pack(fill="x", pady=2)

        self.make_hero(
            self.content, "Бесплатный виртуальный сервер",
            "Пока доступен только тариф Free. Платные тарифы временно скрыты.", 130
        )

        card = tk.Frame(
            self.content, bg=PANEL, padx=24, pady=22,
            highlightthickness=1, highlightbackground=ACC2
        )
        card.pack(fill="x", expand=False, pady=(12, 8))

        tk.Label(
            card, text="FREE", bg=PANEL, fg=ACC2,
            font=("Segoe UI", 15, "bold")
        ).pack(anchor="w")
        tk.Label(
            card, text="0 ₽ / месяц", bg=PANEL, fg=FG,
            font=("Segoe UI", 23, "bold")
        ).pack(anchor="w", pady=(12, 4))
        tk.Label(
            card, text="До 2 ГБ RAM · Бесплатный тариф",
            bg=PANEL, fg=GREEN, font=("Segoe UI", 11, "bold")
        ).pack(anchor="w")
        tk.Label(
            card,
            text="Платные тарифы пока убраны. Вы можете выбрать Free, "
                 "но автоматическая выдача настоящего облачного VPS пока недоступна: "
                 "хостинг и серверная часть ещё не подключены.",
            bg=PANEL, fg=MUTED, wraplength=760, justify="left"
        ).pack(anchor="w", pady=(12, 16))
        tk.Button(
            card, text="Выбрать Free",
            command=lambda: self.virtual_plan_info("Free", "0 ₽ / месяц", "До 2 ГБ RAM"),
            bg=BLUE, fg="white", relief="flat", padx=18, pady=10,
            font=("Segoe UI", 10, "bold")
        ).pack(anchor="w")

        tk.Label(
            self.content,
            text="Важно: выбор тарифа пока сохраняет только намерение пользователя. "
                 "Он не создаёт VPS и не запускает сервер на вашем компьютере.",
            bg=BG, fg=MUTED, wraplength=900, justify="left",
            font=("Segoe UI", 9)
        ).pack(anchor="w", pady=(12, 0))

    def virtual_plan_info(self, name, price, ram):
        if name == "Free":
            messagebox.showinfo(
                "Тариф Free",
                "Вы выбрали бесплатный тариф Free.\n\n"
                "Сейчас облачный хостинг и серверная часть автоматической выдачи "
                "ещё не подключены, поэтому настоящий удалённый VPS пока создать нельзя.\n\n"
                "Ваш компьютер не будет использоваться как облачный хостинг."
            )
            return
        messagebox.showinfo("Тариф", "Этот тариф сейчас недоступен.")
    def show_about(self):
        self.current_section = "about"
        self.clear_content()
        self.make_hero(self.content, "Pristal-Pilot",
                       "Разработано MrSkrenh  •  программа бесплатная", 230, focus=(0.5, 0.4))
        card = tk.Frame(self.content, bg=PANEL, padx=30, pady=22)
        card.pack(fill="both", expand=True)
        import webbrowser
        for label, url in [
            ("Discord", "https://discord.gg/vywgQxyJt"),
            ("Twitch", "https://www.twitch.tv/skrenhtv"),
            ("YouTube", "https://www.youtube.com/@skrenh"),
            ("Поддержать автора", "https://new.donatepay.ru/donate/1530153")
        ]:
            tk.Button(card, text=label,
                      command=lambda link=url: webbrowser.open(link),
                      bg=BLUE if label != "Поддержать автора" else GREEN,
                      fg="white" if label != "Поддержать автора" else BG,
                      relief="flat", padx=18, pady=10, anchor="w").pack(fill="x", pady=4)

    def show_server_page(self, section="console"):
        profile = self.current()
        if not profile:
            self.show_home()
            return
        self.current_section = section
        self.refresh_disk_usage(profile)
        self.refresh_ip_info(profile)
        for child in self.nav_area.winfo_children():
            child.destroy()
        self.nav_button("←  Назад к серверам", self.show_home).pack(fill="x", pady=(0, 12))
        tk.Label(self.nav_area, text=profile["name"], bg=PANEL, fg=FG,
                 font=("Segoe UI", 11, "bold"), wraplength=185,
                 justify="left").pack(anchor="w", padx=10, pady=(5, 12))
        core = str(profile.get("core", "")).lower()
        modded = any(x in core for x in ("fabric", "forge", "neoforge", "quilt"))
        entries = [
            ("▤  Консоль", "console"),
            ("▧  Файлы", "files"),
            ("◇  Моды" if modded else "◇  Плагины", "mods" if modded else "plugins"),
            ("⚙  Настройки", "settings"),
            ("♙  Игроки", "players"),
            ("🌐  Сетевой доступ", "network"),
            ("▶  Запуск", "startup")
        ]
        for label, key in entries:
            self.nav_button(label, lambda s=key: self.show_server_page(s),
                            section == key).pack(fill="x", pady=2)
        for child in self.sidebar_footer.winfo_children():
            child.destroy()
        tk.Label(self.sidebar_footer, text=f"Одновременно: {sum(1 for p in self.items if self.running(p))} / 3",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")

        self.clear_content()
        hero = self.make_hero(
            self.content, profile["name"],
            f'{profile["folder"]}  •  {profile.get("core", "Не указано")}  •  Minecraft {profile.get("version", "—")}',
            130, focus=(0.5, 0.42))
        self.server_title = self.server_info = hero
        self.status = tk.Label(hero, text="● РАБОТАЕТ" if self.running(profile) else "● ОСТАНОВЛЕН",
                               bg="#081318", fg=GREEN if self.running(profile) else "#ff9db0",
                               padx=14, pady=6, font=("Segoe UI", 9, "bold"))
        hero.actions.append(self.status)
        hero.actions.append(tk.Button(
            hero, text="Удалить сервер", command=self.delete_server,
            bg="#552331", fg="#ffdce3", relief="flat", padx=12, pady=8
        ))

        if section == "console":
            self.render_console()
        elif section == "files":
            self.render_files()
        elif section == "settings":
            self.render_settings_entry()
        elif section == "players":
            self.render_players_entry()
        elif section == "startup":
            self.render_startup_entry()
        elif section == "network":
            self.render_network_entry()
        elif section in ("plugins", "mods"):
            self.render_catalog_entry(section)

    def refresh_disk_usage(self, profile):
        self.disk_value.config(text="Считаем…")
        folder = profile.get("folder", "")
        profile_id = profile.get("id")

        def measure():
            total = 0
            try:
                for root, _dirs, files in os.walk(folder):
                    for filename in files:
                        try:
                            total += os.path.getsize(os.path.join(root, filename))
                        except OSError:
                            continue
                value = f"{total / (1024 ** 3):.2f} GiB"
            except OSError:
                value = "—"

            def update():
                current = self.current()
                if current and current.get("id") == profile_id and self.disk_value.winfo_exists():
                    self.disk_value.config(text=value)
            self.root.after(0, update)

        threading.Thread(target=measure, daemon=True).start()

    def render_console(self):
        profile = self.current()
        controls = tk.Frame(self.content, bg=BG)
        controls.pack(fill="x", pady=(0, 12))
        for label, color, action in [
            ("▶ Включить", "#1f8a4c", self.start),
            ("↻ Перезапустить", "#175058", self.restart),
            ("■ Выключить", "#b83a55", self.stop)
        ]:
            tk.Button(controls, text=label, command=action, bg=color,
                      fg="white", relief="flat", padx=13, pady=9,
                      font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 7))
        self.power = controls.winfo_children()
        self.sync_state()
        for cmd in ("help", "save-all", "list"):
            tk.Button(controls, text=cmd, command=lambda c=cmd: self.quick(c), bg=PANEL2, fg=ACC2,
                      relief="flat", padx=10, pady=9, font=("Consolas", 9)).pack(side="right", padx=(7, 0))
        console_head = tk.Frame(self.content, bg=PANEL, padx=12, pady=9)
        console_head.pack(fill="x")
        tk.Label(console_head, text="КОНСОЛЬ СЕРВЕРА", bg=PANEL,
                 fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.output = tk.Text(self.content, bg="#040b0e", fg="#d6efe9", padx=14, pady=10,
                              insertbackground=FG, font=("Consolas", 10),
                              state="disabled", relief="flat", wrap="word")
        self.output.pack(fill="both", expand=True, pady=(0, 8))
        for tag, color in (("ts", "#5c8085"), ("err", "#ff6b8a"), ("warn", "#ffb454"),
                           ("ok", GREEN), ("cmd", ACC2)):
            self.output.tag_configure(tag, foreground=color)
        command_row = tk.Frame(self.content, bg=BG)
        command_row.pack(fill="x")
        self.command = tk.Entry(command_row, bg=PANEL, fg=FG,
                                insertbackground=FG, relief="flat",
                                font=("Consolas", 10))
        self.command.pack(side="left", fill="x", expand=True, ipady=10)
        self.command.bind("<Return>", lambda _event: self.send())
        tk.Button(command_row, text="Отправить", command=self.send,
                  bg=BLUE, fg="white", relief="flat", padx=15, pady=8).pack(side="right", padx=(8, 0))
        self.history, self.history_pos = getattr(self, "history", []), 0
        self.command.bind("<Up>", lambda _e: self.recall(1))
        self.command.bind("<Down>", lambda _e: self.recall(-1))
        # Показываем последние строки выбранного сервера при возврате к консоли.
        for line in self.metrics.get(profile["id"], {}).get("recent", []):
            self.log(line)

    def quick(self, command):
        self.command.delete(0, "end")
        self.command.insert(0, command)
        self.send()

    def recall(self, step):
        """Стрелки вверх/вниз листают отправленные команды."""
        self.history_pos = max(0, min(len(self.history), self.history_pos + step))
        self.command.delete(0, "end")
        if self.history_pos:
            self.command.insert(0, self.history[-self.history_pos])
        return "break"

    def sync_state(self):
        profile = self.current()
        if not profile:
            return
        run = self.running(profile)
        try:
            if self.status and self.status.winfo_exists():
                self.status.config(text="● РАБОТАЕТ" if run else "● ОСТАНОВЛЕН",
                                   fg=GREEN if run else "#ff9db0")
            buttons = getattr(self, "power", [])
            if buttons and buttons[0].winfo_exists():
                buttons[0].config(state="disabled" if run else "normal")
                buttons[2].config(state="normal" if run else "disabled")
        except tk.TclError:
            pass

    def toast(self, text):
        """Короткое уведомление вместо окна, которое надо закрывать."""
        label = tk.Label(self.root, text=text, bg=ACC2, fg=BG, padx=18, pady=10,
                         font=("Segoe UI", 10, "bold"))
        label.place(relx=0.5, rely=0.96, anchor="s")
        self.root.after(2200, label.destroy)

    def render_files(self):
        profile = self.current()
        card = tk.Frame(self.content, bg=PANEL, padx=22, pady=22)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="ФАЙЛЫ СЕРВЕРА", bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(card, text="Открой папку этого сервера в Проводнике. Внутри будут миры, конфигурации, плагины и моды.",
                 bg=PANEL, fg=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=12)
        tk.Button(card, text="Открыть папку сервера",
                  command=self.open_server_files, bg=BLUE, fg="white",
                  relief="flat", padx=18, pady=11).pack(anchor="w")
        tk.Label(card, text=profile["folder"], bg=PANEL, fg=MUTED,
                 wraplength=650).pack(anchor="w", pady=(16, 0))

    def render_settings_entry(self):
        profile = self.current()
        card = tk.Frame(self.content, bg=PANEL, padx=22, pady=22)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="Настройки сервера", bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(card, text="Изменение основных параметров и режима авторизации Minecraft.",
                 bg=PANEL, fg=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=12)

        properties = Path(profile.get("folder", "")) / "server.properties"
        online_mode = True
        try:
            if properties.is_file():
                for line in properties.read_text(encoding="utf-8", errors="replace").splitlines():
                    match = re.match(r"^\s*online-mode\s*=\s*(.*?)\s*$", line, re.I)
                    if match:
                        online_mode = match.group(1).lower() not in ("false", "0", "no")
                        break
        except OSError:
            pass

        status = "ВЫКЛЮЧЕН — вход без проверки лицензии" if not online_mode else "ВКЛЮЧЕН — стандартная проверка аккаунтов"
        tk.Label(card, text=f"Пиратский режим: {status}", bg=PANEL, fg=GREEN if not online_mode else MUTED,
                 wraplength=620, justify="left").pack(anchor="w", pady=(8, 4))
        tk.Button(card, text="Выключить проверку лицензии" if online_mode else "Включить проверку лицензии",
                  command=self.toggle_pirate_mode, bg="#175058", fg="white",
                  relief="flat", padx=16, pady=10).pack(anchor="w", pady=(4, 8))
        tk.Label(card, text="Внимание: при отключённой проверке лицензии игроки могут заходить под чужими никами. Используйте whitelist и не выдавайте OP незнакомым игрокам.",
                 bg=PANEL, fg="#ffbd75", wraplength=650, justify="left").pack(anchor="w", pady=(0, 12))
        tk.Button(card, text="Изменить параметры профиля", command=self.edit,
                  bg=BLUE, fg="white", relief="flat", padx=16, pady=10).pack(anchor="w")

    def toggle_pirate_mode(self):
        profile = self.current()
        if not profile:
            return
        if self.running(profile):
            messagebox.showwarning("Настройки сервера", "Сначала полностью остановите сервер, затем изменяйте режим авторизации.")
            return
        properties = Path(profile.get("folder", "")) / "server.properties"
        if not properties.parent.is_dir():
            messagebox.showerror("Настройки сервера", "Папка сервера не найдена.")
            return
        lines = []
        try:
            if properties.is_file():
                lines = properties.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as error:
            messagebox.showerror("Настройки сервера", f"Не удалось прочитать server.properties:\n{error}")
            return

        current = True
        found = False
        for line in lines:
            match = re.match(r"^\s*online-mode\s*=\s*(.*?)\s*$", line, re.I)
            if match:
                current = match.group(1).lower() not in ("false", "0", "no")
                found = True
                break
        enable_pirate = current
        if enable_pirate:
            warning = ("Включить пиратский режим?\n\nПроверка лицензии будет отключена (online-mode=false). "
                       "Игроки смогут входить под чужими никами, поэтому включите whitelist и защищайте OP.\n\nПродолжить?")
        else:
            warning = "Выключить пиратский режим и вернуть стандартную проверку лицензии?\n\nПродолжить?"
        if not messagebox.askyesno("Подтверждение", warning, icon="warning" if enable_pirate else "question"):
            return

        new_value = "false" if enable_pirate else "true"
        updated = []
        replaced = False
        for line in lines:
            if re.match(r"^\s*online-mode\s*=", line, re.I):
                if not replaced:
                    updated.append(f"online-mode={new_value}")
                    replaced = True
            else:
                updated.append(line)
        if not replaced:
            updated.append(f"online-mode={new_value}")
        try:
            temp = properties.with_suffix(".properties.tmp")
            temp.write_text("\n".join(updated) + "\n", encoding="utf-8")
            os.replace(temp, properties)
        except OSError as error:
            messagebox.showerror("Настройки сервера", f"Не удалось сохранить server.properties:\n{error}")
            return
        self.show_server_page("settings")
        messagebox.showinfo("Настройки сервера",
                            "Пиратский режим включён. Перезапустите сервер для применения." if enable_pirate
                            else "Пиратский режим выключен. Перезапустите сервер для применения.")

    def render_players_entry(self):
        card = tk.Frame(self.content, bg=PANEL, padx=22, pady=22)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="Управление игроками", bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(card, text="Команды доступны через консоль сервера: op, deop, kick, ban, pardon, ban-ip и pardon-ip.",
                 bg=PANEL, fg=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=12)
        tk.Button(card, text="Открыть консоль", command=lambda: self.show_server_page("console"),
                  bg=BLUE, fg="white", relief="flat", padx=16, pady=10).pack(anchor="w")

    def render_startup_entry(self):
        profile = self.current()
        card = tk.Frame(self.content, bg=PANEL, padx=22, pady=22)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="Параметры запуска", bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        summary = f'Java: {profile.get("java", "java")}\nRAM: {profile.get("minimum", "1")}–{profile.get("ram", "4")} GiB\nJAR: {profile.get("jar", "server.jar")}'
        tk.Label(card, text=summary, bg=PANEL, fg=MUTED,
                 justify="left", font=("Consolas", 10)).pack(anchor="w", pady=12)
        tk.Button(card, text="Изменить параметры запуска",
                  command=self.edit, bg=BLUE, fg="white",
                  relief="flat", padx=16, pady=10).pack(anchor="w")

    def render_catalog_entry(self, section):
        card = tk.Frame(self.content, bg=PANEL, padx=22, pady=22)
        card.pack(fill="both", expand=True)
        title = "Каталог модов" if section == "mods" else "Каталог плагинов"
        tk.Label(card, text=title, bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(card, text="Поиск и установка проектов из Modrinth будут подключены следующим этапом. Совместимость будет проверяться по ядру и версии Minecraft.",
                 bg=PANEL, fg=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=12)

    def log(self, text):
        # Логирование может вызываться на главном экране, где консоль ещё не создана.
        output = getattr(self, "output", None)
        if output is None:
            return
        try:
            if not output.winfo_exists():
                return
        except tk.TclError:
            return
        output.configure(state="normal")
        tag = ""
        if re.search(r"(?i)\b(ERROR|SEVERE|Exception|FATAL)\b", text):
            tag = "err"
        elif re.search(r"(?i)\bWARN", text):
            tag = "warn"
        elif re.search(r'(?i)\bDone \(|Pristal-Pilot\]', text):
            tag = "ok"
        elif text.lstrip().startswith(">"):
            tag = "cmd"
        stamp = re.match(r"^(\[\d\d:\d\d:\d\d\])(.*)$", text)
        if stamp:
            output.insert("end", stamp.group(1), "ts")
            output.insert("end", stamp.group(2) + "\n", tag)
        else:
            output.insert("end", text + "\n", tag)
        output.see("end")
        output.configure(state="disabled")

    def refresh_servers(self):
        try:
            frame = getattr(self, "list_frame", None)
            if not self.tree or not frame or not frame.winfo_exists():
                return
            for child in frame.winfo_children():
                child.destroy()
        except tk.TclError:
            return
        active = 0
        for i, profile in enumerate(self.items):
            active += int(self.running(profile))
            self.server_card(i, profile)
        if not self.items:
            tk.Label(frame, text="Серверов пока нет", bg=BG, fg=FG,
                     font=("Segoe UI", 15, "bold")).pack(pady=(60, 4))
            tk.Label(frame, text="Нажмите «Создать сервер» или добавьте уже готовую папку.",
                     bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack()
        self.limit_label.config(text=f"Одновременно: {active} / 3")

    def choose(self, _event=None):
        pass

    def open_server_files(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("Файлы сервера", "Сначала выберите сервер.")
            return
        try:
            folder = Path(profile["folder"]).expanduser().resolve(strict=True)
            if not folder.is_dir():
                raise RuntimeError("Папка сервера не найдена.")
            app_root = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                        else Path(__file__).resolve().parent).resolve()
            data_root = DATA.resolve()
            servers_root = (DATA / "servers").resolve()

            # Папки серверов хранятся внутри DATA/servers — их нужно разрешать.
            # Остальные служебные каталоги приложения и сам каталог DATA защищены.
            try:
                folder.relative_to(app_root)
                inside_app = True
            except ValueError:
                inside_app = False
            try:
                app_root.relative_to(folder)
                folder_contains_app = True
            except ValueError:
                folder_contains_app = False
            try:
                folder.relative_to(servers_root)
                inside_servers = True
            except ValueError:
                inside_servers = False
            try:
                data_root.relative_to(folder)
                folder_contains_data = True
            except ValueError:
                folder_contains_data = False

            if inside_app or folder_contains_app:
                raise RuntimeError("Нельзя открывать папку установки Pristal-Pilot через вкладку «Файлы».")
            if folder == data_root or folder_contains_data or (folder.is_relative_to(data_root) and not inside_servers):
                raise RuntimeError("Эта папка относится к служебным данным программы. Открывать её через вкладку «Файлы» нельзя.")
            if os.name == "nt":
                os.startfile(str(folder))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as error:
            messagebox.showerror("Файлы сервера", str(error))

    def show_eula_dialog(self, profile):
        window = tk.Toplevel(self.root)
        window.title("Лицензионное соглашение Minecraft")
        window.configure(bg=PANEL)
        window.resizable(False, False)
        window.transient(self.root)
        window.grab_set()

        tk.Label(window, text="ПЕРЕД ПЕРВЫМ ЗАПУСКОМ", bg=PANEL, fg=FG,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=22, pady=(20, 10))
        tk.Label(window,
                 text="Для запуска сервера необходимо ознакомиться с лицензионным соглашением Minecraft (EULA).",
                 bg=PANEL, fg=MUTED, wraplength=460, justify="left",
                 font=("Segoe UI", 10)).pack(anchor="w", padx=22, pady=(0, 8))

        def open_eula():
            import webbrowser
            webbrowser.open("https://www.minecraft.net/eula")

        tk.Button(window, text="Открыть правила EULA на сайте Minecraft",
                  command=open_eula, bg="#16424a", fg=FG, relief="flat",
                  padx=12, pady=8).pack(anchor="w", padx=22, pady=(0, 14))

        accepted = tk.BooleanVar(value=False)
        tk.Checkbutton(window, text="Я согласен с правилами EULA",
                       variable=accepted, bg=PANEL, fg=FG, selectcolor=BG,
                       activebackground=PANEL, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=22, pady=8)

        def confirm():
            if not accepted.get():
                return
            try:
                server_folder = Path(profile["folder"]).expanduser()
                server_folder.mkdir(parents=True, exist_ok=True)
                eula_path = server_folder / "eula.txt"
                temp_eula = server_folder / "eula.txt.tmp"
                temp_eula.write_text("# Minecraft EULA accepted in Pristal-Pilot\neula=true\n",
                                     encoding="utf-8")
                os.replace(temp_eula, eula_path)
            except OSError as error:
                messagebox.showerror(
                    "EULA",
                    "Не удалось записать eula.txt в папку сервера. "
                    "Проверьте доступ к папке и свободное место.\n\n"
                    f"Папка: {profile.get('folder', 'не указана')}\nОшибка: {error}",
                    parent=window
                )
                return

            profile["eula_accepted"] = True
            try:
                self.save()
            except OSError as error:
                messagebox.showerror(
                    "Сохранение профиля",
                    "Файл EULA сохранён, но не удалось обновить список серверов. "
                    "Перезапустите приложение и проверьте, сохранился ли сервер.\n\n"
                    f"Ошибка: {error}",
                    parent=window
                )
                return

            window.grab_release()
            window.destroy()
            self.log("EULA принята для сервера " + profile["name"] + ".")

        buttons = tk.Frame(window, bg=PANEL)
        buttons.pack(fill="x", padx=22, pady=(12, 20))
        ok_button = tk.Button(buttons, text="ОК", command=confirm,
                              state="disabled", bg=BLUE, fg="white",
                              disabledforeground="#77839a", relief="flat",
                              padx=24, pady=9)
        ok_button.pack(side="right")
        tk.Label(buttons, text="Без согласия сервер нельзя запустить",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        accepted.trace_add("write", lambda *_: ok_button.config(
            state="normal" if accepted.get() else "disabled"))
        window.protocol("WM_DELETE_WINDOW", window.destroy)

    def dialog(self, title, subtitle):
        """Общий каркас окон: заголовок, поля в две колонки, кнопки снизу."""
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=PANEL, padx=24, pady=20)
        win.resizable(False, False)
        win.transient(self.root)
        win.bind("<Escape>", lambda _e: win.destroy())
        tk.Label(win, text=title, bg=PANEL, fg=FG, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        tk.Label(win, text=subtitle, bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 12))
        body = tk.Frame(win, bg=PANEL)
        body.pack(fill="x")
        body.columnconfigure((0, 1), weight=1, uniform="col")
        return win, body

    def field(self, body, row, col, label, value="", span=1, values=None, readonly=False):
        box = tk.Frame(body, bg=PANEL)
        box.grid(row=row, column=col, columnspan=span, sticky="ew", padx=5, pady=5)
        tk.Label(box, text=label, bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 3))
        if values:
            ttk.Style().configure("PP.TCombobox", fieldbackground=BG, background=PANEL2,
                                  foreground=FG, arrowcolor=ACC2, bordercolor=LINE, padding=6)
            ttk.Style().map("PP.TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", FG)])
            widget = ttk.Combobox(box, values=values, style="PP.TCombobox", width=30,
                                  state="readonly" if readonly else "normal")
            widget.set(value)
            widget.pack(fill="x")
        else:
            widget = tk.Entry(box, width=26, bg=BG, fg=FG, insertbackground=FG, relief="flat",
                              font=("Segoe UI", 10), highlightthickness=1,
                              highlightbackground=LINE, highlightcolor=ACC2)
            widget.insert(0, value)
            widget.pack(fill="x", ipady=6)
        return widget

    def browse_into(self, win, entry):
        chosen = filedialog.askdirectory(parent=win, title="Выберите папку")
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, chosen)

    def dialog_buttons(self, win, text, action):
        row = tk.Frame(win, bg=PANEL)
        row.pack(fill="x", padx=5, pady=(14, 0))
        for label, command, color in ((text, action, BLUE), ("Отмена", win.destroy, PANEL2)):
            tk.Button(row, text=label, command=command, bg=color, fg="white", relief="flat",
                      padx=18, pady=9, font=("Segoe UI", 10, "bold")).pack(side="right", padx=(8, 0))
        win.bind("<Return>", lambda _e: action())
        self.polish(win)
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.wait_visibility()
        win.grab_set()

    def add(self):
        name = simpledialog.askstring("Новый сервер", "Название сервера:")
        if not name:
            return
        folder = filedialog.askdirectory(title="Выберите папку сервера")
        if not folder:
            return
        self.items.append({
            "id": os.urandom(8).hex(), "name": name.strip(), "folder": folder,
            "jar": "server.jar", "java": "java", "ram": "4", "minimum": "1"
        })
        self.selected = len(self.items) - 1
        self.save()
        self.refresh_servers()
        self.choose()
        self.log("Профиль создан. Выберите JAR-файл в настройках или при запуске.")

    def delete_server(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("Удаление сервера", "Сначала выберите сервер.")
            return
        if self.running(profile):
            messagebox.showwarning(
                "Сервер запущен",
                "Сначала остановите сервер. Удаление работающего сервера запрещено."
            )
            return

        folder = Path(profile.get("folder", "")).expanduser()
        try:
            resolved = folder.resolve(strict=True)
        except (OSError, RuntimeError):
            resolved = None

        # Защищаем корень диска, домашнюю папку, папку приложения и сам каталог данных.
        home = Path.home().resolve()
        app_root = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                    else Path(__file__).resolve().parent)
        app_root = app_root.resolve()
        drive_root = Path(resolved.anchor).resolve() if resolved else None
        protected_exact = {home, DATA.resolve()}
        unsafe_folder = bool(
            resolved and (
                resolved in protected_exact
                or (drive_root is not None and resolved == drive_root)
                or resolved == app_root
                or app_root in resolved.parents
            )
        )
        if unsafe_folder:
            messagebox.showerror(
                "Удаление запрещено",
                "Выбрана корневая или служебная папка приложения. "
                "Профиль можно убрать из списка, не удаляя файлы."
            )
            delete_files = False
        else:
            choice = messagebox.askyesnocancel(
                "Удалить сервер?",
                f'Удалить профиль «{profile.get("name", "Сервер")}»?\n\n'
                "Да — удалить профиль И ВСЮ папку сервера с миром, плагинами и настройками.\n"
                "Нет — убрать сервер только из списка, файлы оставить.\n"
                "Отмена — ничего не менять."
            )
            if choice is None:
                return
            delete_files = bool(choice)

        if delete_files:
            if not resolved or not resolved.is_dir():
                messagebox.showerror(
                    "Удаление сервера",
                    "Папка сервера не найдена. Профиль не удалён."
                )
                return
            try:
                import shutil
                shutil.rmtree(resolved)
            except Exception as error:
                messagebox.showerror(
                    "Удаление сервера",
                    f"Не удалось удалить папку сервера. Профиль оставлен в списке.\n\n{error}"
                )
                return

        server_name = profile.get("name", "Сервер")
        self.items = [item for item in self.items if item.get("id") != profile.get("id")]
        try:
            self.save()
        except Exception as error:
            messagebox.showerror(
                "Удаление сервера",
                f"Не удалось сохранить список серверов.\n\n{error}"
            )
            return
        self.selected = None
        self.show_home()
        self.refresh_servers()
        messagebox.showinfo(
            "Удаление сервера",
            f'Сервер «{server_name}» удалён из приложения.'
            + (" Папка сервера также удалена." if delete_files else " Файлы сервера сохранены.")
        )

    def edit(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("Pristal-Pilot", "Сначала выберите сервер.")
            return
        if self.running(profile):
            messagebox.showwarning("Сервер запущен", "Перед изменением настроек остановите сервер.")
            return
        window, body = self.dialog("Настройки сервера", profile.get("name", ""))
        fields = {}
        for key, label, row, col, span in (
                ("name", "Название", 0, 0, 2), ("folder", "Папка сервера", 1, 0, 2),
                ("jar", "Имя JAR-файла", 3, 0, 1), ("java", "Путь к Java", 3, 1, 1),
                ("minimum", "Минимум RAM, GB", 4, 0, 1), ("ram", "Максимум RAM, GB", 4, 1, 1)):
            fields[key] = self.field(body, row, col, label, profile.get(key, ""), span)
        tk.Button(body, text="Выбрать папку…", command=lambda: self.browse_into(window, fields["folder"]),
                  bg=PANEL2, fg=ACC2, relief="flat", padx=12, pady=6).grid(row=2, column=1, sticky="e", padx=5)

        def save_settings():
            try:
                low, high = float(fields["minimum"].get()), float(fields["ram"].get())
                if low <= 0 or high < low:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Ошибка", "Проверьте значения RAM: минимум > 0, максимум не меньше минимума.", parent=window)
                return
            for key, entry in fields.items():
                profile[key] = entry.get().strip()
            self.save()
            self.refresh_servers()
            self.choose()
            window.destroy()

        self.dialog_buttons(window, "Сохранить", save_settings)

    def start(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("Pristal-Pilot", "Выберите сервер.")
            return
        eula_path = Path(profile["folder"]) / "eula.txt"
        try:
            eula_text = eula_path.read_text(encoding="utf-8", errors="replace") if eula_path.is_file() else ""
        except OSError:
            eula_text = ""
        if profile.get("core") != "Pumpkin" and not re.search(r"(?im)^\s*eula\s*=\s*true\s*$", eula_text):
            profile["eula_accepted"] = False
            self.show_eula_dialog(profile)
            return
        profile["eula_accepted"] = True
        if self.running(profile):
            self.log("Этот сервер уже запущен.")
            return
        active = sum(1 for item in self.items if self.running(item))
        if active >= 3:
            messagebox.showwarning("Лимит серверов", "Можно одновременно запускать не более 3 серверов.")
            return
        if profile.get("core") == "Pumpkin":
            executable = Path(profile["folder"]) / profile.get("executable", "pumpkin.exe")
            if not executable.is_file():
                messagebox.showerror("Файлы ядра", "Не найден исполняемый файл Pumpkin. Создайте сервер заново или восстановите pumpkin.exe.")
                return
        else:
            jar = Path(profile["folder"]) / profile.get("jar", "server.jar")
        if profile.get("core") != "Pumpkin" and not profile.get("launch_args") and not jar.is_file():
            selected = filedialog.askopenfilename(
                initialdir=profile["folder"], filetypes=[("Java JAR", "*.jar")])
            if not selected:
                return
            profile["folder"], profile["jar"] = str(Path(selected).parent), Path(selected).name
            self.save()
        if profile.get("core") != "Pumpkin" and profile.get("launch_args") and not (Path(profile["folder"]) / profile["launch_args"].lstrip("@")).is_file():
            messagebox.showerror("Файлы ядра", "Не найден файл аргументов запуска Forge/NeoForge. Попробуйте создать сервер заново.")
            return
        try:
            low, high = int(float(profile["minimum"])), int(float(profile["ram"]))
            if low <= 0 or high < low:
                raise ValueError("Некорректные значения RAM.")
            if profile.get("core") == "Pumpkin":
                command = [str(Path(profile["folder"]) / profile.get("executable", "pumpkin.exe"))]
            else:
                command = [profile["java"], f"-Xms{low}G", f"-Xmx{high}G"]
                if profile.get("launch_args"):
                    command.extend([profile["launch_args"], "nogui"])
                else:
                    command.extend(["-jar", profile["jar"], "nogui"])
            proc = subprocess.Popen(
                command,
                cwd=profile["folder"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1
            )
            self.processes[profile["id"]] = proc
            self.metrics[profile["id"]] = {"tps": "—", "players": "—"}
            threading.Thread(target=self.reader, args=(profile["id"], proc), daemon=True).start()
            self.log("Запуск сервера…")
            self.refresh_servers()
            if self.status and self.status.winfo_exists():
                self.status.config(text="● РАБОТАЕТ", fg=GREEN)
        except (OSError, ValueError) as error:
            messagebox.showerror("Ошибка запуска", str(error))

    def reader(self, profile_id, proc):
        fallback = locale.getpreferredencoding(False) or "cp1251"
        hinted = False
        for raw in proc.stdout.buffer:
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError:  # системные ошибки Windows приходят в cp1251
                line = raw.decode(fallback, errors="replace")
            line = line.rstrip()
            self.queue.put((profile_id, line))
            if not hinted and ("DirectoryLock.create" in line or "session.lock" in line):
                hinted = True
                self.queue.put((profile_id, "[Pristal-Pilot] Папка мира занята другим процессом: "
                                "скорее всего, с ней уже работает другой java.exe. "
                                "Завершите его в диспетчере задач и запустите сервер снова."))
        self.queue.put((profile_id, "[Pristal-Pilot] Процесс завершён."))

    def poll(self):
        try:
            while True:
                profile_id, line = self.queue.get_nowait()
                stats = self.metrics.setdefault(profile_id, {"tps": "—", "players": "—"})
                tps_match = re.search(r"(?i)(?:TPS|тпс)[^0-9]*([0-9]+(?:\.[0-9]+)?)", line)
                player_match = re.search(r"(?i)(?:There are|Онлайн:?)\s*(\d+)", line)
                if tps_match:
                    stats["tps"] = tps_match.group(1)
                if player_match:
                    stats["players"] = player_match.group(1)
                stats.setdefault("recent", []).append(line)
                stats["recent"] = stats["recent"][-300:]
                if self.current() and self.current()["id"] == profile_id:
                    if self.output and self.output.winfo_exists():
                        self.log(line)
                    self.tps_value.config(text=stats["tps"])
                    self.players_value.config(text=stats["players"])
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    def send(self):
        profile = self.current()
        command = self.command.get().strip()
        if not profile or not self.running(profile):
            self.log("Нет запущенного сервера.")
            return
        if command:
            try:
                proc = self.processes[profile["id"]]
                proc.stdin.write(command + "\n")
                proc.stdin.flush()
                self.history.append(command)
                self.history_pos = 0
                self.command.delete(0, "end")
                if command.lower() == "tps":
                    self.log("Запрошены показатели TPS…")
            except OSError as error:
                self.log(str(error))

    def stop(self):
        profile = self.current()
        if not profile or not self.running(profile):
            self.log("Сервер не запущен.")
            return
        try:
            proc = self.processes[profile["id"]]
            proc.stdin.write("stop\n")
            proc.stdin.flush()
            self.log("Отправлена команда stop. Ожидаем корректного завершения…")
        except OSError as error:
            self.log(str(error))

    def restart(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("Pristal-Pilot", "Выберите сервер.")
            return
        if not self.running(profile):
            self.start()
            return
        try:
            self.processes[profile["id"]].stdin.write("stop\n")
            self.processes[profile["id"]].stdin.flush()
            self.log("Сервер остановится и будет запущен повторно.")
            self.root.after(4000, lambda: self._restart_when_stopped(profile["id"]))
        except OSError as error:
            self.log(str(error))

    def _restart_when_stopped(self, profile_id):
        profile = next((p for p in self.items if p["id"] == profile_id), None)
        if not profile:
            return
        if self.running(profile):
            self.root.after(1000, lambda: self._restart_when_stopped(profile_id))
            return
        self.selected = self.items.index(profile)
        self.start()

    def update_metrics(self):
        host_load = psutil.cpu_percent(interval=None) if psutil else 0.0
        if psutil:
            for item in self.items:
                if not self.running(item):
                    continue
                try:
                    process = psutil.Process(self.processes[item["id"]].pid)
                    state = self.adaptive_state.get(item["id"], "normal")
                    if host_load >= 85 and state != "reduced":
                        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
                        self.adaptive_state[item["id"]] = "reduced"
                        if self.current() and self.current()["id"] == item["id"]:
                            self.log("Высокая нагрузка ПК: приоритет Java снижен.")
                    elif host_load <= 70 and state == "reduced":
                        process.nice(psutil.NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)
                        self.adaptive_state[item["id"]] = "normal"
                        if self.current() and self.current()["id"] == item["id"]:
                            self.log("Нагрузка ПК снизилась: приоритет Java восстановлен.")
                except (psutil.Error, OSError):
                    pass

        states = [self.running(item) for item in self.items]
        if states != getattr(self, "_states", states):
            self.refresh_servers()
        self._states = states
        self.sync_state()
        profile = self.current()
        if profile and self.running(profile):
            proc = self.processes[profile["id"]]
            if psutil:
                try:
                    process = psutil.Process(proc.pid)
                    memory = process.memory_info().rss / (1024 ** 3)
                    cpu = process.cpu_percent(interval=None)
                    self.ram_value.config(text=f"{memory:.2f} GB")
                    self.cpu_value.config(text=f"{cpu:.1f}% ядра")
                    if self.adaptive_state.get(profile["id"]) == "reduced":
                        self.adaptive_label.config(text=f"ЩАДЯЩИЙ РЕЖИМ: ПК {host_load:.0f}%", fg="#e3b66b")
                    else:
                        self.adaptive_label.config(text=f"АВТОРЕЖИМ: обычный · ПК {host_load:.0f}%", fg=GREEN)
                except (psutil.Error, OSError):
                    self.ram_value.config(text="—")
                    self.cpu_value.config(text="—")
            else:
                self.ram_value.config(text="—")
                self.cpu_value.config(text="Установите psutil")
            stats = self.metrics.get(profile["id"], {})
            self.tps_value.config(text=stats.get("tps", "—"))
            self.players_value.config(text=stats.get("players", "—"))
        else:
            self.ram_value.config(text="—")
            self.cpu_value.config(text="—")
            self.tps_value.config(text="—")
            self.players_value.config(text="—")
            self.adaptive_label.config(text="АВТОРЕЖИМ: ожидание", fg=MUTED)
        self.update_bars()
        self.root.after(1000, self.update_metrics)

    def _required_java_major(self, minecraft_version):
        """Подбирает совместимую Java по версии Minecraft."""
        match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", str(minecraft_version).strip())
        if not match:
            raise RuntimeError(f"Не удалось определить требуемую Java для Minecraft {minecraft_version}.")
        major, minor, patch = (int(value or 0) for value in match.groups())
        if major >= 26:
            return 25
        if major == 1 and minor >= 20 and (minor > 20 or patch >= 5):
            return 21
        if major == 1 and minor >= 17:
            return 17
        return 8

    def _ensure_java_runtime(self, minecraft_version):
        """Скачивает и кеширует Temurin JRE нужной версии в данных приложения."""
        import zipfile
        java_major = self._required_java_major(minecraft_version)
        if os.name != "nt":
            raise RuntimeError("Автоматическая установка Java сейчас поддерживается в Windows-сборке Pristal-Pilot.")
        runtime_root = DATA / "runtimes"
        runtime_root.mkdir(parents=True, exist_ok=True)
        runtime_dir = runtime_root / f"temurin-{java_major}-windows-x64"
        java_exe = runtime_dir / "bin" / "java.exe"
        if java_exe.is_file():
            return str(java_exe)

        self.root.after(0, lambda v=java_major: self.log(f"Скачиваем и устанавливаем Java {v}…"))
        url = (f"https://api.adoptium.net/v3/binary/latest/{java_major}/ga/"
               "windows/x64/jre/hotspot/normal/eclipse")
        archive = runtime_root / f"temurin-{java_major}.zip"
        request = urllib.request.Request(url, headers={"User-Agent": "Pristal-Pilot"})
        try:
            with urllib.request.urlopen(request, timeout=180) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            staging = runtime_root / f"temurin-{java_major}-staging"
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive) as package:
                base = staging.resolve()
                for member in package.infolist():
                    destination = (staging / member.filename).resolve()
                    if destination != base and base not in destination.parents:
                        raise RuntimeError("Архив Java содержит недопустимый путь. Установка отменена.")
                package.extractall(staging)
            candidates = list(staging.rglob("bin/java.exe"))
            if not candidates:
                raise RuntimeError("В архиве Temurin не найден bin\\java.exe.")
            source_root = candidates[0].parent.parent
            shutil.rmtree(runtime_dir, ignore_errors=True)
            shutil.copytree(source_root, runtime_dir)
            if not java_exe.is_file():
                raise RuntimeError("Java скачана, но исполняемый файл не найден после установки.")
            return str(java_exe)
        finally:
            archive.unlink(missing_ok=True)
            shutil.rmtree(runtime_root / f"temurin-{java_major}-staging", ignore_errors=True)

    def create_server_wizard(self):
        win, body = self.dialog("Новый сервер", "Ядро скачается автоматически после нажатия «Создать».")
        fields = {
            "name": self.field(body, 0, 0, "Название", "Мой сервер", 2),
            "core": self.field(body, 1, 0, "Ядро", "Paper", values=["Paper", "Purpur", "Vanilla", "Fabric", "Forge", "NeoForge", "Pumpkin (Rust)"], readonly=True),
            "version": self.field(body, 1, 1, "Версия Minecraft", "1.21.4"),
            "java": self.field(body, 2, 0, "Java", "Автоматически (рекомендуется)", values=["Автоматически (рекомендуется)", "java", "java17", "java21", "java8"]),
            "port": self.field(body, 2, 1, "Порт", "25565"),
            "minimum": self.field(body, 3, 0, "Минимум RAM, GB", "1"),
            "ram": self.field(body, 3, 1, "Максимум RAM, GB", "4"),
        }
        folder = self.field(body, 4, 0, "Папка для серверов", str(DATA / "servers"), 2)
        tk.Button(body, text="Выбрать папку…", command=lambda: self.browse_into(win, folder),
                  bg=PANEL2, fg=ACC2, relief="flat", padx=12, pady=6).grid(row=5, column=1, sticky="e", padx=5)
        tk.Label(body, text="Pumpkin поддерживает только свои WASM-плагины, моды Fabric и Forge в нём не работают.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=460,
                 justify="left").grid(row=6, column=0, columnspan=2, sticky="w", padx=5, pady=(8, 0))
        folder_var = folder
        def submit():
            try:
                name, core, version = fields["name"].get().strip(), fields["core"].get(), fields["version"].get().strip()
                if core == "Pumpkin (Rust)":
                    core = "Pumpkin"
                java = fields["java"].get().strip() or "java"
                low, high, port = float(fields["minimum"].get()), float(fields["ram"].get()), int(fields["port"].get())
                base_folder = Path(folder_var.get()).expanduser()
                if not name or (not version and core != "Pumpkin") or low <= 0 or high < low or not 1 <= port <= 65535:
                    raise ValueError
                if not str(base_folder).strip():
                    raise ValueError
                # Для каждого сервера создаём отдельную папку с безопасным уникальным именем.
                slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(" .-_") or "server"
                folder = base_folder / slug
                suffix = 2
                while folder.exists():
                    folder = base_folder / f"{slug}-{suffix}"
                    suffix += 1
            except Exception:
                messagebox.showerror("Параметры", "Проверьте название, версию, RAM и порт (1–65535).", parent=win)
                return
            win.destroy()
            threading.Thread(target=self._download_new_server, args=(name, core, version, java, str(folder), str(low), str(high), port), daemon=True).start()
            self.log("Загружаем ядро и создаём сервер…")
        self.dialog_buttons(win, "Создать", submit)

    def _download_new_server(self, name, core, version, java, folder, minimum, ram, port):
        try:
            import shutil
            import urllib.parse
            target = Path(folder)
            target.mkdir(parents=True, exist_ok=True)
            headers = {"User-Agent": "Pristal-Pilot"}
            if core != "Pumpkin" and java == "Автоматически (рекомендуется)":
                java = self._ensure_java_runtime(version)
            launch_args = None
            expected_sha256 = None
            if core == "Pumpkin":
                with urllib.request.urlopen(urllib.request.Request(
                    "https://api.github.com/repos/Pumpkin-MC/Pumpkin/releases/latest",
                    headers={"Accept": "application/vnd.github+json", **headers}), timeout=30) as response:
                    release = json.loads(response.read().decode("utf-8"))
                tag = release.get("tag_name", "")
                mc_match = re.search(r"\+(\d+(?:\.\d+)+)-", tag)
                if not mc_match:
                    raise RuntimeError("Не удалось определить версию Minecraft в последнем релизе Pumpkin.")
                version = mc_match.group(1)
                asset = next((item for item in release.get("assets", [])
                              if item.get("name") == "pumpkin-X64-Windows.exe"), None)
                if not asset:
                    raise RuntimeError("В релизе Pumpkin не найден файл для Windows x64.")
                executable_path = target / "pumpkin.exe"
                digest = hashlib.sha256()
                request = urllib.request.Request(asset["browser_download_url"], headers=headers)
                with urllib.request.urlopen(request, timeout=180) as response, executable_path.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        digest.update(chunk)
                expected = asset.get("digest", "")
                if expected.startswith("sha256:") and digest.hexdigest().lower() != expected.split(":", 1)[1].lower():
                    executable_path.unlink(missing_ok=True)
                    raise RuntimeError("Контрольная сумма Pumpkin не совпала. Загрузка отменена.")
                (target / "pumpkin.toml").write_text(
                    f'[networking.java]\nenabled = true\naddress = "0.0.0.0:{port}"\n\n'
                    '[networking.bedrock]\nenabled = false\n\n'
                    '[commands]\nuse_console = true\nuse_tty = false\n\n'
                    '[logging]\nenabled = true\ncolor = false\n', encoding="utf-8")
                launch_args = None
            elif core == "Paper":
                # PaperMC отключил старый API v2 (HTTP 410); используем Fill API v3.
                api = (f"https://fill.papermc.io/v3/projects/paper/versions/"
                       f"{urllib.parse.quote(version)}/builds")
                paper_headers = {
                    "User-Agent": "Pristal-Pilot/0.8.3 (https://github.com/spotarmihail-eng/Pristal-Pilot)",
                    "Accept": "application/json"
                }
                with urllib.request.urlopen(
                    urllib.request.Request(api, headers=paper_headers), timeout=30
                ) as response:
                    builds = json.loads(response.read().decode("utf-8"))
                if isinstance(builds, dict) and builds.get("ok") is False:
                    raise RuntimeError("PaperMC: " + builds.get("message", "ошибка API"))
                stable_builds = [
                    item for item in builds
                    if item.get("channel") == "STABLE"
                    and item.get("downloads", {}).get("server:default", {}).get("url")
                ] if isinstance(builds, list) else []
                if not stable_builds:
                    raise RuntimeError(
                        f"Paper: для Minecraft {version} пока нет стабильной сборки. "
                        "Выберите другую версию или ядро."
                    )
                build = stable_builds[0]
                download = build["downloads"]["server:default"]
                url = download["url"]
                expected_sha256 = download.get("checksums", {}).get("sha256")
            elif core == "Purpur":
                url = f"https://api.purpurmc.org/v2/purpur/{urllib.parse.quote(version)}/latest/download"
            elif core == "Fabric":
                def get_json(api_url):
                    with urllib.request.urlopen(urllib.request.Request(api_url, headers=headers), timeout=30) as response:
                        return json.loads(response.read().decode("utf-8"))
                loaders = get_json(f"https://meta.fabricmc.net/v2/versions/loader/{urllib.parse.quote(version)}")
                installers = get_json("https://meta.fabricmc.net/v2/versions/installer")
                if not loaders or not installers:
                    raise RuntimeError("Fabric не поддерживает указанную версию Minecraft.")
                loader_version = loaders[0]["loader"]["version"]
                installer_version = installers[0]["version"]
                url = (f"https://meta.fabricmc.net/v2/versions/loader/{urllib.parse.quote(version)}/"
                       f"{urllib.parse.quote(loader_version)}/{urllib.parse.quote(installer_version)}/server/jar")
            elif core in ("Forge", "NeoForge"):
                import xml.etree.ElementTree as ET
                if core == "Forge":
                    with urllib.request.urlopen(urllib.request.Request("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json", headers=headers), timeout=30) as response:
                        promotions = json.loads(response.read().decode("utf-8"))
                    builds = promotions.get("promos", {})
                    forge_version = builds.get(version + "-recommended") or builds.get(version + "-latest")
                    if not forge_version:
                        raise RuntimeError(f"Forge: нет рекомендуемой сборки для Minecraft {version}.")
                    installer_version = f"{version}-{forge_version}"
                    installer_url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{installer_version}/forge-{installer_version}-installer.jar"
                else:
                    metadata_url = "https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml"
                    with urllib.request.urlopen(urllib.request.Request(metadata_url, headers=headers), timeout=30) as response:
                        xml_root = ET.fromstring(response.read())
                    # NeoForge uses MC-style prefixes without the leading "1." (e.g. 21.1 for MC 1.21.1).
                    neoforge_mc_prefix = version[2:] if version.startswith("1.") else version
                    candidates = [node.text for node in xml_root.findall(".//version")
                                  if node.text and node.text.startswith(neoforge_mc_prefix + ".")]
                    if not candidates:
                        raise RuntimeError(f"NeoForge: не найдена сборка для Minecraft {version}.")
                    def version_key(value):
                        return tuple(int(part) if part.isdigit() else part for part in re.findall(r"\d+|[A-Za-z]+", value))
                    installer_version = sorted(candidates, key=version_key)[-1]
                    installer_url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{installer_version}/neoforge-{installer_version}-installer.jar"
                installer_path = target / "modloader-installer.jar"
                with urllib.request.urlopen(urllib.request.Request(installer_url, headers=headers), timeout=180) as response, installer_path.open("wb") as output:
                    shutil.copyfileobj(response, output)
                install = subprocess.run([java, "-jar", str(installer_path), "--installServer"],
                                         cwd=str(target), capture_output=True, text=True, timeout=900)
                if install.returncode != 0:
                    details = (install.stderr or install.stdout or "Нет подробностей")[-2500:]
                    raise RuntimeError(f"{core}: установка завершилась с ошибкой. Проверьте Java и версию.\n{details}")
                installer_path.unlink(missing_ok=True)
                if core == "Forge":
                    args_files = list((target / "libraries").glob("net/minecraftforge/forge/*/win_args.txt")) or list((target / "libraries").glob("net/minecraftforge/forge/*/unix_args.txt"))
                else:
                    args_files = list((target / "libraries").glob("net/neoforged/neoforge/*/win_args.txt")) or list((target / "libraries").glob("net/neoforged/neoforge/*/unix_args.txt"))
                if not args_files:
                    raise RuntimeError(f"{core}: установщик не создал unix_args.txt; проверьте журнал установщика.")
                launch_args = "@" + str(args_files[-1].relative_to(target)).replace("\\", "/")
            else:
                with urllib.request.urlopen("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json", timeout=30) as response:
                    manifest = json.loads(response.read().decode("utf-8"))
                item = next((entry for entry in manifest["versions"] if entry["id"] == version), None)
                if not item:
                    raise RuntimeError("Версия Vanilla не найдена в официальном списке Mojang.")
                with urllib.request.urlopen(item["url"], timeout=30) as response:
                    metadata = json.loads(response.read().decode("utf-8"))
                url = metadata["downloads"]["server"]["url"]
            if core not in ("Forge", "NeoForge", "Pumpkin"):
                request_headers = paper_headers if core == "Paper" else headers
                request = urllib.request.Request(url, headers=request_headers)
                jar_path = target / "server.jar"
                digest = hashlib.sha256()
                with urllib.request.urlopen(request, timeout=180) as response, jar_path.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        if core == "Paper" and expected_sha256:
                            digest.update(chunk)
                if core == "Paper" and expected_sha256:
                    if digest.hexdigest().lower() != expected_sha256.lower():
                        jar_path.unlink(missing_ok=True)
                        raise RuntimeError("Paper: контрольная сумма скачанного файла не совпала. Повторите загрузку.");
            if core != "Pumpkin":
                (target / "eula.txt").write_text("eula=false\n", encoding="utf-8")
                (target / "server.properties").write_text(f"server-port={port}\n", encoding="utf-8")
            profile = {"id": os.urandom(8).hex(), "name": name, "folder": str(target),
                       "jar": "server.jar", "executable": "pumpkin.exe" if core == "Pumpkin" else None, "launch_args": launch_args,
                       "java": java, "ram": ram, "minimum": minimum, "port": str(port),
                       "core": core, "version": version, "eula_accepted": core == "Pumpkin"}
            def done():
                self.items.append(profile)
                self.selected = len(self.items) - 1
                self.save()
                self.refresh_servers()
                self.choose()
                if core == "Pumpkin":
                    self.log(f"Pumpkin (Rust) для Minecraft {version} создан. Java и EULA не требуются.")
                    messagebox.showinfo("Сервер создан", f"Pumpkin (Rust) для Minecraft {version} успешно установлен.\n\nОбычные Java-плагины и Fabric/Forge-моды несовместимы; используйте плагины Pumpkin/WASM.")
                else:
                    self.log(f"{core} {version} создан. Ожидается подтверждение EULA.")
                    self.show_eula_dialog(profile)
            self.root.after(0, done)
        except Exception as error:
            self.root.after(0, lambda err=str(error): messagebox.showerror("Ошибка создания сервера", err))

    def copy_text(self, value, label="Адрес"):
        try:
            if os.name == "nt":
                subprocess.run(
                    ["clip"], input=value + "\n", text=True, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
            else:
                self.root.clipboard_clear()
                self.root.clipboard_append(value)
                self.root.update()
            self.toast(f"{label} скопирован")
        except Exception as exc:
            messagebox.showerror("Ошибка копирования",
                                 f"Не удалось скопировать адрес: {exc}\n\n{value}")

    def refresh_ip_info(self, profile):
        if not hasattr(self, "local_ip_value"):
            return
        profile_id = profile.get("id")
        port = self._network_server_port(profile)
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("8.8.8.8", 80))
            local_ip = probe.getsockname()[0]
            probe.close()
        except OSError:
            try:
                local_ip = socket.gethostbyname(socket.gethostname())
            except OSError:
                local_ip = "не определён"
        local_address = f"{local_ip}:{port}"
        self.local_ip_value.config(text=f"Локальный:\n{local_address}")
        self.local_ip_copy.config(
            state="normal",
            command=lambda value=local_address: self.copy_text(value, "Локальный IP")
        )
        self.public_ip_value.config(text="Внешний: определяем…")
        self.public_ip_copy.config(state="disabled", command=lambda: None)

        def fetch_public():
            try:
                request = urllib.request.Request(
                    "https://api.ipify.org",
                    headers={"User-Agent": "Pristal-Pilot"}
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    address = response.read().decode("ascii").strip()
                full_address = f"{address}:{port}"

                def update():
                    current = self.current()
                    if not current or current.get("id") != profile_id:
                        return
                    self.public_ip_value.config(text=f"Внешний:\n{full_address}")
                    self.public_ip_copy.config(
                        state="normal",
                        command=lambda value=full_address: self.copy_text(value, "Внешний IP")
                    )
                self.root.after(0, update)
            except Exception:
                def failed():
                    current = self.current()
                    if current and current.get("id") == profile_id:
                        self.public_ip_value.config(text="Внешний: не удалось определить")
                self.root.after(0, failed)

        threading.Thread(target=fetch_public, daemon=True).start()

    def show_network_info(self):
        profile = self.current()
        if not profile:
            messagebox.showinfo("IP сервера", "Сначала выберите профиль сервера.")
            return
        port = self._network_server_port(profile)
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            local_ip = "не определён"
        win = tk.Toplevel(self.root)
        win.title("IP и внешний доступ")
        win.configure(bg=PANEL)
        tk.Label(win, text=f"Сервер: {profile['name']}", bg=PANEL, fg=FG,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=22, pady=(20, 8))
        local_address = f"{local_ip}:{port}"
        local_row = tk.Frame(win, bg=PANEL)
        local_row.pack(fill="x", padx=22, pady=8)
        tk.Label(local_row, text=f"Локальный адрес: {local_address}", bg=PANEL, fg=FG).pack(side="left")
        def copy_address(value, label):
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["clip"],
                        input=value + "\\n",
                        text=True,
                        check=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    )
                else:
                    win.clipboard_clear()
                    win.clipboard_append(value)
                    win.update()
                messagebox.showinfo("IP скопирован", f"{label} скопирован в буфер обмена.", parent=win)
            except Exception as exc:
                messagebox.showerror(
                    "Не удалось скопировать IP",
                    f"Не получилось записать адрес в буфер обмена.\n\nАдрес: {value}\nОшибка: {exc}",
                    parent=win
                )
        tk.Button(local_row, text="Копировать", command=lambda: copy_address(local_address, "Локальный адрес"),
                  bg="#16424a", fg=FG, relief="flat", padx=10, pady=5).pack(side="right")
        public_row = tk.Frame(win, bg=PANEL)
        public_row.pack(fill="x", padx=22, pady=8)
        public = tk.Label(public_row, text="Внешний IP: определяем…", bg=PANEL, fg=FG)
        public.pack(side="left")
        public_value = {"address": None}
        public_copy = tk.Button(public_row, text="Копировать", state="disabled",
                                bg="#16424a", fg=FG, relief="flat", padx=10, pady=5)
        public_copy.pack(side="right")
        tk.Label(win, text="Для подключения из интернета настройте проброс TCP-порта на роутере либо используйте туннель (например, Playit) или VPS. Показ внешнего IP не означает, что порт открыт.",
                 bg=PANEL, fg=MUTED, wraplength=440, justify="left").pack(anchor="w", padx=22, pady=12)
        def fetch():
            try:
                request = urllib.request.Request("https://api.ipify.org", headers={"User-Agent": "Pristal-Pilot"})
                with urllib.request.urlopen(request, timeout=10) as response:
                    address = response.read().decode("ascii").strip()
                full_address = f"{address}:{port}"
                def show_public_address():
                    public_value["address"] = full_address
                    public.config(text=f"Внешний IP: {full_address}")
                    public_copy.config(state="normal", command=lambda: copy_address(full_address, "Внешний адрес"))
                self.root.after(0, show_public_address)
            except Exception:
                self.root.after(0, lambda: public.config(text="Внешний IP: не удалось определить"))
        threading.Thread(target=fetch, daemon=True).start()

    def _network_server_port(self, profile):
        try:
            configured_port = int(profile.get("port", 25565))
        except (TypeError, ValueError):
            configured_port = 25565
        properties = Path(profile.get("folder", "")) / "server.properties"
        try:
            if properties.is_file():
                for line in properties.read_text(encoding="utf-8", errors="replace").splitlines():
                    match = re.match(r"^\s*server-port\s*=\s*(\d+)\s*$", line, re.I)
                    if match:
                        file_port = int(match.group(1))
                        if 1 <= file_port <= 65535:
                            return file_port
        except OSError:
            pass
        return configured_port if 1 <= configured_port <= 65535 else 25565

    def _network_local_ip(self):
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("8.8.8.8", 80))
            address = probe.getsockname()[0]
            probe.close()
            return address
        except OSError:
            try:
                return socket.gethostbyname(socket.gethostname())
            except OSError:
                return "не определён"

    def render_network_entry(self):
        profile = self.current()
        if not profile:
            return
        port = self._network_server_port(profile)

        viewport = tk.Frame(self.content, bg=BG)
        viewport.pack(fill="both", expand=True)
        canvas = tk.Canvas(viewport, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        body = tk.Frame(canvas, bg=BG)
        canvas_window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))

        card = tk.Frame(body, bg=PANEL, padx=20, pady=16)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="СЕТЕВОЙ ДОСТУП", bg=PANEL, fg=FG,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(
            card,
            text="Настрой подключение к Minecraft-серверу из любой точки мира через Playit.gg. Роутер и белый IP не нужны.",
            bg=PANEL, fg=MUTED, wraplength=760, justify="left"
        ).pack(anchor="w", pady=(5, 12))

        local_box = tk.Frame(card, bg=PANEL2, padx=12, pady=10)
        local_box.pack(fill="x", pady=(0, 9))
        tk.Label(local_box, text="ЛОКАЛЬНЫЙ СЕРВЕР", bg=PANEL2, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        local_ip = self._network_local_ip()
        tk.Label(local_box, text=f"Адрес внутри сети: {local_ip}:{port}",
                 bg=PANEL2, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(3, 0))
        self.network_local_status = tk.Label(
            local_box, text="Порт ещё не проверен.", bg=PANEL2, fg=MUTED,
            font=("Segoe UI", 9), wraplength=700, justify="left"
        )
        self.network_local_status.pack(anchor="w", pady=(3, 5))
        local_tools = tk.Frame(local_box, bg=PANEL2)
        local_tools.pack(fill="x")
        tk.Button(local_tools, text="Проверить локальный порт",
                  command=self.check_network_local_port, bg="#16424a", fg=FG,
                  relief="flat", padx=12, pady=7).pack(side="left", padx=(0, 7))
        self.network_firewall_status_label = tk.Label(
            local_tools, text="Windows Firewall: не проверен.", bg=PANEL2, fg=MUTED
        )
        self.network_firewall_status_label.pack(side="left", fill="x", expand=True)
        tk.Button(local_tools, text="Проверить Firewall",
                  command=self.check_windows_firewall, bg="#16424a", fg=FG,
                  relief="flat", padx=10, pady=7).pack(side="right")

        playit_box = tk.Frame(card, bg=PANEL2, padx=12, pady=10)
        playit_box.pack(fill="x", pady=(0, 9))
        tk.Label(playit_box, text="PLAYIT.GG", bg=PANEL2, fg=ACC2,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(
            playit_box,
            text=f"В панели Playit создай туннель Minecraft Java и укажи локальный адрес 127.0.0.1:{port}. "
                 "Агент нужно запускать на этом же компьютере.",
            bg=PANEL2, fg=FG, wraplength=740, justify="left"
        ).pack(anchor="w", pady=(4, 7))

        self.network_agent_status_label = tk.Label(
            playit_box, text="Агент Playit: статус не проверен.", bg=PANEL2, fg=MUTED,
            font=("Segoe UI", 9, "bold")
        )
        self.network_agent_status_label.pack(anchor="w", pady=(0, 7))

        agent_row = tk.Frame(playit_box, bg=PANEL2)
        agent_row.pack(fill="x", pady=(0, 7))
        for label, action, color in (
            ("Выбрать playit.exe", self.choose_playit_agent, "#16424a"),
            ("Запустить агент", self.start_playit_agent, BLUE),
            ("Остановить агент", self.stop_playit_agent, "#552331"),
            ("Проверить статус", self.refresh_playit_status, "#16424a"),
        ):
            tk.Button(agent_row, text=label, command=action, bg=color, fg="white",
                      relief="flat", padx=10, pady=7).pack(side="left", padx=(0, 6))

        link_row = tk.Frame(playit_box, bg=PANEL2)
        link_row.pack(fill="x", pady=(0, 8))
        tk.Button(link_row, text="Скачать Playit", command=self.open_playit_download,
                  bg="#16424a", fg=FG, relief="flat", padx=10, pady=6).pack(side="left", padx=(0, 6))
        tk.Button(link_row, text="Открыть панель Playit", command=self.open_playit_dashboard,
                  bg="#16424a", fg=FG, relief="flat", padx=10, pady=6).pack(side="left")
        tk.Label(
            playit_box,
            text="Первый запуск: открой окно агента и заверши привязку по ссылке/коду. Затем создай в панели туннель "
                 "типа Minecraft Java. Pristal-Pilot не получает пароль или секретный ключ аккаунта.",
            bg=PANEL2, fg=MUTED, wraplength=740, justify="left"
        ).pack(anchor="w", pady=(0, 8))

        tk.Label(playit_box, text="Публичный адрес Playit для игроков:", bg=PANEL2, fg=FG).pack(anchor="w")
        address_row = tk.Frame(playit_box, bg=PANEL2)
        address_row.pack(fill="x", pady=(4, 0))
        self.network_public_var = tk.StringVar(value=profile.get("playit_address", ""))
        self.network_public_entry = tk.Entry(
            address_row, textvariable=self.network_public_var, bg="#061116", fg=FG,
            insertbackground=FG, relief="flat", font=("Consolas", 10)
        )
        self.network_public_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 7))
        tk.Button(address_row, text="Сохранить", command=self.save_playit_address,
                  bg=BLUE, fg="white", relief="flat", padx=11, pady=6).pack(side="left", padx=(0, 6))
        tk.Button(address_row, text="Копировать", command=self.copy_playit_address,
                  bg="#16424a", fg=FG, relief="flat", padx=11, pady=6).pack(side="left")

        public_check_row = tk.Frame(playit_box, bg=PANEL2)
        public_check_row.pack(fill="x", pady=(8, 0))
        self.network_public_status = tk.Label(
            public_check_row, text="Внешняя проверка: адрес ещё не проверен.",
            bg=PANEL2, fg=MUTED, wraplength=570, justify="left"
        )
        self.network_public_status.pack(side="left", fill="x", expand=True)
        tk.Button(public_check_row, text="Проверить доступность из Интернета",
                  command=self.check_public_playit_address, bg="#175058", fg="white",
                  relief="flat", padx=10, pady=6).pack(side="right")
        tk.Label(
            playit_box,
            text="Разреши агенту Playit исходящие подключения в запросе Windows Defender Firewall, если он появится. При использовании туннеля обычно не нужен входящий проброс порта на роутере.",
            bg=PANEL2, fg="#ffcf8a", wraplength=740, justify="left"
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            playit_box,
            text="Для внешней проверки публичный адрес отправляется в сервис MCStatus.io; это проверяет подключение не с твоего ПК.",
            bg=PANEL2, fg=MUTED, wraplength=740, justify="left"
        ).pack(anchor="w", pady=(4, 0))

        cgnat_box = tk.Frame(card, bg=PANEL2, padx=12, pady=9)
        cgnat_box.pack(fill="x")
        tk.Label(cgnat_box, text="ДИАГНОСТИКА CGNAT", bg=PANEL2, fg="#ffcf8a",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.network_external_ip = None
        self.network_external_label = tk.Label(
            cgnat_box, text="Внешний IPv4: определяем…", bg=PANEL2, fg=FG
        )
        self.network_external_label.pack(anchor="w", pady=(3, 4))
        tk.Label(
            cgnat_box,
            text="Для проверки прямого подключения введи WAN IPv4 из статуса роутера. "
                 "Не вводи пароль роутера. Сравнение помогает определить CGNAT/двойной NAT; при Playit эта настройка не нужна.",
            bg=PANEL2, fg=MUTED, wraplength=740, justify="left"
        ).pack(anchor="w", pady=(0, 5))
        wan_row = tk.Frame(cgnat_box, bg=PANEL2)
        wan_row.pack(fill="x")
        self.network_wan_var = tk.StringVar(value=profile.get("router_wan_ip", ""))
        tk.Entry(wan_row, textvariable=self.network_wan_var, bg="#061116", fg=FG,
                 insertbackground=FG, relief="flat", font=("Consolas", 10)
                 ).pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 7))
        tk.Button(wan_row, text="Проверить CGNAT", command=self.check_cgnat,
                  bg="#16424a", fg=FG, relief="flat", padx=11, pady=6).pack(side="left")
        self.network_cgnat_status = tk.Label(
            cgnat_box, text="Сравнение ещё не выполнено.", bg=PANEL2, fg=MUTED,
            wraplength=740, justify="left"
        )
        self.network_cgnat_status.pack(anchor="w", pady=(6, 0))
        tk.Label(
            card,
            text="Прямой доступ без Playit: на роутере пробрасывается TCP-порт сервера на локальный IP компьютера, "
                 "а в Windows разрешается входящее соединение для Java. При CGNAT такой способ обычно не работает.",
            bg=PANEL, fg=MUTED, wraplength=760, justify="left"
        ).pack(anchor="w", pady=(9, 0))

        self.refresh_playit_status(profile)
        self.refresh_network_external_ip(profile)
        self.check_windows_firewall()

    def check_windows_firewall(self):
        label = getattr(self, "network_firewall_status_label", None)
        if label is None:
            return
        try:
            label.config(text="Windows Firewall: проверяем…", fg=MUTED)
        except tk.TclError:
            return
        def worker():
            try:
                command = (
                    "$profiles = Get-NetFirewallProfile; "
                    "$profiles | ForEach-Object { \"$($_.Name)=$($_.Enabled)\" }"
                )
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                result = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", command],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=8, creationflags=flags
                )
                if result.returncode != 0:
                    raise RuntimeError((result.stderr or result.stdout or "PowerShell завершился с ошибкой.").strip())
                states = []
                for line in result.stdout.splitlines():
                    if "=" in line:
                        name, value = line.strip().split("=", 1)
                        states.append(f"{name}: {'включён' if value.strip().lower() == 'true' else 'выключен'}")
                if not states:
                    raise RuntimeError("Не удалось получить состояние профилей брандмауэра.")
                message = "Windows Firewall — " + "; ".join(states)
                color = GREEN if all("включён" in item for item in states) else "#ffcf8a"
            except Exception as error:
                message = f"Windows Firewall: не удалось проверить ({error})."
                color = "#ffcf8a"
            def update():
                current_label = getattr(self, "network_firewall_status_label", None)
                if current_label is not None:
                    try:
                        if current_label.winfo_exists():
                            current_label.config(text=message, fg=color)
                    except tk.TclError:
                        pass
            self.root.after(0, update)
        threading.Thread(target=worker, daemon=True).start()

    def check_network_local_port(self):
        profile = self.current()
        if not profile:
            return
        try:
            port = self._network_server_port(profile)
            with socket.create_connection(("127.0.0.1", port), timeout=1.5):
                pass
            self.network_local_status.config(
                text=f"Порт {port} отвечает на этом компьютере. Это подтверждает локальный доступ, но не гарантирует внешний доступ.",
                fg=GREEN
            )
        except (OSError, TypeError, ValueError) as error:
            self.network_local_status.config(
                text=f"На 127.0.0.1:{self._network_server_port(profile)} нет TCP-ответа. Запусти сервер и проверь его порт. Детали: {error}",
                fg="#ff9db0"
            )

    def _find_playit_agent(self, profile):
        candidates = []
        configured = profile.get("playit_exe")
        if configured:
            candidates.append(Path(configured).expanduser())
        for command in ("playit.exe", "playit"):
            located = shutil.which(command)
            if located:
                candidates.append(Path(located))
        candidates.extend([
            Path.home() / "Downloads" / "playit-windows-x86_64.exe",
            Path.home() / "Downloads" / "playit.exe",
            Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Programs" / "Playit.gg" / "playit.exe",
            Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "Playit.gg" / "playit.exe",
            DATA / "playit" / "playit-windows-x86_64.exe",
        ])
        for candidate in candidates:
            try:
                if candidate.is_file() and candidate.suffix.lower() == ".exe":
                    return candidate.resolve()
            except OSError:
                continue
        return None

    def choose_playit_agent(self):
        profile = self.current()
        if not profile:
            return
        selected = filedialog.askopenfilename(
            title="Выберите официальный файл Playit для Windows",
            filetypes=[("Playit agent", "*.exe"), ("Все файлы", "*.*")]
        )
        if not selected:
            return
        path = Path(selected)
        if path.suffix.lower() != ".exe":
            messagebox.showerror("Playit", "Выбери исполняемый EXE-файл агента Playit.")
            return
        profile["playit_exe"] = str(path)
        self.save()
        self.refresh_playit_status(profile)
        messagebox.showinfo("Playit", "Путь к агенту сохранён для этого профиля.")

    def _playit_process_status(self, profile):
        proc = self.playit_processes.get(profile.get("id"))
        if proc is not None:
            try:
                if proc.poll() is None:
                    return True, "Агент запущен из Pristal-Pilot."
            except OSError:
                pass
            self.playit_processes.pop(profile.get("id"), None)
        if psutil is not None:
            try:
                for process in psutil.process_iter(["name"]):
                    name = (process.info.get("name") or "").lower()
                    if name in ("playit.exe", "playitd.exe", "playit-agent.exe", "playit-windows-x86_64.exe"):
                        return True, "Обнаружен отдельно запущенный агент/служба Playit."
            except (OSError, psutil.Error):
                pass
        return False, "Агент Playit не обнаружен."

    def refresh_playit_status(self, _profile=None):
        profile = self.current()
        if not profile:
            return
        running, message = self._playit_process_status(profile)
        label = getattr(self, "network_agent_status_label", None)
        if label is not None:
            try:
                if label.winfo_exists():
                    label.config(text=f"Статус агента: {message}",
                                 fg=GREEN if running else MUTED)
            except tk.TclError:
                pass

    def start_playit_agent(self):
        profile = self.current()
        if not profile:
            return
        running, message = self._playit_process_status(profile)
        if running:
            messagebox.showinfo("Playit", message + "\nПроверь, что туннель Minecraft Java создан и включён в панели Playit.")
            self.refresh_playit_status(profile)
            return
        executable = self._find_playit_agent(profile)
        if executable is None:
            open_download = messagebox.askyesno(
                "Playit не найден",
                "Сначала скачай официальный Windows-агент Playit. После скачивания выбери файл playit-windows-x86_64.exe.\n\nОткрыть страницу загрузки?"
            )
            if open_download:
                self.open_playit_download()
            return
        profile["playit_exe"] = str(executable)
        self.save()
        try:
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
            proc = subprocess.Popen(
                [str(executable)], cwd=str(executable.parent),
                creationflags=flags, close_fds=True
            )
            self.playit_processes[profile["id"]] = proc
            self.root.after(1200, lambda p=profile: self.refresh_playit_status(p))
            messagebox.showinfo(
                "Playit запущен",
                "Агент открыт в отдельном окне. При первом запуске заверши привязку по ссылке/коду в окне агента, "
                "затем создай в панели туннель Minecraft Java на 127.0.0.1:" + str(self._network_server_port(profile)) + "."
            )
        except OSError as error:
            messagebox.showerror("Не удалось запустить Playit", str(error))
        self.refresh_playit_status(profile)

    def stop_playit_agent(self):
        profile = self.current()
        if not profile:
            return
        proc = self.playit_processes.get(profile.get("id"))
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
                self.playit_processes.pop(profile.get("id"), None)
                messagebox.showinfo("Playit", "Агент, запущенный из Pristal-Pilot, остановлен.")
            except (OSError, subprocess.TimeoutExpired) as error:
                messagebox.showerror("Playit", f"Не удалось корректно остановить агент: {error}")
        else:
            messagebox.showinfo(
                "Playit",
                "Этот агент запущен отдельно как служба или через трей Playit. Останови его через значок Playit.gg рядом с часами Windows."
            )
        self.refresh_playit_status(profile)

    def open_playit_download(self):
        webbrowser.open("https://playit.gg/download/windows")

    def open_playit_dashboard(self):
        webbrowser.open("https://playit.gg/")

    def save_playit_address(self):
        profile = self.current()
        if not profile:
            return
        address = self.network_public_var.get().strip()
        if address and ("://" in address or any(ch.isspace() for ch in address) or "/" in address):
            messagebox.showerror(
                "Публичный адрес",
                "Введи адрес как его показывает Playit, например example.joinmc.link или example.ply.gg:12345 — без https:// и без пути."
            )
            return
        profile["playit_address"] = address
        self.save()
        if hasattr(self, "network_public_status"):
            self.network_public_status.config(text="Адрес сохранён." if address else "Публичный адрес очищен.",
                                              fg=GREEN if address else MUTED)

    def copy_playit_address(self):
        profile = self.current()
        if not profile:
            return
        address = self.network_public_var.get().strip()
        if not address:
            messagebox.showinfo("Публичный адрес", "Сначала вставь адрес Playit и нажми «Сохранить».")
            return
        self.copy_text(address, "Публичный адрес Playit")

    def refresh_network_external_ip(self, profile):
        profile_id = profile.get("id")
        def worker():
            try:
                request = urllib.request.Request(
                    "https://api.ipify.org",
                    headers={"User-Agent": "Pristal-Pilot network diagnostics"}
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    address = response.read().decode("ascii").strip()
                def update():
                    current = self.current()
                    label = getattr(self, "network_external_label", None)
                    if current and current.get("id") == profile_id and label is not None:
                        self.network_external_ip = address
                        try:
                            if label.winfo_exists():
                                label.config(text=f"Внешний IPv4: {address}")
                        except tk.TclError:
                            pass
                self.root.after(0, update)
            except Exception:
                def failed():
                    current = self.current()
                    label = getattr(self, "network_external_label", None)
                    if current and current.get("id") == profile_id and label is not None:
                        try:
                            if label.winfo_exists():
                                label.config(text="Внешний IPv4: не удалось определить")
                        except tk.TclError:
                            pass
                self.root.after(0, failed)
        threading.Thread(target=worker, daemon=True).start()

    def check_cgnat(self):
        wan_text = self.network_wan_var.get().strip()
        if not wan_text:
            self.network_cgnat_status.config(
                text="Открой статус WAN/Internet в настройках роутера и введи его WAN IPv4. Пароль роутера не нужен.",
                fg="#ffcf8a"
            )
            return
        try:
            wan = ipaddress.ip_address(wan_text)
            if wan.version != 4:
                self.network_cgnat_status.config(
                    text="Указан IPv6. Для сравнения с внешним IPv4 введи WAN IPv4 из роутера; Playit работает без этой настройки.",
                    fg="#ffcf8a"
                )
                return
            self.current()["router_wan_ip"] = wan_text
            self.save()
            external = ipaddress.ip_address(self.network_external_ip) if self.network_external_ip else None
            shared_range = ipaddress.ip_network("100.64.0.0/10")
            private_ranges = (
                ipaddress.ip_network("10.0.0.0/8"),
                ipaddress.ip_network("172.16.0.0/12"),
                ipaddress.ip_network("192.168.0.0/16"),
            )
            if wan in shared_range:
                result = "WAN находится в диапазоне 100.64.0.0/10 — это признак CGNAT провайдера. Прямой входящий порт обычно не заработает; используй Playit."
                color = "#ff9db0"
            elif any(wan in network for network in private_ranges):
                result = "WAN роутера приватный. Возможен двойной NAT или CGNAT у провайдера; обычный проброс на одном роутере может быть недостаточен. Playit обходит это ограничение."
                color = "#ffcf8a"
            elif external and wan == external:
                result = "WAN IPv4 совпадает с внешним IPv4. Похоже, у роутера есть публичный IPv4; для прямого доступа всё равно нужны проброс TCP-порта и правило брандмауэра."
                color = GREEN
            elif external and wan != external:
                result = f"WAN IPv4 ({wan}) не совпадает с внешним IPv4 ({external}). Вероятен ещё один NAT, CGNAT или промежуточный шлюз провайдера. Playit — более простой вариант."
                color = "#ffcf8a"
            else:
                result = "WAN IPv4 выглядит публичным, но внешний адрес пока не определён. Повтори проверку после определения внешнего IPv4."
                color = MUTED
            self.network_cgnat_status.config(text=result, fg=color)
        except ValueError:
            self.network_cgnat_status.config(text="Некорректный IP-адрес. Введи WAN IPv4, например 203.0.113.10.", fg="#ff9db0")

    def check_public_playit_address(self):
        profile = self.current()
        if not profile:
            return
        address = self.network_public_var.get().strip()
        if not address:
            messagebox.showinfo("Проверка из Интернета", "Сначала вставь публичный адрес из панели Playit и сохрани его.")
            return
        if "://" in address or "/" in address or any(ch.isspace() for ch in address):
            messagebox.showerror("Проверка из Интернета", "Введи только хост или хост:порт, без https:// и пути.")
            return
        profile_id = profile.get("id")
        self.network_public_status.config(text="Проверяем публичный адрес через MCStatus.io…", fg=MUTED)
        def worker():
            try:
                from urllib.parse import quote
                encoded = quote(address, safe=":.-[]")
                url = f"https://api.mcstatus.io/v2/status/java/{encoded}?query=false&timeout=5"
                request = urllib.request.Request(
                    url, headers={"User-Agent": "Pristal-Pilot network check"}
                )
                with urllib.request.urlopen(request, timeout=12) as response:
                    data = json.loads(response.read().decode("utf-8"))
                online = data.get("online") is True
                players = data.get("players") or {}
                version_data = data.get("version") or {}
                version = version_data.get("name", "") if isinstance(version_data, dict) else str(version_data)
                latency = data.get("latency")
                if online:
                    detail = f"Сервер доступен извне. Игроков: {players.get('online', '?')}/{players.get('max', '?')}."
                    if version:
                        detail += f" Версия: {version}."
                    if latency is not None:
                        detail += f" Задержка проверки: {latency} мс."
                    color = GREEN
                else:
                    detail = "Внешняя проверка не смогла подключиться. Проверь, что Paper/Forge и агент Playit запущены, а туннель создан и направлен на правильный порт."
                    color = "#ff9db0"
            except Exception as error:
                detail = f"Проверка не удалась: {error}"
                color = "#ffcf8a"
            def update():
                current = self.current()
                label = getattr(self, "network_public_status", None)
                if current and current.get("id") == profile_id and label is not None:
                    try:
                        if label.winfo_exists():
                            label.config(text=detail, fg=color)
                    except tk.TclError:
                        pass
            self.root.after(0, update)
        threading.Thread(target=worker, daemon=True).start()

    def check_updates(self):
        # Проверка запускается и с главного экрана, где консольного виджета нет.
        self.root.after(0, lambda: self._set_update_button_state(True))
        threading.Thread(target=self._check_updates_worker, daemon=True).start()

    def _set_update_button_state(self, checking):
        # Не обращаемся к уже уничтоженным элементам интерфейса.
        if getattr(self, "root", None) is None:
            return
        if checking:
            self.root.title("Pristal-Pilot by MrSkrenh — проверка обновлений")
        else:
            self.root.title("Pristal-Pilot by MrSkrenh")

    def _check_updates_worker(self):
        try:
            request = urllib.request.Request(
                GITHUB_RELEASE_API,
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": "Pristal-Pilot-Updater"}
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                release = json.loads(response.read().decode("utf-8"))
            latest = release.get("tag_name", "").lstrip("v")
            current_parts = tuple(int(x) for x in APP_VERSION.split("."))
            latest_parts = tuple(int(x) for x in latest.split("."))
            if latest_parts <= current_parts:
                self.root.after(0, lambda: messagebox.showinfo(
                    "Обновления", f"У вас актуальная версия Pristal-Pilot ({APP_VERSION})."))
                self.root.after(0, lambda: self._set_update_button_state(False))
                return
            asset = next((a for a in release.get("assets", [])
                          if a.get("name") == "Pristal-Pilot-Setup.exe"), None)
            if not asset:
                raise RuntimeError("В последнем релизе не найден Pristal-Pilot-Setup.exe.")
            notes = release.get("body") or "Список изменений не опубликован."
            self.root.after(0, lambda: self._offer_update(latest, asset, notes))
            self.root.after(0, lambda: self._set_update_button_state(False))
        except Exception as error:
            self.root.after(0, lambda err=str(error): messagebox.showerror(
                "Проверка обновлений", f"Не удалось проверить обновления:\n{err}"))
            self.root.after(0, lambda: self._set_update_button_state(False))

    def _offer_update(self, version, asset, notes):
        if not messagebox.askyesno(
            "Доступно обновление",
            f"Доступна версия {version} (установлена {APP_VERSION}).\n\n"
            f"{notes[:1800]}\n\nСкачать и установить обновление сейчас?"
        ):
            return
        threading.Thread(target=self._download_and_install, args=(asset,), daemon=True).start()

    def _download_and_install(self, asset):
        try:
            url = asset.get("browser_download_url")
            if not url or not url.startswith("https://github.com/"):
                raise RuntimeError("Ссылка на установщик недействительна.")
            self.root.after(0, lambda: self.log("Скачиваем обновление…"))
            target = Path(tempfile.gettempdir()) / "Pristal-Pilot-Update.exe"
            request = urllib.request.Request(url, headers={"User-Agent": "Pristal-Pilot-Updater"})
            digest = hashlib.sha256()
            with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
            expected = asset.get("digest")
            if expected and expected.startswith("sha256:"):
                if digest.hexdigest().lower() != expected.split(":", 1)[1].lower():
                    target.unlink(missing_ok=True)
                    raise RuntimeError("Контрольная сумма установщика не совпала. Обновление отменено.")
            self.root.after(0, lambda: self.log("Загрузка завершена. Подготавливаем установку…"))
            # A detached helper waits for this process to exit, installs silently, then relaunches the app.
            helper = Path(tempfile.gettempdir()) / "pristal_pilot_update.cmd"
            pid = os.getpid()
            exe = str(Path(sys.executable))
            helper.write_text(
                "@echo off\r\n"
                f":waitloop\r\ntasklist /FI \"PID eq {pid}\" 2>NUL | find \"{pid}\" >NUL\r\n"
                "if not errorlevel 1 (timeout /t 1 /nobreak >NUL & goto waitloop)\r\n"
                f"start /wait \"\" \"{target}\" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART\r\n"
                f"if exist \"{exe}\" start \"\" \"{exe}\"\r\n"
                "del \"%~f0\"\r\n",
                encoding="utf-8"
            )
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen(["cmd.exe", "/c", str(helper)], creationflags=creationflags,
                             close_fds=True)
            self.root.after(0, self.root.destroy)
        except Exception as error:
            self.root.after(0, lambda err=str(error): messagebox.showerror(
                "Ошибка обновления", f"Не удалось установить обновление:\n{err}"))

    def close(self):
        active = [p["name"] for p in self.items if self.running(p)]
        if active and not messagebox.askyesno(
            "Работающие серверы",
            "Активны: " + ", ".join(active) +
            ". Закрытие панели не остановит Java-процессы. Выйти?"
        ):
            return
        self.root.destroy()


if __name__ == "__main__":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()
