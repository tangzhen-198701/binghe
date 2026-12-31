"""Desktop controls for a shared task plan with isolated account progress."""
from copy import deepcopy
from collections import deque
from dataclasses import asdict, replace
import json
import queue
import threading
import time
import tkinter as tk
from tkinter.scrolledtext import ScrolledText
from tkinter import ttk, messagebox, simpledialog

from account_pool import SETTINGS, load_settings, profile, open_account, supervise, recent_log
from connection_modes import LABELS, Target
from sgbh_ui.task_board import UI_FONT
from game_packs.sgbh.policies.gameplay import load_rules
from scheduler.rotation import Rotation


class RotationPanel:
    def __init__(self, app):
        self.app = app
        self.accounts, options = load_settings()
        self.messages = queue.Queue()
        self.busy = False
        self.completed = {}
        self.previewing = False
        self.window = w = tk.Toplevel(app.win)
        w.title("多账号轮转 · 支付宝网页")
        w.protocol("WM_DELETE_WINDOW", w.withdraw)
        w.bind("<Escape>", lambda e: self.stop())
        box = ttk.Frame(w, padding=16)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="账号管理与运行 · 可只登录并选择一个账号", font=(UI_FONT, 14, "bold")).pack(anchor="w")
        ttk.Label(box, text="每个目录固定绑定一个角色。先逐个登录核对区服与角色，关闭游戏窗口，再选择账号。").pack(anchor="w", pady=6)
        def row():
            frame = ttk.Frame(box)
            frame.pack(fill="x", pady=4)
            return frame
        bar = row()
        for text, callback in (("添加账号", self.add), ("改名", self.rename), ("登录 / 核对角色", self.login),
                               ("武将培养", self.heroes), ("全选", self.select_all), ("保存设置", self.save)):
            ttk.Button(bar, text=text, command=callback).pack(side="left", padx=3)
        area = ttk.Frame(box)
        area.pack(fill="both", expand=True, pady=6)
        self.table = table = ttk.Treeview(area, columns=("key", "name", "turns", "state"), show="headings", height=5)
        for key, title, width in (("key", "目录", 75), ("name", "账号备注", 145),
                                  ("turns", "本次轮数", 75), ("state", "当前进度", 425)):
            table.heading(key, text=title)
            table.column(key, width=width, stretch=key == "state")
        scroll = ttk.Scrollbar(area, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        for key, label in self.accounts.items():
            state = "已有配置 · 请核对角色" if (profile(key) / "Default").is_dir() else "待登录"
            table.insert("", "end", iid=key, values=(key, label, 0, state))
        table.bind("<<TreeviewSelect>>", self.follow_selection)
        bar = row()
        self.inputs = {}
        for field, title in (("concurrency", "并发数"), ("minutes", "单轮上限(分)"),
                             ("cooldown", "复查间隔(分)"), ("stagger", "启动间隔(秒)")):
            ttk.Label(bar, text=title).pack(side="left", padx=3)
            value = self.inputs[field] = tk.StringVar(w, value=getattr(options, field))
            ttk.Entry(bar, width=5, textvariable=value).pack(side="left", padx=4)
        self.repeat = tk.BooleanVar(w, value=options.repeat)
        ttk.Checkbutton(bar, text="循环", variable=self.repeat).pack(side="left")
        ttk.Label(box, text="按 Ctrl 或 Shift 多选。共用主界面的任务计划和网页模式，进度独立。可在「运行设置」切换网页模式。").pack(anchor="w", pady=6)
        bar = row()
        ttk.Button(bar, text="只读检查连接", command=self.preview).pack(side="left")
        ttk.Button(bar, text="启动所选账号", command=self.start).pack(side="left", padx=6)
        ttk.Button(bar, text="停止全部 (Esc)", command=self.stop).pack(side="left")
        self.summary = ttk.Label(bar, text="就绪")
        self.summary.pack(side="right")
        bar = row()
        ttk.Label(bar, text="运行日志").pack(side="left")
        self.log_choice = ttk.Combobox(bar, state="readonly", width=30)
        self.log_choice.pack(side="left", padx=8)
        self.log_choice.bind("<<ComboboxSelected>>", self.show_log)
        ttk.Label(bar, text="最近 500 行 · 切换日志不影响运行选择").pack(side="left")
        self.log = ScrolledText(box, height=8, wrap="char", state="disabled",
                                bg="#142b3d", fg="#d1ece6", padx=8, pady=6)
        self.log.pack(fill="both", expand=True)
        self.history = {}
        self.choose_log(next(iter(self.accounts)))
        self.timer = w.after(150, self.tick)
        w.bind("<Destroy>", lambda event: w.after_cancel(self.timer) if event.widget == w else None)

    def show(self):
        self.window.deiconify()
        self.window.lift()

    def follow_selection(self, event):
        keys = self.table.selection()
        if len(keys) == 1:
            self.choose_log(keys[0])

    def choose_log(self, key):
        self.log_choice.configure(values=[f"{k} · {name}" for k, name in self.accounts.items()])
        self.log_choice.current(list(self.accounts).index(key))
        self.show_log()

    def lines(self, key):
        if key not in self.history:
            self.history[key] = deque(recent_log(key), maxlen=500)
        return self.history[key]

    def show_log(self, event=None):
        self.log_key = list(self.accounts)[self.log_choice.current()]
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("end", "\n".join(self.lines(self.log_key)) or "暂无运行记录")
        self.log.see("end")
        self.log.configure(state="disabled")

    def one(self):
        self.app.idle()
        keys = self.table.selection()
        if len(keys) != 1:
            raise ValueError("请只选择一个账号")
        return keys[0]

    def heroes(self):
        keys = self.table.selection()
        self.app.open_heroes(keys[0] if len(keys)==1 else None)

    def login(self):
        key = self.one()
        open_account(key)
        from account_pool import ROOT
        if (load_rules().hero_auto_scan and not (ROOT/"profiles"/"accounts"/key/"heroes.json").exists()
                and messagebox.askokcancel("首次登录 · 武将扫描",
                    f"请核对 {key} 的区服和角色，回到地图并关闭游戏窗口。完成后点确定，自动扫描武将。取消可稍后扫描。", parent=self.window)):
            if self.app.open_heroes(key):
                self.app.hero_panel.scan()

    def select_all(self):
        self.table.selection_set(*self.accounts)

    def save(self):
        self.app.idle()
        settings = Rotation(**{k: int(v.get()) for k, v in self.inputs.items()}, repeat=self.repeat.get())
        tmp = SETTINGS.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(accounts=self.accounts, settings=asdict(settings)),
                                  ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(SETTINGS)
        self.summary.configure(text="已保存")
        return settings

    def add(self):
        self.app.idle()
        key = f"slot-{len(self.accounts) + 1}"
        if key in self.accounts:
            raise ValueError("账号目录重复，请核对配置")
        label = simpledialog.askstring("添加账号", "账号备注（建议填写区服和角色名）", parent=self.window)
        if label and label.strip():
            self.accounts[key] = label.strip()
            self.table.insert("", "end", iid=key, values=(key, self.accounts[key], 0, "待登录"))
            self.table.selection_set(key)
            self.table.see(key)
            self.save()

    def rename(self):
        key = self.one()
        name = simpledialog.askstring("修改备注", "仅修改显示名称，不会切换账号", initialvalue=self.accounts[key], parent=self.window)
        if name and name.strip():
            self.accounts[key] = name.strip()
            self.table.set(key, "name", name.strip())
            self.choose_log(key)
            self.save()

    def start(self):
        self.app.idle()
        if not self.app.mode.runs_tasks:
            raise ValueError("请先在运行设置中选择网页模式")
        self.app.run(False, rotation=self)

    def preview(self):
        self.launch(load_rules(), None, [], None, 0, None)

    def launch(self, policy, confirm, plan, polling, interval, task):
        self.app.idle()
        mode = self.app.mode
        if not mode.runs_tasks:
            raise ValueError("请在运行设置中选择「可视网页」或「无窗口网页」")
        keys = self.table.selection()
        if not keys:
            raise ValueError("请先选择要运行的账号")
        settings = self.save()
        for key in keys:
            if not (profile(key) / "Default").is_dir():
                raise ValueError(f"{self.accounts[key]} 尚未登录，请先登录并关闭窗口")
        preview = confirm is None
        if preview:
            settings = replace(settings, repeat=False)
        else:
            if task and not policy.repeat_task_plan and settings.repeat:
                raise ValueError("玩法规则已关闭奏报计划循环，请取消勾选「循环」后执行一轮")
            names = "、".join(f"{k} {self.accounts[k]}" for k in keys)
            prompt = (f"{LABELS[mode]} · {names}\n最多同时 {settings.concurrency} 个，"
                      f"{'循环轮转' if settings.repeat else '每号一轮'}，总时限 {policy.report_hours} 小时。\n"
                      "请确认各目录的角色无误。各账号使用独立的新记录，不继承单账号额度与待核实记录。"
                      "如有未核实的操作请先取消。\n\n" + confirm)
            if not messagebox.askyesno("多账号执行确认", prompt, parent=self.window):
                return
        overrides = task if task is not None else {k: self.app.report[k] for k in
                    ("caravan_min_level_lead", "caravan_loot_qualities") if k in self.app.report}
        job = deepcopy(dict(preview=preview, headless=mode == Target.HEADLESS,
                            labels={key: self.accounts[key] for key in keys},
                            report=self.app.report, task=task, interval=interval,
                            policy=repr(policy), overrides={} if preview else overrides,
                            polling=polling, plan=plan))
        self.previewing = preview
        self.completed = dict.fromkeys(keys, 0)
        for key in keys:
            self.lines(key)
        self.choose_log(keys[0])
        for key in self.accounts:
            self.table.set(key, "turns", 0)
            self.table.set(key, "state", "排队中" if key in keys else "未选择")
        self.busy = True
        self.app.stop.clear()
        self.app.set_running(True)
        self.summary.configure(text=f"{LABELS[mode]} · 已选 {len(keys)} · 并发上限 {settings.concurrency}")
        def report(key, text):
            self.messages.put((key, text))
        threading.Thread(target=supervise, args=(keys, settings, self.app.stop, policy.report_hours,
                         job, report, lambda: self.messages.put(None)), daemon=True).start()

    def stop(self):
        if self.busy:
            self.app.stop.set()
            self.summary.configure(text="正在安全停止…")

    def tick(self):
        additions = []
        while not self.messages.empty():
            item = self.messages.get()
            if item is None:
                self.busy = False
                self.summary.configure(text="本次调度已结束")
                self.app.set_running(False)
                continue
            key, text = item
            lines = (time.strftime("%H:%M:%S  ") + text).splitlines()
            self.lines(key).extend(lines)
            if key == self.log_key:
                additions.extend(lines)
            if text in ("本轮结束", "本轮结束 · 等待复查"):
                if self.previewing:
                    text = "只读取图成功 · 角色需手动核对"
                else:
                    self.completed[key] += 1
                    self.table.set(key, "turns", self.completed[key])
            self.table.set(key, "state", text.replace("\n", " "))
            self.app.events.put(f"[{key} {self.accounts[key]}] {text}")
        if additions:
            follow = self.log.yview()[1] >= 0.999
            self.log.configure(state="normal")
            if len(additions) >= len(self.lines(self.log_key)):
                self.log.delete("1.0", "end")
                self.log.insert("end", "\n".join(self.lines(self.log_key)))
            else:
                self.log.insert("end", "\n" + "\n".join(additions))
                self.log.delete("1.0", "end - 500 lines linestart")
            if follow:
                self.log.see("end")
            self.log.configure(state="disabled")
        self.timer = self.window.after(150, self.tick)
