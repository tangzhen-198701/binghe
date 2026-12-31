import sys
from copy import deepcopy
import json
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import END, Canvas, Text, Tk, Toplevel, messagebox, ttk

from device import Vision, crop
from connection_modes import Target, LABELS, HINTS, USB_CHANNELS, available_targets, login_routes
from sgbh_ui.task_board import TaskBoard, UI_FONT, BLUE, INK, MUTED, PAPER, WHITE
from browser_connection import BrowserConnection as BrowserWindow, CaptureTimeout, PageLoading, LoginRequired
from scheduler.timing import in_window
from game_packs.sgbh.policies.cultivation import load_preferences
from game_packs.sgbh.policies.gameplay import DEFAULT_LOOT, BUILDING_ORDER, CAMPAIGN_POLL, MARCH_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, WORK_POLL, current_rules, DEFAULT_CARAVAN_LEVEL_LEAD, MIN_BUILD_MINUTES, TASK_OPTIONS, load_rules, rule_session
from infrastructure.diagnostics import configure, diagnose
logger = configure(Path(__file__).resolve().parents[3] / "logs")
from PIL import Image, ImageTk
from sgbh_ui.desktop_runtime import DesktopExecutor
from game_packs.sgbh.execution.runner import validate

os.chdir(Path(__file__).resolve().parents[3])
root = Path("profiles")
root.mkdir(exist_ok=True)
file = root / "tasks.json"
vision = Vision(root)
names = [
    "烽火台·山贼",
    "烽火台·流寇",
    "烽火台·流民",
    "烽火台·采矿",
    "烽火台·领奖",
    "贼寇",
    "山贼",
]


def defaults():
    return [
        dict(
            name=n,
            enabled=False,
            priority=i + 1,
            limit=20,
            keep=30,
            paid=i in (0, 1, 5, 6),
            steps=[],
            **{"return": []},
        )
        for i, n in enumerate(names)
    ]


def save(tasks):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf8")
    # Windows scanners may briefly lock a recently written profile.
    for attempt in range(6):
        try:
            tmp.replace(file)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


class CaptureCancelled(Exception):
    """User dismissed capture without changing the profile."""


def selection_box(start, end, scale, width, height):
    x1, x2 = sorted(max(0, min(width, round(x / scale))) for x in (start[0], end[0]))
    y1, y2 = sorted(max(0, min(height, round(y / scale))) for y in (start[1], end[1]))
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    return [x1, y1, x2 - x1, y2 - y1]


def select(parent, im, title):
    # Keep the picker independent of device native libraries and the main Tk interpreter.
    import subprocess
    import sys
    import tempfile
    with tempfile.TemporaryDirectory(prefix="ice-capture-") as directory:
        source = Path(directory) / "source.png"
        target = Path(directory) / "result.json"
        Image.fromarray(im[:, :, ::-1]).save(source)
        process = subprocess.Popen([
            sys.executable, str(Path(__file__).resolve().parents[1] / "capture_picker.py"),
            str(source), str(target), title,
        ])
        from tkinter import BooleanVar
        finished = BooleanVar(parent, value=False)
        def check():
            if process.poll() is None:
                parent.after(80, check)
            else:
                finished.set(True)
        parent.after(80, check)
        parent.capture_active = True
        try:
            parent.wait_variable(finished)
            if process.returncode != 0 or not target.exists():
                raise RuntimeError("截图选区窗口异常退出，主程序已保留，请查看启动日志")
            result = json.loads(target.read_text(encoding="utf8"))
            if result is None:
                raise CaptureCancelled("已取消采集")
            crop(im, result)
            return result
        finally:
            parent.capture_active = False
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


class PlanExecutor(DesktopExecutor):
    """Bind the shared executor to the desktop profile and optional report writer."""

    def __init__(self, events):
        super().__init__(events, profiles=root, vision=vision)


class App(PlanExecutor):
    def __init__(self, win):
        self.win = win
        win.title("冰河助手   /   MaaFramework")
        self.tasks = (
            json.loads(file.read_text(encoding="utf8")) if file.exists() else defaults()
        )
        self.phone = None
        self.connected_target = None
        self.connected_usb = None
        self.login_return = Target.VISIBLE
        super().__init__(queue.Queue())
        self.running = False
        self.snapshot_window = None
        self._snapshot_frame = None
        win.title("冰河助手")
        win.configure(bg=PAPER)
        style = ttk.Style(win)
        if sys.platform == "darwin" and "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Title.TCheckbutton",background=WHITE,foreground=INK,font=(UI_FONT,11,"bold"))
        style.configure("Choice.TCheckbutton",background=WHITE,foreground=INK,font=(UI_FONT,10))
        style.configure("Action.TButton",font=(UI_FONT,10),padding=(8,5))
        self.report = next((t for t in self.tasks if t["name"]=="贼寇"),None)
        if self.report is None:
            self.report = defaults()[5]
            self.tasks.append(self.report)
        self.report.update(raid3=True, continuous=True, paid=True, use_free_slot=True)
        self.report.setdefault("initial_formation", True)
        try:
            policy = load_rules()
        except RuntimeError as error:
            self.events.put(str(error))
            policy = None

        def button(row,text,command,side="left"):
            b = ttk.Button(row,text=text,command=command,style="Action.TButton",width=0)
            b.pack(side=side,padx=3)
            return b

        def combo(row,choices,width):
            b = ttk.Combobox(row,values=choices,state="readonly",width=width)
            b.current(0)
            b.pack(side="left",padx=4)
            return b

        def strip(parent, color=PAPER, **kw):
            r = tk.Frame(parent,bg=color)
            r.pack(fill="x",**kw)
            return r

        body = tk.Frame(win,bg=PAPER,padx=16,pady=14)
        body.pack(fill="both",expand=True)
        top = strip(body,pady=(0,14))
        self.heading = tk.Label(top,bg=PAPER,fg=INK,font=(UI_FONT,15,"bold"))
        self.heading.pack(side="left")
        button(top,"运行设置",self.open_settings,"right")
        button(top,"多账号轮转",self.open_rotation,"right")
        button(top,"武将培养",self.open_heroes,"right")

        self.settings = dialog = Toplevel(win)
        dialog.withdraw()
        dialog.title("运行设置")
        dialog.protocol("WM_DELETE_WINDOW",dialog.withdraw)
        options = ttk.Frame(dialog,padding=16)
        options.pack(fill="both",expand=True)
        def row():
            r = ttk.Frame(options)
            r.pack(fill="x",pady=5)
            return r
        guide = row()
        choose = ttk.Menubutton(guide, text="按登录方式选入口")
        choose.pack(side="left")
        menu = tk.Menu(choose, tearoff=False)
        choose.configure(menu=menu)
        for label, route in login_routes(sys.platform).items():
            menu.add_command(label=f"{label}  →  {LABELS[route.mode]}",
                             command=lambda choice=route: self.apply_route(choice))
        ttk.Label(guide, text="仅推荐连接方式，登录后请核对区服和角色。", foreground=MUTED).pack(side="left", padx=6)
        r = row()
        ttk.Label(r,text="连接模式").pack(side="left")
        self.targets = available_targets(sys.platform)
        self.target = combo(r,[LABELS[mode] for mode in self.targets],15)
        hint_row = row()
        self.mode_hint = ttk.Label(hint_row, foreground=MUTED, wraplength=420)
        self.mode_hint.pack(anchor="w")
        self.usb_options = ttk.Frame(hint_row)
        ttk.Label(self.usb_options, text="手机入口").pack(side="left")
        self.usb_channel = combo(self.usb_options, list(USB_CHANNELS), 13)
        self.usb_channel.bind("<<ComboboxSelected>>", self.update_usb)
        self.package_label = ttk.Label(self.usb_options, text="游戏包名")
        self.package_entry = ttk.Entry(self.usb_options, width=25)
        self.package_entry.bind("<KeyRelease>", self.update_usb)
        saved_usb = self.report.get("usb_preview")
        if isinstance(saved_usb, dict) and saved_usb.get("channel") in USB_CHANNELS:
            self.usb_channel.set(saved_usb["channel"])
            if isinstance(saved_usb.get("package"), str):
                self.package_entry.insert(0, saved_usb["package"])
        self.mode_file = root / "connection-mode.txt"
        saved = self.mode_file.read_text(encoding="utf8").strip() if self.mode_file.exists() else ""
        saved_mode = Target.from_saved(saved)
        self.choose_target(saved_mode if saved_mode in self.targets else Target.VISIBLE)
        self.target.bind("<<ComboboxSelected>>",self.select_mode)
        self.select_mode()
        ttk.Label(r,text="空闲复查（分钟）").pack(side="left",padx=(10,0))
        self.interval = combo(r,[1,5,10,30,60],5)
        self.interval.set(str(self.report.get("interval",1)))
        self.build_reserve_floor = policy.build_speed_reserve_minutes if policy else MIN_BUILD_MINUTES
        self.fields = {}
        for pair in ((("limit","流寇每日上限"),("keep","预留体力")),
                     (("start","流寇开始体力"),("speed_reserve","建造加速保留（分钟）"))):
            r = row()
            for k,title in pair:
                ttk.Label(r,text=title).pack(side="left")
                box = ttk.Entry(r,width=7)
                box.pack(side="left",padx=(4,14))
                self.fields[k] = box
        r = row()
        ttk.Label(r,text="奏报时段（留空全天）").pack(side="left")
        self.window = ttk.Entry(r,width=14)
        self.window.pack(side="left",padx=4)
        ttk.Label(r,text="流寇按推荐战力调兵").pack(side="left")
        self.build_refill = ttk.Checkbutton(row(),text="升级建筑时是否默认一键补齐所有资源")
        self.build_refill.pack(side="left")
        refill = self.report.get("build_refill",policy.build_refill if policy else False)
        self.build_refill.state(["!alternate","selected" if refill is True else "!selected"])
        r = row()
        button(r,"查看玩法规则",self.show_rules)
        button(r,"研究顺序",lambda: self.research_settings(dialog))
        button(r,"保存设置",lambda:(self.commit(),dialog.withdraw()),"right")

        diagnostics = row()
        ttk.Label(diagnostics,text="设备连接 / 旧网页目录预览").pack(side="left")
        self.resume_button = button(diagnostics,"登录完成",self.resume_background,"right")
        self.login_button = button(diagnostics,"打开登录窗口",self.open_login,"right")
        button(diagnostics,"连接游戏",self.connect,"right")

        bar = strip(body)
        bar.pack_configure(side="bottom",pady=(10,0))
        self.info = tk.Label(bar,bg=PAPER,fg=MUTED,font=(UI_FONT,10))
        self.info.pack(side="left")
        self.start_button = tk.Button(bar,text="选择账号执行",command=self.open_rotation,
                                     bg=PAPER if sys.platform == "darwin" else BLUE,
                                     fg=BLUE if sys.platform == "darwin" else WHITE,
                                     activebackground="#0d5563",activeforeground=WHITE,
                                     relief="flat",bd=0,padx=22,pady=6,cursor="hand2",
                                     font=(UI_FONT,11,"bold"))
        self.start_button.pack(side="right",padx=(8,0))
        self.stop_button = button(bar,"停止 (Esc)",self.stop_all,"right")
        self.scan_button = button(bar,"扫描奏报",lambda:self.run(True,scan=True),"right")
        self.preview_button = button(bar,"只读预览",lambda:self.run(True),"right")
        main = tk.Frame(body,bg=PAPER)
        main.pack(fill="both",expand=True)
        main.columnconfigure(0,weight=0)
        main.columnconfigure(1,weight=1)
        main.rowconfigure(1,weight=1)
        left = tk.Frame(main,bg=PAPER)
        left.grid(row=0,column=0,sticky="ew",pady=(0,8),padx=(0,14))
        tk.Label(left,text="执行顺序",bg=PAPER,fg=INK,font=(UI_FONT,11,"bold")).pack(side="left")
        tk.Label(left,text="拖动左侧手柄排序",bg=PAPER,fg=MUTED).pack(side="right")
        default_lead = policy.caravan_min_level_lead if policy else DEFAULT_CARAVAN_LEVEL_LEAD
        viewport = tk.Frame(main, bg=PAPER)
        viewport.grid(row=1, column=0, sticky="nsew", padx=(0,14))
        canvas = Canvas(viewport, bg=PAPER, highlightthickness=0)
        scrollbar = ttk.Scrollbar(viewport, command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        self.board = TaskBoard(canvas, self.report.get("desktop_plan"),
                               policy.task_order if policy else tuple(TASK_OPTIONS), self.save_plan,
                               self.report.get("caravan_min_level_lead", default_lead),
                               self.report.get("desktop_poll"), policy.building_order if policy else BUILDING_ORDER,
                               self.report.get("caravan_loot_qualities", policy.caravan_loot_qualities if policy else DEFAULT_LOOT))
        window = canvas.create_window(0, 0, anchor="nw", window=self.board)
        self.board.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        def scroll_tasks(event):
            if str(event.widget).startswith(str(viewport)) and self.board.winfo_height() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        win.bind("<MouseWheel>", scroll_tasks, add="+")
        self.board.update_idletasks()
        canvas.configure(width=max(self.board.winfo_reqwidth(), int(282*win.winfo_fpixels("1i")/72)),
                         height=min(self.board.winfo_reqheight(), max(390, win.winfo_screenheight()-335)))
        right = tk.Frame(main,bg=PAPER)
        right.grid(row=0,column=1,sticky="ew",pady=(0,8))
        tk.Label(right,text="运行日志",bg=PAPER,fg=INK,font=(UI_FONT,11,"bold")).pack(side="left")
        for title,command in (("最近截图",self.show_snapshot),("玩法规则",self.show_rules),
                              ("最大化检测",self.check_maximized)):
            tk.Button(right,text=title,fg=BLUE,bg=PAPER,cursor="hand2",command=command,
                      relief="flat",bd=0,padx=6).pack(side="right")
        panel = tk.Frame(main,bg="#142b3d")
        panel.grid(row=1,column=1,sticky="nsew",pady=(0,7))
        scroll = ttk.Scrollbar(panel)
        scroll.pack(side="right",fill="y")
        self.log = Text(panel,width=43,height=14,wrap="char",relief="flat",bg="#142b3d",fg="#d1ece6",
                        padx=12,pady=12,spacing3=4,font=(UI_FONT,9),yscrollcommand=scroll.set)
        scroll.config(command=self.log.yview)
        self.log.pack(fill="both",expand=True)
        self.show()
        self.show_flow()
        win.update_idletasks()
        win.minsize(win.winfo_reqwidth(),win.winfo_reqheight())
        self.events.put(HINTS[self.mode])
        if sys.platform == "darwin":
            from shutil import which
            if not which("node") or not Path("packages/device/node_modules/playwright-core").is_dir():
                self.events.put("使用网页模式前，请在项目目录运行 bash start.command --web-setup。")
            self.events.put("Mac 请先做只读检查，核对截图、文字读数和角色后再执行。")
        if self.mode.runs_tasks:
            self.events.put("勾选任务后点击「选择账号执行」，在轮转面板登录并选择一个或多个账号。")
        self.events.put("轮询到点会等整轮结束。启用同盟任务时，取消自动同盟战争将停止游戏内自动集结。")
        if win.winfo_screenwidth() >= 1600:
            win.geometry("-12+24")
        if os.environ.get("ICE_RECOVERY") == "1":
            self.events.put("上次进程异常退出，已恢复空闲窗口。任务未重试，请核对行军队列和体力。")
        win.bind("<Escape>", lambda e: self.stop_all())
        win.report_callback_exception = self.on_error
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Destroy>",self._cancel_poll,add="+")
        self._poll_timer = None
        self.poll()

    def _cancel_poll(self,event):
        if event.widget is self.win and self._poll_timer:
            self.win.after_cancel(self._poll_timer)
            self._poll_timer = None

    def research_settings(self, parent):
        from game_packs.sgbh.policies.gameplay import RULES_PATH, RESEARCH_ORDER, save_research_order
        try:
            original = RULES_PATH.read_bytes()
            order = load_rules().research_order
        except (OSError, RuntimeError) as exc:
            messagebox.showerror("研究顺序", str(exc), parent=parent)
            return
        window = Toplevel(parent)
        window.title("太学院研究顺序")
        window.transient(parent)
        ttk.Label(window, text="拖动分类排序，优先研究最上方的分类。下一次启动任务时生效。").pack(padx=14, pady=12)
        box = tk.Listbox(window, height=3, exportselection=False)
        box.pack(fill="x", padx=14)
        def fill(values):
            box.delete(0, END)
            box.insert(END, *values)
        def drag(event):
            if box.curselection():
                i, j = box.curselection()[0], box.nearest(event.y)
                if i != j:
                    value = box.get(i)
                    box.delete(i)
                    box.insert(j, value)
                    box.selection_clear(0, END)
                    box.selection_set(j)
            return "break"
        def save():
            try:
                save_research_order(RULES_PATH, original, box.get(0, END))
            except (RuntimeError, OSError, ValueError) as exc:
                messagebox.showerror("研究顺序", str(exc), parent=window)
                return
            window.destroy()
            self.show_rules()
        box.bind("<B1-Motion>", drag)
        fill(order)
        ttk.Button(window, text="恢复默认", command=lambda: fill(RESEARCH_ORDER)).pack(side="left", padx=14, pady=12)
        ttk.Button(window, text="保存", command=save).pack(side="right", padx=14, pady=12)
        window.grab_set()

    def show_rules(self):
        try:
            rules = load_rules()
            rules = rules.for_task({"build_refill": self.build_refill.instate(["selected"]),
                                    "caravan_loot_qualities": self.board.loot_selection(),
                                    "caravan_min_level_lead": self.board.lead_value()})
            preferences = load_preferences()
        except RuntimeError as error:
            self.events.put(str(error))
            return
        self.events.put(("下一次任务 · " if self.running else "") + rules.summary())
        self.events.put(preferences.summary())

    def on_error(self, cls, error, tb):
        if isinstance(error, CaptureCancelled):
            self.events.put("已取消采集，配置未改变")
            return
        logger.error("界面操作失败", exc_info=(cls, error, tb))
        hint = diagnose(type(error).__name__ + " " + str(error))
        self.events.put("错误：" + str(error) + "；" + hint)
        messagebox.showerror("操作失败", str(error) + "\n\n" + hint + "\n详细日志：logs/errors.log")

    def close(self):
        if getattr(self.win, "capture_active", False):
            self.events.put("请先关闭截图框选窗口")
            return
        self.stop.set()
        if self.running:
            self.win.after(200, self.close)
        else:
            if self.phone is not None and hasattr(self.phone, "close"):
                self.phone.close()
            self.win.destroy()

    def poll(self):
        while not self.events.empty():
            msg = self.events.get()
            if isinstance(msg, LoginRequired):
                self.clear_snapshot()
                if self.phone is not None:
                    self.phone.latest_frame = None
                msg = "网页登录状态待确认，任务已暂停。请点击「打开登录窗口」检查。"
            if isinstance(msg,tuple):
                name,status = msg
                self.board.status[name].configure(text=status,fg=BLUE)
                continue
            if msg is None:
                self.set_running(False)
                msg = "已停止"
            logger.info(msg)
            self.log.insert(END, time.strftime("%H:%M:%S  ") + msg + "\n")
            self.log.see(END)
        if self.snapshot_window is not None and self.snapshot_window.winfo_exists():
            self.refresh_snapshot()
        if self._poll_timer:
            self.win.after_cancel(self._poll_timer)
        self._poll_timer = self.win.after(150, self.poll)

    def clear_snapshot(self):
        if self.connected_target == Target.USB and self.phone is not None:
            self.phone.latest_frame = None
        if self.snapshot_window is not None and self.snapshot_window.winfo_exists():
            self.snapshot_window.destroy()
        self.snapshot_window = self._snapshot_frame = None

    def latest_snapshot(self):
        if self.mode == Target.USB and self.connected_usb != self.usb_choice():
            return None
        if self.connected_target == self.mode and (self.mode.runs_tasks or self.mode.preview_only):
            return getattr(self.phone, "latest_frame", None)

    def refresh_snapshot(self):
        """Render only new, completed frames. Never compete with the task for a capture."""
        latest = self.latest_snapshot()
        if latest is None or latest is self._snapshot_frame:
            return
        self._snapshot_frame = latest
        stamp, pixels = latest
        image = Image.fromarray(pixels[:,:,::-1])
        image.thumbnail((540, max(300,self.win.winfo_screenheight()-150)),Image.Resampling.LANCZOS)
        window = self.snapshot_window
        window.title(f"{LABELS[self.mode]} · {stamp} · {pixels.shape[1]}×{pixels.shape[0]}")
        window.photo = ImageTk.PhotoImage(image,master=window)
        window.picture.configure(image=window.photo)

    def show_snapshot(self):
        if not self.latest_snapshot():
            self.events.put("暂无当前连接的画面，请先点击「只读预览」。")
            return
        window = self.snapshot_window
        if window is None or not window.winfo_exists():
            window = self.snapshot_window = Toplevel(self.win)
            window.protocol("WM_DELETE_WINDOW", self.clear_snapshot)
            window.picture = ttk.Label(window)
            window.picture.pack()
            if self.mode.preview_only:
                ttk.Button(window, text="重新取图", command=self.preview_window).pack(pady=5)
            else:
                ttk.Label(window, text="随任务取图更新，标题时间为最近成功取图时间").pack(pady=5)
            self._snapshot_frame = None
        self.refresh_snapshot()
        window.lift()

    def task(self):
        return self.report

    def open_settings(self):
        self.idle()
        self.settings.deiconify()
        self.settings.lift()

    def show(self):
        t = self.task()
        self.window.delete(0, END)
        self.window.insert(0, t.get("window", ""))
        for k, b in self.fields.items():
            b.delete(0, END)
            value = t.get(k, 0)
            b.insert(0, max(self.build_reserve_floor, value) if k == "speed_reserve" else value)

    def show_flow(self):
        count = len(self.board.selected()) + int(bool(self.board.poll.selection()))
        self.info.configure(text=f"已选 {count} / 6 项" if not self.running else "执行中")
        idle = not self.running
        enabled = idle and self.mode.runs_tasks
        self.preview_button.configure(text="旧目录预览" if self.mode.runs_tasks else "只读预览")
        self.scan_button.configure(text="旧目录扫描奏报" if self.mode.runs_tasks else "扫描奏报")
        self.start_button.configure(state="normal" if enabled else "disabled")
        self.preview_button.state(["!disabled"] if idle and
                                  (enabled or self.mode.preview_only) else ["disabled"])
        self.scan_button.state(["!disabled"] if enabled and
                               self.board.checks["任务奏报"].instate(["selected"]) else ["disabled"])
        self.login_button.state(["!disabled"] if idle and self.mode.uses_web_worker else ["disabled"])
        self.resume_button.state(["!disabled"] if idle and self.mode == Target.LOGIN else ["disabled"])

    def save_plan(self):
        if not self.board.lead_input.instate(["invalid"]):
            self.report["caravan_min_level_lead"] = self.board.lead_value()
        self.report["caravan_loot_qualities"] = self.board.loot_selection()
        self.report.update(desktop_plan=self.board.snapshot(), desktop_poll=self.board.poll.snapshot(),
                           enabled=self.board.checks["任务奏报"].instate(["selected"]))
        self.show_flow()
        save(self.tasks)

    def idle(self):
        if getattr(self.win, "capture_active", False):
            raise RuntimeError("请先完成或关闭截图框选窗口")
        if self.running:
            raise RuntimeError("任务正在执行，已保留原连接，请先停止运行")

    def commit(self):
        self.idle()
        values = {k: int(b.get()) for k, b in self.fields.items()}
        if min(values.values()) < 0:
            raise ValueError("参数不能为负")
        if values["speed_reserve"] < MIN_BUILD_MINUTES:
            raise ValueError(f"建造加速至少保留 {MIN_BUILD_MINUTES} 分钟")
        window = self.window.get().strip()
        in_window(window)
        if self.mode == Target.USB:
            self.report["usb_preview"] = dict(channel=self.usb_channel.get(), package=self.usb_choice()[1])
        self.report.update(values, window=window, interval=int(self.interval.get()),
                           build_refill=self.build_refill.instate(["selected"]))
        self.save_plan()
        self.events.put("已保存运行设置")

    @property
    def mode(self):
        return self.targets[self.target.current()]

    def choose_target(self, mode):
        self.target.current(self.targets.index(mode))

    def usb_choice(self):
        channel = USB_CHANNELS[self.usb_channel.get()]
        return channel, self.package_entry.get().strip() if channel == "app" else None

    def update_usb(self, event=None):
        if self.usb_choice()[0] == "app":
            self.package_label.pack(side="left")
            self.package_entry.pack(side="left", padx=4)
        else:
            self.package_label.pack_forget()
            self.package_entry.pack_forget()
        if self.connected_usb != self.usb_choice():
            self.clear_snapshot()

    def apply_route(self, route):
        self.idle()
        if route.usb_channel:
            self.usb_channel.set(route.usb_channel)
        self.choose_target(route.mode)
        self.select_mode(remember=True)
        self.mode_hint.configure(text=route.hint + HINTS[route.mode])

    def select_mode(self, event=None, *, remember=False):
        if self.running:
            self.choose_target(self.connected_target)
            self.events.put("请先停止运行再切换模式")
            return
        if self.mode != self.connected_target:
            self.clear_snapshot()
        if self.mode.runs_tasks:
            self.login_return = self.mode
        elif self.mode != Target.LOGIN:
            self.login_return = Target.VISIBLE
        self.mode_hint.configure(text=HINTS[self.mode])
        if self.mode == Target.USB:
            self.usb_options.pack(anchor="w", pady=(5,0))
            self.update_usb()
        else:
            self.usb_options.pack_forget()
        self.heading.configure(text="冰河助手   ·   " + self.target.get())
        if hasattr(self,"info"):
            self.show_flow()
        if event is not None or remember:
            saved = self.login_return if self.mode == Target.LOGIN else self.mode
            self.mode_file.write_text(saved.saved_key, encoding="utf8")
            self.events.put("已选择 " + self.target.get() + ("，请点击选择账号执行" if self.mode.runs_tasks else "，请点击连接游戏"))

    def open_login(self):
        self.idle()
        self.choose_target(Target.LOGIN)
        self.select_mode()
        self.events.put("请在专用 Chrome 窗口中手动登录，进入地图后点击「登录完成」。")
        self.connect()

    def resume_background(self):
        self.idle()
        self.choose_target(self.login_return)
        self.select_mode()
        self.mode_file.write_text(self.mode.saved_key, encoding="utf8")
        self.connect()
        if self.phone is not None:
            self.events.put(f"已切回{self.target.get()}。任务不会自动恢复，请先点击「只读预览」。")

    def needs_connection(self):
        if not self.phone or self.connected_target != self.mode:
            return True
        if self.mode == Target.USB:
            return self.phone.closed or self.usb_choice() != self.connected_usb
        return self.phone.closed is True or isinstance(self.phone.process.poll(), int)

    def connect(self):
        self.idle()
        old = self.phone
        mode = self.mode
        web_mode = "login" if mode == Target.LOGIN else "background"
        if (old is not None and mode.can_reuse(self.connected_target)
                and old.closed is not True and old.process.poll() is None):
            switched = mode != self.connected_target
            old.set_mode(web_mode)
            self.connected_target = mode
            self.events.put(("已在原网页切换到 " if switched else "已复用原网页 · ") + old.dev.serial)
            return
        self.clear_snapshot()
        self.phone = self.connected_target = self.connected_usb = None
        if old is not None and hasattr(old, "close"):
            old.close()
        if mode.uses_web_worker:
            try:
                self.phone = (BrowserWindow(web_mode, headless=True)
                              if mode == Target.HEADLESS else BrowserWindow(web_mode))
            except LoginRequired as error:
                self.events.put(str(error))
                self.events.put(error)
                return
            self.phone.quality_log = self.events.put
        elif mode == Target.YINGYONGBAO:
            self.phone = BrowserWindow("yingyongbao")
        elif mode == Target.USB:
            from usb_preview import UsbPreview
            choice = self.usb_choice()
            self.phone = UsbPreview(*choice)
            self.connected_usb = choice
            self.connected_target = mode
            self.events.put(f"已选择{self.usb_channel.get()} · 选择「只读预览」时检查 USB 并取图。")
            return
        else:
            self.phone = BrowserWindow()
        self.connected_target = mode
        self.events.put("已连接 " + self.phone.dev.serial)
        if mode == Target.VISIBLE:
            self.events.put("可在专用 Chrome 窗口中查看每一步操作。请先点击「只读预览」核对画面。")
        elif mode == Target.HEADLESS:
            self.events.put("已复用支付宝游戏登录配置。请用「只读预览」和「最近截图」核对游戏角色。")
        elif mode == Target.YINGYONGBAO:
            self.events.put("应用宝只读取游戏窗口，不会点击。请点「只读预览」查看。")

    def screen(self):
        self.idle()
        if self.mode.preview_only:
            raise RuntimeError("当前模式请使用「只读预览」")
        if self.needs_connection():
            self.connect()
        if self.phone is None:
            raise LoginRequired("请先打开登录窗口登录游戏")
        return self.phone.screen()

    def preview_window(self):
        self.idle()
        if not self.mode.preview_only:
            return
        if self.needs_connection():
            self.connect()
        mode = self.mode
        if mode == Target.USB and not messagebox.askyesno(
                "手机单次截图", f"请确认{self.usb_channel.get()}已进入三国冰河时代，并隐藏通知和聊天。"
                "\n只能核对前台应用，无法保证正处于小游戏内。是否截取一次手机全屏，仅在本机预览？"):
            return
        browser = self.phone
        self.clear_snapshot()
        browser.latest_frame = None
        self.stop.clear()
        self.set_running(True)

        def work():
            try:
                pixels = browser.screen()
                if not self.stop.is_set():
                    browser.latest_frame = (time.strftime("%H:%M:%S"), pixels)
                    self.events.put(f"{LABELS[mode]} · 已读取一帧，未执行任何操作。")
            except Exception as error:
                if mode == Target.YINGYONGBAO:
                    browser.close()
                self.events.put(f"{LABELS[mode]}预览失败 · {error}")
            finally:
                self.events.put(None)

        threading.Thread(target=work, daemon=True).start()

    def inspect(self):
        self.run(True)

    def check_maximized(self):
        if self.mode != Target.VISIBLE:
            self.events.put("最大化检测仅适用于可视网页。")
            return
        def check(browser):
            browser.request("maximizeGame")
            if self.stop.wait(1):
                return
            initial = browser.request("viewStatus")
            if initial["state"] != "maximized":
                raise PageLoading("未确认游戏窗口最大化")
            self.events.put(f"已最大化 · 网页 {initial['viewWidth']}×{initial['viewHeight']}，开始连续只读取图")
            for index in range(10):
                if self.stop.is_set():
                    return
                try:
                    browser.screen(game_only=True)
                except PageLoading as exc:
                    raise PageLoading(f"第 {index+1} 帧读取失败 · {exc}") from exc
            final = browser.request("viewStatus")
            if final != initial:
                raise PageLoading("连续取图时网页尺寸发生变化，请保持窗口稳定后重试")
            self.events.put("最大化检测 · 10/10 帧读取成功，未检测到网页尺寸变化")
        self.run_web("最大化检测", check)

    def stop_all(self):
        self.stop.set()
        import subprocess
        try:
            subprocess.Popen(["node", "scripts/auto.mjs", "--stop"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except FileNotFoundError:
            self.events.put("已请求停止桌面任务，未找到 Node.js，无法发送外部停止指令。")
            return
        self.events.put("已请求停止桌面任务和流寇自动模式")

    def set_running(self, active):
        self.running = active
        if active:
            self.settings.withdraw()
        self.board.lock(active)
        self.show_flow()
        if not active and self.mode.preview_only:
            if self.latest_snapshot():
                self.show_snapshot()
            else:
                self.clear_snapshot()

    def open_heroes(self, key=None):
        from sgbh_ui.hero_panel import HeroPanel
        if not hasattr(self, "hero_panel"):
            self.hero_panel = HeroPanel(self)
        return self.hero_panel.show(key)

    def open_rotation(self):
        from rotation_panel import RotationPanel
        if not hasattr(self, "rotation_panel"):
            self.rotation_panel = RotationPanel(self)
        self.rotation_panel.show()

    def run_web(self, name, execute, *, confirm=None, task=None, plan_interval=None, batch=None):
        self.idle()
        if not self.mode.runs_tasks:
            self.events.put(name + "需要选择「可视网页」或「无窗口网页」。")
            return
        try:
            policy = load_rules()
            if task is not None:
                policy = policy.for_task(task)
            else:
                policy = policy.for_task({k: self.report[k] for k in
                                          ("caravan_min_level_lead", "caravan_loot_qualities") if k in self.report})
        except (RuntimeError, ValueError) as error:
            self.events.put(str(error))
            return
        timeout = None
        if confirm and "轮询任务" in name and task is None:
            timeout = policy.report_hours * 3600
            confirm += f"\n轮询最多运行 {policy.report_hours} 小时，按 Esc 停止。"
        inline_daily = bool(confirm and "每日必做" in confirm and policy.daily_follow_tasks)
        if confirm and "七擒孟获" in confirm and policy.menghuo:
            confirm += "\n七擒孟获优先现有目标，必要时使用蛮族头冠，明确缺体力时最多补给3个。"
        if confirm and (inline_daily or "任务奏报" in confirm) and "居民事件" in policy.main_objectives:
            confirm += "\n居民事件选择第一条回复，回城后检查并领取一次黄色礼盒。"
        if inline_daily and "科研加速" in confirm and policy.daily_research and "科研" in policy.main_objectives and task is None:
            confirm += f"\n太学院空闲时按配置研究，可补齐四种基础资源并请求同盟帮助。已有科研只用专用包，至少保留 {policy.research_speed_reserve_minutes} 分钟，能完成当前研究才加速。"
        if confirm and "免费招募" in confirm and "招募" in policy.main_objectives:
            confirm += "\n普通招募未完成时检查招贤馆，只用免费单次，不消耗招募令或元宝。"
        if confirm and ("捐助同盟科技" in confirm or (inline_daily and "同盟捐助" in confirm and "同盟捐助" in policy.main_objectives)):
            target = f"高亮科技从下往上、同排从右往左，最多查 {policy.alliance_tech_pages} 屏"
            confirm += f"\n{target}，只用右侧普通资源按钮，每轮最多 {policy.alliance_donation_limit} 次，不用元宝。"
        if confirm and MARCH_POLL in confirm:
            confirm += ("\n行军栏有数字礼盒时打开战利品，优先一键领取。" if policy.march_gift
                        else "\n玩法规则已关闭行军战利品领取。")
        if confirm and HEAL_POLL in confirm:
            if policy.free_healing:
                confirm += f"\n每个账号间隔 {policy.interval_text(HEAL_POLL)} 在轮询最后检查军医所，优先免费立即治疗，每轮最多一次。"
                if policy.resource_healing:
                    confirm += "免费额度耗尽后可用肉、木、煤、铁按默认选量治疗一批。"
                if policy.home_help:
                    confirm += "出现同盟帮助或同盟互助时请求帮助。"
                confirm += "不花元宝，不加速。"
            else:
                confirm += "\n玩法规则已关闭治疗伤兵。"
        if confirm and WORK_POLL in confirm:
            confirm += (f"\n每个账号间隔 {policy.interval_text(WORK_POLL)} 检查居民头像，有红点时从上到下用未分配居民补空位，不撤换在岗居民。"
                        if policy.resident_work else "\n玩法规则已关闭居民工作分配。")
        if confirm and NOBILITY_POLL in confirm:
            confirm += ("\n爵位经验领取会领取免费经验礼盒并使用已有爵位经验卡，不购买、不前往。"
                        if policy.nobility_claim else "\n玩法规则已关闭爵位经验领取。")
        if confirm and MAIL_POLL in confirm:
            confirm += ("\n信函依次处理征战、同盟、系统、汇报的一键已读领取，最后返回地图。"
                        if policy.mail_claim else "\n玩法规则已关闭信函领取。")
        if confirm and CAMPAIGN_POLL in confirm:
            confirm += (f"\n讨伐领箱后尝试开战，对方战力领先达到 {policy.campaign_deficit_limit} 时退出。"
                        f"{'通关后进入下一章节。' if policy.campaign_next_chapter else ''}"
                        f"{'同战力或读不清时直接开战。' if policy.campaign_start_unrated else ''}"
                        "胜利后开启游戏自动讨伐，托管中跳过。")
        if confirm and "群雄讨董" in confirm and policy.dongzhuo:
            confirm += "\n群雄讨董使用当前配兵，每次核对剩余次数，最多每天 5 次。"
        if confirm and "同盟商队" in confirm:
            confirm += ("\n同盟商队免费领奖，优先武将碎片。报名只用现有库存送 1 份，不购买、不补票、不换车。送礼后出现新弹窗会记录并暂停。"
                        if policy.alliance_cart_board and policy.alliance_gift_limit else "\n同盟商队仅尝试免费领奖。")
        if confirm and "烽火台" in name and policy.beacon_contest_claim_today:
            confirm += "\n遇到明日同盟角逐的军情提醒，勾选「今日不再提示」并确认今天领取，奖励不计入明日活动。"
        if confirm and "烽火台" in name and policy.beacon_missions and policy.beacon_max_assists:
            confirm += "\n烽火台将尝试" + "、".join(policy.beacon_missions) + "。营救、征伐和讨伐山贼每次最多用 10 体力。"
        if confirm and "个人宝藏" in confirm and policy.treasure_dispatch:
            order = "优先选列表靠前的空闲武将" if policy.treasure_prefer_list else "优先用游戏推荐的空闲武将"
            confirm += f"\n个人宝藏有免费次数就先前往，{order}，再领奖。"
            if policy.treasure_auto_recommend:
                confirm += "已勾选自动推荐且派遣条件全部通过时，直接派遣。"
        if confirm and "盟友宝藏" in confirm and policy.treasure_help:
            confirm += "\n盟友宝藏优先高星，同星按列表，使用剩余免费帮助次数。"
        if confirm and "他人商队" in confirm:
            confirm += (f"\n他人商队只比较我方前五名与对方五名护卫的总等级，"
                        f"领先至少 {policy.caravan_min_level_lead} 级才掠夺，不比较战力。"
                        f"先选{' → '.join(policy.caravan_loot_qualities)}，无合适目标时只用免费刷新，"
                        "刷新用完后补选精英、普通，核实扣次后继续。")
        if task is not None:
            if confirm:
                timeout = policy.report_hours * 3600
                if policy.dismiss_promotions:
                    confirm += "\n遇到已核实的推广礼包，只点右上角 × 关闭，不购买。"
                if "建筑" in policy.main_objectives:
                    confirm += (f"\n建筑升级可用建造和通用加速，合计保留 {policy.build_speed_reserve_minutes} 分钟。"
                                + ("缺料时可使用背包资源包和自选箱。" if policy.build_refill else "缺料跳过。"))
                if "升星" in policy.main_objectives:
                    confirm += "\n武将培养按各账号已保存的顺序执行，未配置不消耗。" + ("只为获授权武将按预留补齐一格。" if policy.guided_star_exchange else "")
                if "科研" in policy.main_objectives:
                    confirm += (f"\n空闲时研究科技，可补齐四种基础资源并请求同盟帮助。已有研究只用科研专用包，至少保留 {policy.research_speed_reserve_minutes} 分钟，"
                                "能完成当前研究才加速。")
                if "武器" in policy.main_objectives:
                    confirm += "\n装备强化和锻造各按本账号对应顺序执行，会自动穿戴，空名单不操作。"
                    if policy.allow_equipment_enhance:
                        confirm += "强化自动填充出现史诗材料时取消。"
                    if policy.allow_equipment_forge:
                        confirm += f"只锻造传奇装备，锻造石至少留 {policy.forge_stone_reserve}。"
                if batch is not None:
                    confirm += "\n每次轮到该账号只跑一轮，保留待核实出征。"
                elif plan_interval is not None:
                    confirm += (f"\n每轮结束后等 {plan_interval // 60} 分钟，从第一项重新执行。"
                                if policy.repeat_task_plan else "\n所选任务按顺序执行一轮。")
                    confirm += "每轮奏报最多派一次流寇队伍，待核实时先执行其他任务。"
                else:
                    confirm += f"\n满队等待期间每 {policy.reward_recheck_seconds} 秒查奖励，达到出征上限后仍可领奖。"
                confirm += f"本次最多运行 {policy.report_hours} 小时，可按 Esc 停止。"
        self.events.put(policy.summary())
        if batch is not None:
            panel, plan, polling, interval = batch
            panel.launch(policy, confirm, plan, polling, interval, task)
            return
        if self.needs_connection():
            self.connect()
        if self.phone is None:
            return
        headless = self.mode == Target.HEADLESS
        if headless and confirm:
            confirm = "无窗口网页 · 使用专用 Chrome 中的游戏账号，请确认角色无误。\n" + confirm
        if confirm and not messagebox.askyesno("执行确认 · " + name, confirm):
            return
        browser = self.phone
        self.stop.clear()
        self.set_running(True)

        def work():
            timer = threading.Timer(timeout, self.stop.set) if timeout else None
            try:
                if timer:
                    timer.start()
                from game_packs.sgbh.navigation.home_actions import home_session
                with rule_session(policy), home_session():
                    if headless:
                        from game_packs.sgbh.navigation.web_ready import wait_ready
                        self.events.put("无窗口网页 · 等待游戏画面，可用「最近截图」查看。")
                        wait_ready(browser, browser.capture_game, lambda frame: True,
                                   self.stop, self.events.put)
                        if self.stop.is_set():
                            raise InterruptedError
                    execute(browser)
            except InterruptedError:
                self.events.put(name + "已中断")
            except LoginRequired as error:
                self.events.put(error)
            except PageLoading as error:
                self.events.put("暂停：" + str(error))
            except Exception as exc:
                logger.exception("%s暂停", name)
                self.events.put(name + "暂停 " + str(exc))
            finally:
                if timer:
                    timer.cancel()
                self.events.put(None)

        threading.Thread(target=work, daemon=True).start()

    def run(self, dry, scan=False, *, rotation=None):
        self.idle()
        if self.mode.preview_only and dry and not scan:
            self.preview_window()
            return
        if not self.mode.runs_tasks:
            self.events.put("执行任务需要选择「可视网页」或「无窗口网页」，请先在运行设置中切换")
            return
        plan = self.board.selected()
        polling = None if scan else self.board.poll.selection()
        if polling is not None:
            polling["refill"] = self.build_refill.instate(["selected"])
        if scan:
            if not self.board.checks["任务奏报"].instate(["selected"]):
                raise ValueError("请先勾选任务奏报")
            plan = [("任务奏报",())]
        if not plan and not polling:
            raise ValueError("请至少勾选一项任务及其子项")
        if "他人商队" in dict(plan).get("商队", ()):
            self.board.lead_value()
        self.commit()
        names = [n for n,_ in plan]
        task = deepcopy(self.report) if "任务奏报" in names else None
        if task:
            validate(task)
        interval = int(self.interval.get()) * 60
        combined = task is not None and (len(plan) > 1 or polling is not None) and not dry and not scan
        title = " → ".join(names) or "轮询任务"
        if polling and plan:
            title += " · 轮询任务"
        details = "\n".join(f"{i}. {n}" + (" · " + "、".join(items) if items else "")
                            for i,(n,items) in enumerate(plan,1))
        if polling:
            details += "\n轮询任务 · " + "、".join(polling["items"])
            if dry:
                self.events.put("只读预览 · " + details.strip() + "，不启动轮询或修改集结")
        confirm = None
        if not dry and not scan:
            confirm = "按以下顺序执行\n" + details
            selected = {item for _,items in plan for item in items}
            if polling:
                if "七擒孟获" in polling["items"] and current_rules().menghuo_poll:
                    confirm += (f"\n仅当每日必做确认七擒孟获卡片后才加入轮询。即使 7/7 仍可继续，每次最多发起一次集结，消耗头冠和体力。"
                                f"缺票最多打 {current_rules().menghuo_bandit_limit} 次流寇，每次先查票。")
                confirm += ("\n每轮结束检查一次到期轮询。" if rotation else
                            "\n每 5 分钟轮询，普通任务执行中等整轮结束。")
                if "空闲建造" in polling["items"]:
                    confirm += "\n按建筑顺序普通升级，火炉缺资源时退出。"
                    if polling["refill"]:
                        confirm += "其他建筑可使用背包资源补齐。"
                if "领兵续训" in polling["items"]:
                    confirm += "\n领兵后训练最高已解锁等级，按设置使用背包资源。"
                    if current_rules().train_idle_camps:
                        confirm += "空闲兵营也会开训。"
                if "空闲研究" in polling["items"]:
                    confirm += "\n研究会消耗游戏内材料，优先角逐，其次军事，不购买。"
            if polling and polling["alliance"]:
                confirm += ("\n开启自动加集结，确认后 8 小时内跳过，沿用游戏设置（含离线设置）。" if "自动同盟战争" in polling["items"]
                            else "\n未勾选自动同盟战争，将停止游戏内自动加集结。")
            if "资源采集" in selected:
                confirm += "\n每日必做按缺口派队采集。"
            if "演武场" in selected:
                confirm += "\n演武场只用免费次数。"
            if "我的商队" in selected:
                confirm += "\n我的商队按现有阵容免费发车。"
            if "寻宝" in names:
                confirm += "\n寻宝领取已完成奖励，不购买次数、不劫掠。"
            if "烽火台" in names:
                confirm += "\n烽火台达到 15 级后可一键领取和协助。协助直接扣体力，每个目标 5 点。"
            if task:
                confirm += "\n奏报尝试主线、领奖、采集及战斗。"

        def execute(browser):
            self.execute_plan(browser, plan, task, interval, dry=dry, scan=scan, polling=polling)

        if rotation is not None:
            self.run_web(title, execute, confirm=confirm, task=task, batch=(rotation, plan, polling, interval))
        else:
            self.run_web(title, execute, confirm=confirm, task=task, plan_interval=interval if combined else None)


def main():
    win = Tk()
    app = App(win)
    if os.environ.get("ICE_OPEN_LOGIN") == "1" and not os.environ.get("ICE_RECOVERY"):
        win.after(300, app.open_rotation)
    win.mainloop()
