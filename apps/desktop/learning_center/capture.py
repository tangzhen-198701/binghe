"""Demonstration, bounded synthetic collection and read-only step playback."""
import tkinter as tk

from game_packs.sgbh.agent.demonstration import Demo
from .style import BG, BLUE, INK, LIGHT, MINT, NAMES, SCENES, SUB, button, choice, font, panels, text
from .viewer import Viewer

STEPS = {"notice.close": "关闭公告", "drawer.open": "展开队列栏",
         "queue.read": "读取队列", "drawer.close": "收起队列栏"}


class CapturePage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app, self.s = app, app.session
        self.busy = False
        self.timer = None
        self.keys, self.steps = [], []
        left, center, right = panels(self)
        text(left, "出征队列检查", 18, bold=True).pack(fill="x", padx=18, pady=(17, 4))
        text(left, "手动点击图中标记的控件，读数和操作轨迹会自动记录。", 13,
             color=SUB, wraplength=200).pack(fill="x", padx=18, pady=(0, 9))
        text(left, "模拟地图", 13, color=SUB).pack(fill="x", padx=18, pady=4)
        self.kind = choice(left, ("城内地图", "城外地图"))
        self.kind.pack(fill="x", padx=18)
        text(left, "队列占用", 13, color=SUB).pack(fill="x", padx=18, pady=4)
        self.count = choice(left, ("0 / 3", "1 / 3", "2 / 3", "3 / 3"), 2)
        self.count.pack(fill="x", padx=18)
        self.notice = tk.BooleanVar(self, True)
        self.include = tk.Checkbutton(left, variable=self.notice, text="从普通公告开始", bg="white",
                                      activebackground="white", font=font(), fg=INK, command=self.preview)
        self.include.pack(anchor="w", padx=14, pady=7)
        for field in (self.count, self.kind):
            field.bind("<<ComboboxSelected>>", lambda _: self.preview())
        self.begin = button(left, "开始人工演示", self.toggle, True)
        self.begin.pack(fill="x", padx=18)
        text(left, "自动采集", 16, bold=True).pack(fill="x", padx=18, pady=(18, 3))
        text(left, "每组包含城内、城外两条轨迹。按主题分组，重复图片自动合并。", 13, color=SUB,
             wraplength=200).pack(fill="x", padx=18)
        self.groups = choice(left, ("4 组", "8 组", "16 组"), 1)
        self.groups.pack(fill="x", padx=18, pady=(9, 6))
        self.batch = button(left, "批量采集", self.collect)
        self.batch.pack(fill="x", padx=18, pady=(0, 8))

        self.heading = text(center, "模拟画面", 16, bold=True)
        self.heading.pack(fill="x", padx=16, pady=12)
        self.viewer = Viewer(center, on_click=self.click)
        self.viewer.pack(expand=True, fill="both", padx=11)
        self.tip = text(center, "", color=MINT, bold=True, anchor="center")
        self.tip.pack(fill="x", padx=6, pady=11)
        text(right, "操作轨迹", 18, bold=True).pack(fill="x", padx=16, pady=(17, 10))
        self.episodes = choice(right, ("暂无已保存的演示",))
        self.episodes.pack(fill="x", padx=16)
        self.episodes.bind("<<ComboboxSelected>>", self.load)
        text(right, "选择步骤查看操作前后画面", 13, color=SUB).pack(fill="x", padx=16, pady=12)
        self.timeline = tk.Listbox(right, font=font(), bd=0, highlightthickness=0, activestyle="none",
                                   fg=INK, selectbackground=LIGHT, selectforeground=BLUE, exportselection=False,
                                   height=6, cursor="hand2")
        self.timeline.pack(fill="x", padx=16)
        self.timeline.bind("<<ListboxSelect>>", lambda _: self.inspect(False))
        nav = tk.Frame(right, bg="white")
        nav.pack(fill="x", padx=16, pady=(6, 14))
        self.before = button(nav, "操作前", lambda: self.inspect(False))
        self.later = button(nav, "操作后", lambda: self.inspect(True))
        self.before.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self.later.pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.details = text(right, color=SUB, wraplength=230)
        self.details.pack(fill="x", padx=16)
        self.flag = text(right, color=MINT, bold=True, wraplength=230)
        self.flag.pack(side="bottom", padx=16, pady=16, fill="x")
        self.reset()

    def preview(self):
        if not self.s.demo and not self.busy:
            self.display(self.scenario().current, "画面预览")
            self.tip.config(text="点击「开始人工演示」后操作" if self.s.grant else "请先授权本地模拟采集")

    def scenario(self):
        return Demo(*self.params())

    def params(self):
        return ("city" if self.kind.current() == 0 else "world", self.notice.get(), (self.count.current(), 3))

    def display(self, shot, mode, point=None):
        self.viewer.show(shot.png, shot.box, point)
        self.heading.config(text=f"{mode}    /    {SCENES[shot.scene]}")
        self.tip.config(text="请点击青色框中的控件，" + NAMES[shot.control])

    def sync(self):
        running = self.s.demo is not None
        locked = self.busy or running or self.app.training.busy
        allowed = self.s.grant and not self.app.training.busy
        self.begin.config(text="放弃本次演示" if running else "开始人工演示",
                          state="normal" if allowed and not self.busy else "disabled")
        self.batch.config(text="停止采集" if self.busy else "批量采集",
                          state="normal" if allowed and not running else "disabled")
        for field in (self.kind, self.count, self.groups):
            field.config(state="disabled" if locked else "readonly")
        self.include.config(state="disabled" if locked else "normal")
        self.episodes.config(state="readonly" if self.keys and not locked else "disabled")
        for b in (self.before, self.later):
            b.config(state="normal" if self.steps and not locked else "disabled")

    def reset(self):
        self.set_steps([])
        self.update_ids()
        self.flag.config(text="")
        self.preview()

    def update_ids(self):
        self.keys = self.s.ids()
        names = [f"第 {len(self.keys)-i} 条    ·    {k[:8]}" for i, k in enumerate(self.keys)]
        self.episodes.config(values=["选择历史轨迹"] + names)
        self.episodes.current(0)

    def set_steps(self, steps):
        self.steps = steps
        self.timeline.delete(0, "end")
        for n, step in enumerate(steps, 1):
            label = STEPS[step.skill]
            if step.skill == "queue.read":
                label += "    %d/%d" % step.after.count
            self.timeline.insert("end", f"  {n:02d}     {label}    ✓")
        self.details.config(text="所有输入仅作用于此处的模拟画面。" if not steps else "每一步均已复核。")

    def toggle(self):
        if self.s.demo:
            self.s.cancel_demo()
            self.reset()
            self.app.status("已放弃未完成的演示，未新增样本。")
        else:
            self.s.start(*self.params())
            self.set_steps([])
            self.display(self.s.demo.current, "演示中")
            self.flag.config(text="录制中 · 仅保存在内存")
            self.app.status("请按顺序操作。收起队列栏后会自动保存整条轨迹。")
        self.app.sync()

    def click(self, x, y):
        if not self.s.demo:
            return
        try:
            key = self.s.click(x, y)
        except ValueError as error:
            if str(error) != "outside_target":
                self.s.cancel_demo()
                self.reset()
                self.app.sync()
                raise
            self.app.status("点击位置不在标记控件内，演示未推进。")
            return
        if key:
            self.saved()
        else:
            self.set_steps(self.s.demo.steps)
            self.display(self.s.demo.current, "演示中")
            self.app.status("已验证上一步，请继续点击青色框。")

    def saved(self):
        self.update_ids()
        self.episodes.current(1)
        self.load()
        self.app.sync()
        self.app.status("轨迹已保存并完成预标注。可在「样本审核」确认场景和控件。")

    def load(self, event=None):
        index = self.episodes.current()
        if index <= 0:
            self.reset()
            self.sync()
            return
        episode = self.s.replay(self.keys[index-1])
        self.set_steps(episode.steps)
        self.timeline.selection_set(len(episode.steps)-1)
        self.inspect(True)
        self.flag.config(text="已收栏并回到原地图    %d/%d" % episode.count)
        self.sync()

    def inspect(self, after):
        chosen = self.timeline.curselection()
        if not chosen or self.s.demo or self.busy:
            return
        step = self.steps[chosen[0]]
        self.display(step.after if after else step.before, "操作后" if after else "操作前",
                     None if after else step.point)
        self.tip.config(text="轨迹回放 · 只读")
        action = "仅观察，无点击" if step.point is None else "点击位置    %d, %d" % step.point
        self.details.config(text=f"{STEPS[step.skill]}\n\n{SCENES[step.before.scene]} → {SCENES[step.after.scene]}\n{action}")

    def collect(self):
        if self.busy:
            self.stop_batch()
            self.reset()
            self.app.sync()
            self.app.status("采集已停止，已完成的轨迹仍保留。")
            return
        self.s.require()
        self.busy = True
        self.app.sync()
        self.group = 0
        self.total = (4, 8, 16)[self.groups.current()]
        self.timer = self.after_idle(self.next_group)

    def next_group(self):
        self.timer = None
        try:
            self.s.collect_group(self.group)
            self.group += 1
            if self.group == self.total:
                self.busy = False
                self.saved()
                return
            self.flag.config(text=f"已采集 {self.group} / {self.total} 组")
            self.app.status(f"正在生成第 {self.group+1} 组模拟画面。随时可以停止。")
            self.timer = self.after(20, self.next_group)
        except Exception:
            self.busy = False
            self.app.sync()
            raise

    def stop_batch(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.busy = False
