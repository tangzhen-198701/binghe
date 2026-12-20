import sys
from contextlib import closing, contextmanager
from copy import deepcopy
from daily import DAILY_CHOICES, Daily, Reader, run as execute_daily
import json
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import END, Canvas, Text, Tk, Toplevel, messagebox, ttk

from device import Phone, Vision, crop
from task_board import TaskBoard, BLUE, INK, MUTED, PAPER, WHITE
from browser_connection import BrowserConnection as BrowserWindow, PageLoading, LoginRequired
from engine import in_window
from cultivation import load_preferences
from gameplay import MIN_BUILD_MINUTES, TASK_OPTIONS, load_rules, rule_session
from diagnostics import configure, diagnose
logger = configure(Path(__file__).resolve().parents[2] / "logs")
from PIL import Image, ImageTk
from runner import run_report, run_task_plan, validate

os.chdir(Path(__file__).resolve().parents[2])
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
            sys.executable, str(Path(__file__).with_name("capture_picker.py")),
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


class PlanExecutor:
    """Run a saved plan without owning a Tk window or its confirmation dialog."""

    def __init__(self, events):
        self.stop = threading.Event()
        self.events = events

    @contextmanager
    def daily_session(self, browser):
        with closing(Reader()) as reader:
            daily = Daily(browser, reader, stop=self.stop, log=self.events.put)
            with closing(daily.db):
                yield daily

    def daily_step(self,browser,preview,items,*,handoff):
        from daily import leave_daily, ArenaUnavailable
        targets = tuple(k for k in DAILY_CHOICES
                        if ("演武场" if k=="演武场" else "每日必做") in items)
        with self.daily_session(browser) as d:
            d.handoff = handoff
            try:
                execute_daily(d,preview,targets)
            except ArenaUnavailable as error:
                self.events.put(f"演武场 · {error}，跳过本次切磋")
            if handoff and not preview and not self.stop.is_set():
                leave_daily(d)

    def caravan_step(self,browser,preview,items):
        from caravan import run_caravan
        with self.daily_session(browser) as daily:
            run_caravan(daily,preview,items)

    def treasure_step(self,browser,preview,items):
        from extra_tasks import run_treasure
        with self.daily_session(browser) as daily:
            run_treasure(daily,preview,items)

    def restore_map(self,browser):
        from quest import welcome
        from town_queue import queue_map
        from web_ready import reload_map
        with self.daily_session(browser) as daily:
            if queue_map(daily.frame(.5)):
                return
            daily.ensure_active()
            self.events.put("未能核实返回按钮，刷新原游戏页，核对地图后再切换")
            reload_map(browser,daily.frame,lambda im: queue_map(im) or welcome(im),
                       self.stop,self.events.put)

    def beacon_step(self, browser, preview, *, return_to_map=False):
        from beacon import run_beacon
        self.events.put("烽火台 · 只读预览" if preview else "烽火台 · 先领奖，再协助盟友，每个目标消耗 5 体力")
        with self.daily_session(browser) as daily:
            run_beacon(daily, preview)
            if return_to_map and not preview and not self.stop.is_set():
                from beacon import leave_board
                leave_board(daily)
                self.events.put("烽火台 · 已确认返回地图")
        self.events.put("烽火台预览结束，未领取或协助" if preview else "烽火台本轮执行结束")

    def execute_plan(self, browser, plan, task, interval, *, dry=False, scan=False, before_step=None):
        from daily import Pause
        names = [name for name, _ in plan]
        title = " → ".join(names)
        combined = task is not None and len(plan) > 1 and not dry and not scan
        self.events.put(("预览 · " if dry else "本次顺序 · ") + title)
        if not dry and not scan and browser.mode == "background":
            from extra_tasks import prepare_start
            with self.daily_session(browser) as daily:
                prepare_start(daily)

        if task and (not dry or names[0] == "任务奏报"):
            vision.preflight([task])

        def run_round(number=None, visit_report=None):
            if combined:
                self.events.put(f"第 {number} 轮 · {title}")
                for name in names:
                    self.events.put((name, "待执行"))
            for i, (name, items) in enumerate(plan, 1):
                if self.stop.is_set():
                    raise InterruptedError
                later = i < len(plan) or combined
                self.events.put((name, "预览中" if dry else "执行中"))
                self.events.put(f"[{i}/{len(plan)}] {name}" + (" · " + "、".join(items) if items else ""))
                if before_step is not None:
                    before_step(number, name)
                status = "已检查"
                try:
                    if name == "每日任务":
                        self.daily_step(browser, dry, items, handoff=later)
                    elif name == "商队":
                        self.caravan_step(browser, dry, items)
                    elif name == "寻宝":
                        self.treasure_step(browser, dry, items)
                    elif name == "烽火台":
                        self.beacon_step(browser, dry, return_to_map=later)
                    elif visit_report:
                        turn = visit_report()
                        if turn.deferred or turn.pending:
                            status = "待核实" if turn.pending else "已暂缓"
                            if not self.stop.is_set():
                                self.restore_map(browser)
                    else:
                        run_report(task, browser, vision, root / "runs.db", self.stop, self.events.put,
                                   preview=dry, scan=scan, interval=interval)
                except Pause as error:
                    if (dry or not later or name == "任务奏报"
                            or any(k in str(error) for k in ("登录", "账号", "语言包", "OCR", "文字识别", "跨天"))):
                        raise
                    self.events.put(f"{name} · {error}，本轮跳过")
                    status = "待核实"
                    self.restore_map(browser)
                self.events.put((name, status))
                if dry:
                    if i < len(plan):
                        self.events.put("预览只核对第一项所在画面，其余项目执行时依次检查")
                    return

        if combined:
            run_task_plan(task, browser, vision, root / "runs.db", self.stop, self.events.put,
                          run_round, interval=interval)
        else:
            run_round()


class App(PlanExecutor):
    def __init__(self, win):
        self.win = win
        win.title("冰河助手   /   MaaFramework")
        self.tasks = (
            json.loads(file.read_text(encoding="utf8")) if file.exists() else defaults()
        )
        self.phone = None
        super().__init__(queue.Queue())
        self.running = False
        self.snapshot_window = None
        win.title("冰河助手")
        win.configure(bg=PAPER)
        style = ttk.Style(win)
        style.configure("Title.TCheckbutton",background=WHITE,foreground=INK,font=("Microsoft YaHei UI",11,"bold"))
        style.configure("Choice.TCheckbutton",background=WHITE,foreground=INK,font=("Microsoft YaHei UI",10))
        style.configure("Action.TButton",font=("Microsoft YaHei UI",10),padding=(8,5))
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
        self.heading = tk.Label(top,bg=PAPER,fg=INK,font=("Microsoft YaHei UI",15,"bold"))
        self.heading.pack(side="left")
        button(top,"运行设置",self.open_settings,"right")
        button(top,"登录完成",self.resume_background,"right")
        button(top,"打开登录窗口",self.open_login,"right")
        button(top,"连接游戏",self.connect,"right")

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
        r = row()
        ttk.Label(r,text="连接模式").pack(side="left")
        self.target = combo(r,["PC 前台","安卓 USB","独立登录","可视网页"],12)
        self.mode_file = root / "connection-mode.txt"
        saved = self.mode_file.read_text(encoding="utf8").strip() if self.mode_file.exists() else ""
        self.target.current({"desktop":0,"usb":1}.get(saved,3))
        self.target.bind("<<ComboboxSelected>>",self.select_mode)
        self.select_mode()
        ttk.Label(r,text="空闲复查（分钟）").pack(side="left",padx=(10,0))
        self.interval = combo(r,[1,5,10,30,60],5)
        self.interval.set(str(self.report.get("interval",1)))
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
        self.formation = combo(r,["平均分配","保留初始配兵"],13)
        self.build_refill = ttk.Checkbutton(row(),text="建造缺资源时一键补齐（可能使用资源包和自选箱）")
        self.build_refill.pack(side="left")
        refill = self.report.get("build_refill",policy.build_refill if policy else False)
        self.build_refill.state(["!alternate","selected" if refill is True else "!selected"])
        r = row()
        button(r,"查看玩法规则",self.show_rules)
        button(r,"保存设置",lambda:(self.commit(),dialog.withdraw()),"right")

        bar = strip(body)
        bar.pack_configure(side="bottom",pady=(10,0))
        self.info = tk.Label(bar,bg=PAPER,fg=MUTED,font=("Microsoft YaHei UI",10))
        self.info.pack(side="left")
        self.start_button = tk.Button(bar,text="开始执行",command=lambda:self.run(False),
                                     bg=BLUE,fg=WHITE,activebackground="#0d5563",activeforeground=WHITE,
                                     relief="flat",bd=0,padx=22,pady=6,cursor="hand2",
                                     font=("Microsoft YaHei UI",11,"bold"))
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
        tk.Label(left,text="执行顺序",bg=PAPER,fg=INK,font=("Microsoft YaHei UI",11,"bold")).pack(side="left")
        tk.Label(left,text="拖动左侧手柄排序",bg=PAPER,fg=MUTED).pack(side="right")
        self.board = TaskBoard(main,self.report.get("desktop_plan"),
                               policy.task_order if policy else tuple(TASK_OPTIONS),self.save_plan)
        self.board.grid(row=1,column=0,sticky="new",padx=(0,14))
        self.board.update_idletasks()
        main.columnconfigure(0,minsize=max(self.board.winfo_reqwidth(),int(282*win.winfo_fpixels("1i")/72)))
        right = tk.Frame(main,bg=PAPER)
        right.grid(row=0,column=1,sticky="ew",pady=(0,8))
        tk.Label(right,text="运行日志",bg=PAPER,fg=INK,font=("Microsoft YaHei UI",11,"bold")).pack(side="left")
        for title,command in (("最近截图",self.show_snapshot),("玩法规则",self.show_rules)):
            tk.Button(right,text=title,fg=BLUE,bg=PAPER,cursor="hand2",command=command,
                      relief="flat",bd=0,padx=6).pack(side="right")
        panel = tk.Frame(main,bg="#142b3d")
        panel.grid(row=1,column=1,sticky="nsew",pady=(0,7))
        scroll = ttk.Scrollbar(panel)
        scroll.pack(side="right",fill="y")
        self.log = Text(panel,width=43,height=14,wrap="char",relief="flat",bg="#142b3d",fg="#d1ece6",
                        padx=12,pady=12,spacing3=4,font=("Microsoft YaHei UI",9),yscrollcommand=scroll.set)
        scroll.config(command=self.log.yview)
        self.log.pack(fill="both",expand=True)
        self.show()
        self.show_flow()
        win.update_idletasks()
        win.minsize(win.winfo_reqwidth(),win.winfo_reqheight())
        self.events.put("勾选任务后点击「开始执行」，助手会按左侧顺序逐项运行。")
        self.events.put("每日必做检查四种采集。个人宝藏优先前往，盟友帮助优先高星。")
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

    def show_rules(self):
        try:
            rules = load_rules()
            rules = rules.for_task({"build_refill": self.build_refill.instate(["selected"])})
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
        if self._poll_timer:
            self.win.after_cancel(self._poll_timer)
        self._poll_timer = self.win.after(150, self.poll)

    def show_snapshot(self):
        """Show only a completed frame. Do not touch the browser or request a new capture."""
        latest = getattr(self.phone,"latest_frame",None)
        if not latest or self.connected_target != 3:
            self.events.put("暂无网页截图，请连接「可视网页」并点击「只读预览」。")
            return
        stamp, pixels = latest
        image = Image.fromarray(pixels[:,:,::-1])
        image.thumbnail((540, max(300,self.win.winfo_screenheight()-150)),Image.Resampling.LANCZOS)
        window = self.snapshot_window
        if window is None or not window.winfo_exists():
            window = self.snapshot_window = Toplevel(self.win)
            window.picture = ttk.Label(window)
            window.picture.pack()
            ttk.Button(window,text="更新到最近截图",command=self.show_snapshot).pack(pady=5)
        window.title(f"网页截图 · {stamp} · {pixels.shape[1]}×{pixels.shape[0]}")
        window.photo = ImageTk.PhotoImage(image,master=window)
        window.picture.configure(image=window.photo)
        window.lift()

    def task(self):
        return self.report

    def open_settings(self):
        self.idle()
        self.settings.deiconify()
        self.settings.lift()

    def show(self):
        t = self.task()
        self.formation.current(int(bool(t.get("initial_formation"))))
        self.window.delete(0, END)
        self.window.insert(0, t.get("window", ""))
        for k, b in self.fields.items():
            b.delete(0, END)
            value = t.get(k, 0)
            b.insert(0, max(MIN_BUILD_MINUTES, value) if k == "speed_reserve" else value)

    def show_flow(self):
        count = len(self.board.selected())
        self.info.configure(text=f"已选 {count} / 5 项" if not self.running else "执行中")
        self.scan_button.state(["!disabled"] if not self.running and
                               self.board.checks["任务奏报"].instate(["selected"]) else ["disabled"])

    def save_plan(self):
        self.report.update(desktop_plan=self.board.snapshot(),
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
        self.report.update(values, window=window, interval=int(self.interval.get()),
                           build_refill=self.build_refill.instate(["selected"]),
                           initial_formation=self.formation.current()==1)
        self.save_plan()
        self.events.put("已保存运行设置")

    def select_mode(self, event=None):
        if self.running:
            self.target.current(self.connected_target)
            self.events.put("请先停止运行再切换模式")
            return
        index = self.target.current()
        self.heading.configure(text="冰河助手   ·   " + self.target.get())
        if hasattr(self,"info"):
            self.show_flow()
        if event is not None:
            # Login is temporary. On restart use the same profile in automation mode.
            self.mode_file.write_text(("desktop", "usb", "background", "background")[index],
                                      encoding="utf8")
            self.events.put("已选择 " + self.target.get() + "，请点击连接游戏")

    def open_login(self):
        self.idle()
        self.target.current(2)
        self.select_mode()
        self.events.put("请在专用 Chrome 窗口中手动登录，进入地图后点击「登录完成，继续使用」。")
        self.connect()

    def resume_background(self):
        self.idle()
        self.target.current(3)
        self.select_mode()
        self.mode_file.write_text("background", encoding="utf8")
        self.connect()
        self.events.put("已切回可视网页。任务不会自动恢复，请先点击「只读预览」。")

    def needs_connection(self):
        if not self.phone or self.connected_target != self.target.current():
            return True
        if self.connected_target < 2:
            return False
        return self.phone.closed is True or isinstance(self.phone.process.poll(), int)

    def connect(self):
        self.idle()
        old = self.phone
        index = self.target.current()
        if (old is not None and index >= 2 and self.connected_target >= 2
                and old.closed is not True and old.process.poll() is None):
            switched = index != self.connected_target
            old.set_mode(("login", "background")[index - 2])
            self.connected_target = index
            self.events.put(("已在原网页切换到 " if switched else "已复用原网页 · ") + old.dev.serial)
            return
        self.phone = None
        if old is not None and hasattr(old, "close"):
            old.close()
        index = self.target.current()
        if index >= 2:
            self.phone = BrowserWindow(("login", "background")[index - 2])
            self.phone.quality_log = self.events.put
        else:
            self.phone = BrowserWindow() if index == 0 else Phone()
        self.connected_target = index
        self.events.put("已连接 " + self.phone.dev.serial)
        if index == 3:
            self.events.put("可在专用 Chrome 窗口中查看每一步操作。请先点击「只读预览」核对画面。")

    def screen(self):
        self.idle()
        if self.needs_connection():
            self.connect()
        return self.phone.screen()

    def inspect(self):
        self.run(True)

    def stop_all(self):
        self.stop.set()
        import subprocess
        subprocess.Popen(["node", "scripts/auto.mjs", "--stop"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.events.put("已请求停止桌面任务和流寇自动模式")

    def set_running(self, active):
        self.running = active
        if active:
            self.settings.withdraw()
        self.board.lock(active)
        self.start_button.configure(state="disabled" if active else "normal")
        self.preview_button.state(["disabled" if active else "!disabled"])
        self.show_flow()

    def run_web(self, name, execute, *, confirm=None, task=None, plan_interval=None):
        self.idle()
        if self.target.current() != 3:
            self.events.put(name + "需要选择「可视网页」。若正在登录，请先点击「登录完成，继续使用」。")
            return
        try:
            policy = load_rules()
        except RuntimeError as error:
            self.events.put(str(error))
            return
        timeout = None
        if confirm and "个人宝藏" in confirm and policy.treasure_dispatch:
            order = "优先选列表靠前的空闲武将" if policy.treasure_prefer_list else "优先用游戏推荐的空闲武将"
            confirm += f"\n个人宝藏有免费次数就先前往，{order}，再领奖。"
            if policy.treasure_auto_recommend:
                confirm += "已勾选自动推荐且派遣条件全部通过时，直接派遣。"
        if confirm and "盟友宝藏" in confirm and policy.treasure_help:
            confirm += "\n盟友宝藏优先高星，同星按列表，使用剩余免费帮助次数。"
        if confirm and "他人商队" in confirm:
            confirm += ("\n他人商队须先进入布阵页，确认我方战力领先超过 "
                        f"{policy.caravan_min_lead} 才掠夺。若本服跳过布阵直接开战，请取消。")
        if task is not None:
            policy = policy.for_task(task)
            if confirm:
                timeout = policy.report_hours * 3600
                if policy.dismiss_promotions:
                    confirm += "\n遇到已核实的推广礼包，只点右上角 × 关闭，不购买。"
                if policy.train_troops:
                    confirm += "\n训兵队列完成时先领兵，再按默认数量训练最高已解锁的兵种。"
                    confirm += ("缺资源时一键补齐，可能消耗资源包和自选箱。" if policy.training_refill
                                else "缺资源时跳过。")
                if "建筑" in policy.main_objectives:
                    confirm += "\n空闲建造队列会按游戏推荐进行普通升级。"
                    confirm += ("资源不足时会一键补齐，可能消耗背包资源包和自选箱。"
                                if policy.build_refill else "资源不足时跳过，不使用资源包。")
                if "科研" in policy.main_objectives:
                    confirm += (f"\n研究任务只用科研专用包，至少保留 {policy.research_speed_reserve_minutes} 分钟，"
                                "能完成当前研究才加速。")
                if "武器" in policy.main_objectives:
                    confirm += "\n装备任务会先自动穿戴，强化只用核实过的闲置 0 级灰绿装。"
                    if policy.allow_equipment_forge:
                        confirm += f"锻造只在有红点时尝试，锻造石至少留 {policy.forge_stone_reserve}。"
                if plan_interval is not None:
                    confirm += (f"\n每轮结束后等 {plan_interval // 60} 分钟，从第一项重新执行。"
                                if policy.repeat_task_plan else "\n所选任务按顺序执行一轮。")
                    confirm += "每轮奏报最多派一次流寇队伍，待核实时先执行其他任务。"
                else:
                    confirm += f"\n满队等待期间每 {policy.reward_recheck_seconds} 秒查奖励，达到出征上限后仍可领奖。"
                confirm += f"本次最多运行 {policy.report_hours} 小时，可按 Esc 停止。"
        self.events.put(policy.summary())
        if self.needs_connection():
            self.connect()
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
                from home_actions import home_session
                with rule_session(policy), home_session():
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

    def run(self, dry, scan=False):
        self.idle()
        if self.target.current() != 3:
            self.events.put("执行任务需要选择「可视网页」，请先在运行设置中切换")
            return
        plan = self.board.selected()
        if scan:
            if not self.board.checks["任务奏报"].instate(["selected"]):
                raise ValueError("请先勾选任务奏报")
            plan = [("任务奏报",())]
        if not plan:
            raise ValueError("请至少勾选一项任务及其子项")
        self.commit()
        names = [n for n,_ in plan]
        task = deepcopy(self.report) if "任务奏报" in names else None
        if task:
            validate(task)
        interval = int(self.interval.get()) * 60
        combined = task is not None and len(plan) > 1 and not dry and not scan
        title = " → ".join(names)
        details = "\n".join(f"{i}. {n}" + (" · " + "、".join(items) if items else "")
                            for i,(n,items) in enumerate(plan,1))
        confirm = None
        if not dry and not scan:
            confirm = "按以下顺序执行\n" + details
            selected = {item for _,items in plan for item in items}
            if "每日必做" in selected:
                confirm += "\n每日必做按缺口派队采集。"
            if "演武场" in selected:
                confirm += "\n演武场只用免费次数。"
            if "我的商队" in selected:
                confirm += "\n我的商队按现有阵容免费发车。"
            if "同盟商队" in selected:
                confirm += "\n同盟商队仅尝试免费领奖。"
            if "寻宝" in names:
                confirm += "\n寻宝领取已完成奖励，不购买次数、不劫掠。"
            if "烽火台" in names:
                confirm += "\n烽火台达到 15 级后可一键领取和协助。协助直接扣体力，每个目标 5 点。"
            if task:
                confirm += "\n奏报尝试主线、领奖、采集及战斗。"

        def execute(browser):
            self.execute_plan(browser, plan, task, interval, dry=dry, scan=scan)

        self.run_web(title, execute, confirm=confirm, task=task, plan_interval=interval if combined else None)


if __name__ == "__main__":
    win = Tk()
    app = App(win)
    if os.environ.get("ICE_OPEN_LOGIN") == "1" and not os.environ.get("ICE_RECOVERY"):
        win.after(300, app.open_login)
    win.mainloop()
