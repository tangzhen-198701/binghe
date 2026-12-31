"""Explicit profile selection and locally reviewed advisory knowledge."""
import tkinter as tk
from io import BytesIO
from tkinter import messagebox, simpledialog, ttk

from gui_agent.experience import choices
from gui_agent.session import Scope
from .style import BLUE, INK, MINT, SUB, SCENES, button, card, choice, font, text

TITLES = {"private": "私人备注", "game": "同游戏提示", "slg": "SLG 公共提示",
          "scene": "场景分类", "field": "数量字段", "box": "区域标注", "skill": "动作结果"}
STATUS = {"pending": "待审核", "approved": "已通过", "disabled": "已禁用", "revoked": "已撤销"}
SCENE = {**SCENES, "inventory": "活动库存"}


class ProfileDialog(simpledialog.Dialog):
    def __init__(self, parent, session):
        self.session, self.accepted = session, False
        super().__init__(parent, "选择本地学习档案")

    def body(self, master):
        entries = self.session.registry.listing()
        self.keys = [r["game_id"] for r in entries] + [None]
        self.game = choice(master, [r["title"] for r in entries] + ["原三国学习中心（旧目录）"])
        self.account, self.role = tk.Entry(master, font=font()), tk.Entry(master, font=font())
        if self.session.storage:
            scope = self.session.storage.scope
            self.game.current(self.keys.index(scope.game_id))
            self.account.insert(0, scope.account_id)
            self.role.insert(0, scope.profile_id)
        for i, (caption, control) in enumerate((("游戏", self.game), ("账号代号", self.account),
                                               ("区服角色代号", self.role))):
            tk.Label(master, text=caption, font=font()).grid(row=i, column=0, sticky="w", padx=8)
            control.grid(row=i, column=1, pady=7, sticky="ew")
        tk.Label(master, text="使用小写英数代号，例如 a 和 role1。请勿填写登录信息。\n"
                 "原学习中心保留旧数据，不自动转入新档案。", font=font(13), justify="left").grid(
                    row=3, columnspan=2, padx=8, pady=7)
        return self.account

    def validate(self):
        game = self.keys[self.game.current()]
        try:
            self.result = Scope(game, self.account.get().strip(), self.role.get().strip()) if game else None
        except ValueError:
            messagebox.showwarning("无效代号", "请使用 1～63 位小写字母、数字、下划线或短横线，"
                                   "以字母或数字开头，避免系统保留名。", parent=self)
            return False
        self.accepted = True
        return True


class KnowledgePage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=parent["bg"])
        self.app, self.s = app, app.session
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        left, right = card(self), card(self)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        left.configure(width=307)
        left.pack_propagate(False)
        right.grid(row=0, column=1, sticky="nsew")
        text(left, "本地示教", 18, bold=True).pack(fill="x", padx=16, pady=(14, 6))
        self.scene, self.kind, self.subject = [choice(left, ("待授权",)) for _ in range(3)]
        self.value = ttk.Combobox(left, font=font())
        for caption, control in (("适用场景", self.scene), ("记录类型", self.kind),
                                 ("字段或历史演示", self.subject), ("标注或提示内容", self.value)):
            text(left, caption, 13, color=SUB).pack(fill="x", padx=16, pady=(9, 3))
            control.pack(fill="x", padx=16)
        self.scene.bind("<<ComboboxSelected>>", lambda _: self.set_scene(self.scenes[self.scene.current()]))
        self.kind.bind("<<ComboboxSelected>>", lambda _: self.set_kind(self.kinds[self.kind.current()]))
        self.subject.bind("<<ComboboxSelected>>", lambda _: self.fill_subject())
        self.hint = text(left, color=SUB, size=13, wraplength=266)
        self.hint.pack(fill="x", padx=16, pady=9)
        self.evidence_window = None
        self.prefill = button(left, "读取自绘库存", self.example)
        self.create = button(left, "保存为待审核记录", self.save, True)
        self.create.pack(fill="x", padx=16, pady=4)
        if not self.s.queue:
            self.prefill.pack(fill="x", padx=16, pady=3)
        self.preview = button(left, "查看示教证据", self.show_evidence)
        self.preview.pack(fill="x", padx=16, pady=3)
        self.export = button(left, "导出本档案已审标签", self.export_labels)
        self.export.pack(side="bottom", fill="x", padx=16, pady=12)

        top = tk.Frame(right, bg="white")
        top.pack(fill="x", padx=14, pady=(10, 6))
        text(top, "审核与修订", 17, bold=True).pack(side="left")
        button(top, "刷新与检索", self.refresh).pack(side="right")
        self.rows = ttk.Treeview(right, columns=("type", "status", "rev", "value"),
                                 show="headings", selectmode="browse", height=6)
        for key, heading, width in (("type", "类型", 106), ("status", "状态", 74),
                                    ("rev", "版本", 52), ("value", "当前内容", 225)):
            self.rows.heading(key, text=heading)
            self.rows.column(key, width=width, minwidth=45, stretch=(key == "value"))
        self.rows.pack(fill="both", expand=True, padx=14)
        self.rows.bind("<<TreeviewSelect>>", self.selected)
        actions = tk.Frame(right, bg="white")
        actions.pack(fill="x", padx=14, pady=7)
        self.approve = button(actions, "审核通过", lambda: self.change("approve"), True)
        self.correct = button(actions, "按左侧纠正", lambda: self.change("correct"))
        self.disable = button(actions, "禁用", lambda: self.change("disable"))
        self.withdraw = button(actions, "撤销", lambda: self.change("withdraw"))
        for b in (self.approve, self.correct, self.disable, self.withdraw):
            b.pack(side="left", padx=(0, 6))
        text(right, "修订历史", bold=True).pack(fill="x", padx=14)
        self.log = self.listing(right, 3)
        text(right, "当前场景可用经验  ·  仅供参考", bold=True, color=MINT).pack(fill="x", padx=14)
        self.matches = self.listing(right, 4)
        self.lookup_timer = None

    @staticmethod
    def listing(parent, height):
        panel = tk.Text(parent, font=font(13), fg=INK, bg="#F3F6FB", relief="flat",
                        height=height, width=40, wrap="word", padx=8, pady=5, state="disabled")
        panel.pack(fill="x", padx=14, pady=(4, 10))
        return panel

    @staticmethod
    def fill(widget, lines):
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", "\n".join(lines))
        widget.config(state="disabled")

    def reset(self):
        self.pause()
        self.rows.delete(*self.rows.get_children())
        self.items = {}
        self.fill(self.log, [])
        self.fill(self.matches, [])
        if not self.s.grant:
            for control in (self.scene, self.kind, self.subject, self.value):
                control.set("")
                control.configure(values=(), state="disabled")
            for b in (self.create, self.prefill, self.export, self.approve, self.disable,
                      self.correct, self.withdraw, self.preview):
                b.config(state="disabled")
            self.hint.config(text="先核对窗口标题，再授权当前档案。")
            return
        self.policy = self.s.teaching.policy
        self.scenes = self.policy.scenes
        self.scene.config(values=[SCENE.get(s, s) for s in self.scenes], state="readonly")
        self.set_scene(self.policy.quantity_scene)
        self.export.config(state="normal")
        if self.app.current == "knowledge":
            self.watch(self.s.teaching.context)

    def pause(self):
        if self.lookup_timer is not None:
            self.after_cancel(self.lookup_timer)
            self.lookup_timer = None
        if self.evidence_window:
            self.evidence_window.destroy()
            self.evidence_window = None

    def watch(self, context):
        self.lookup_timer = None
        if (self.app.current != "knowledge" or not self.s.grant or not self.s.teaching
                or context is not self.s.teaching.context):
            return
        if self.s.store.active() != self.s.grant:
            self.s.grant = self.s.snapshot = None
            self.app.reset()
            self.app.status("本档案授权已撤回，已清空本次显示。")
            return
        self.update_matches()
        self.lookup_timer = self.after(750, self.watch, context)

    def set_scene(self, scene):
        self.scene.current(self.scenes.index(scene))
        self.current_scene = scene
        self.kinds = ["private", "scene", "box"]
        if scene == self.policy.quantity_scene:
            self.kinds.append("field")
        if self.s.spec.skills:
            self.kinds.append("skill")
        self.kinds.extend(level for level in ("game", "slg") if choices(self.policy, scene, level))
        self.kind.configure(values=[TITLES[k] for k in self.kinds], state="readonly")
        self.set_kind("private")
        self.refresh()

    def set_kind(self, kind):
        self.kind.current(self.kinds.index(kind))
        self.current_kind = kind
        self.value.set("")
        self.subject.set("")
        self.subject.config(values=(), state="disabled")
        self.prefill.config(state="disabled")
        self.preview.config(state="disabled" if self.s.queue else "normal")
        self.create.config(state="normal")
        self.value.config(values=(), state="normal")
        self.options = {}
        if kind == "skill":
            self.episodes = self.s.ids()
            if self.episodes:
                self.subject.config(values=[f"演示 {k[:10]}" for k in self.episodes], state="readonly")
                self.subject.current(0)
            self.hint.config(text="从历史轨迹选取已确认的动作，实际场景以动作前帧为准。只读步骤不生成动作标签。")
            self.fill_subject()
            return
        if kind == "field":
            self.subject.config(values=[label for _, label in self.policy.fields], state="readonly")
            self.subject.current(0)
            if hasattr(self.s.teaching.pack, "teaching_example"):
                self.prefill.config(state="normal")
        if kind == "scene":
            self.options = {s: SCENE.get(s, s) for s in self.scenes}
        if kind in ("slg", "game"):
            self.options = choices(self.policy, self.current_scene, kind)
        if self.options:
            options = list(self.options.values())
            self.value.config(values=options, state="readonly")
            self.value.current(0)
        self.hint.config(text={"private": "仅当前角色可见。限 200 字，请勿填写身份或登录信息。",
                              "field": "填写数量整数。读不清请勿猜测或补零。",
                              "box": "输入左上角和宽高，例如 10,20,60,40。",
                              "scene": "选择人工核对后的场景标签。"
                               }.get(kind, "共享范围只接收固定提示代码。审核时须再次确认。"))

    def fill_subject(self):
        self.value.set("")
        if self.current_kind != "skill":
            return
        self.steps = []
        if self.episodes:
            episode = self.s.replay(self.episodes[self.subject.current()])
            self.steps = [(i, s) for i, s in enumerate(episode.steps) if s.point is not None]
        names = [f"{i+1}  {s.before.scene} → {s.after.scene}   {s.skill}" for i,s in self.steps]
        self.value.config(state="readonly", values=names or ["请先完成三国演示"])
        self.value.current(0)
        self.create.config(state="normal" if names else "disabled")
        self.preview.config(state="normal" if names else "disabled")

    def example(self):
        key = self.policy.fields[self.subject.current()][0]
        values = self.s.teaching.pack.teaching_example()
        self.value.set(str(values[key]) if key in values else "")
        self.app.status("只读取了内置自绘卡片。请核对后保存。")

    def show_evidence(self):
        from PIL import Image, ImageTk
        self.s.require()
        if self.s.queue:
            episode = self.s.replay(self.episodes[self.subject.current()])
            index = self.steps[self.value.current()][0]
            step = episode.steps[index]
            images = [("操作前", Image.open(BytesIO(step.before.png))),
                      ("操作后", Image.open(BytesIO(step.after.png)))]
        else:
            env = self.s.teaching.pack.environment()
            env.bind(self.s.teaching.context.session_id)
            images = [("自绘库存  ·  仅限离线示例", Image.fromarray(env.capture().pixels[:, :, ::-1]))]
        if self.evidence_window:
            self.evidence_window.destroy()
        win = self.evidence_window = tk.Toplevel(self)
        win.title("示教证据")
        win.transient(self.app.root)
        for i, (title, image) in enumerate(images):
            image.thumbnail((750, 500))
            photo = ImageTk.PhotoImage(image, master=win)
            label = tk.Label(win, text=title, compound="top", image=photo, font=font())
            label.image = photo
            label.grid(row=0, column=i, padx=8, pady=10)

    def content(self):
        if self.options:
            return list(self.options)[self.value.current()]
        return self.value.get().strip()

    def save(self):
        m, kind = self.s.teaching, self.current_kind
        if kind == "skill":
            row = m.from_step(self.episodes[self.subject.current()], self.steps[self.value.current()][0])
        elif kind in ("private", "game", "slg"):
            row = self.s.experience.record(self.current_scene, kind, self.content())
        else:
            key = self.policy.fields[self.subject.current()][0] if kind == "field" else None
            row = m.record(self.current_scene, kind, self.content(), field_id=key)
        if row.scene != self.current_scene:
            self.set_scene(row.scene)
        self.refresh(row.id)
        self.app.status("已保存待审核记录，未启用任何动作。")

    def describe(self, row):
        if row.kind == "tip":
            return choices(self.policy, row.scene, row.level).get(row.value, row.value)
        if row.kind == "field" and row.evidence:
            key = row.evidence.split("/")[-1]
            return f"{dict(self.policy.fields).get(key, key)}   {row.value}"
        return row.value

    def refresh(self, select=None):
        if not self.s.grant:
            return
        m = self.s.teaching
        rows = m.entries() + self.s.experience.entries()
        self.items = {r.id: r for r in rows if r.scene == self.current_scene}
        self.rows.delete(*self.rows.get_children())
        for r in self.items.values():
            label = TITLES[r.level if r.kind == "tip" else r.kind]
            self.rows.insert("", "end", iid=r.id, values=(label, STATUS[r.status], r.revision, self.describe(r)))
        if select in self.items:
            self.rows.selection_set(select)
            self.rows.see(select)
        self.selected()
        self.update_matches()

    def update_matches(self):
        matches = self.s.experience.retrieve(self.current_scene)
        self.fill(self.matches, [f"{TITLES[r.level]}  ·  {r.reason}\n{r.text}" for r in matches] or
                  ["暂无可复用的已审核经验。"])

    def selection(self):
        ids = self.rows.selection()
        return self.items.get(ids[0]) if ids else None

    def selected(self, event=None):
        row = self.selection()
        live = row and row.compatible() and row.status != "revoked"
        for control, allowed in ((self.approve, live and row.status == "pending"),
                                 (self.correct, live and row.kind != "skill"),
                                 (self.disable, live and row.status == "approved"),
                                 (self.withdraw, row and row.status != "revoked")):
            control.configure(state="normal" if allowed else "disabled")
        history = self.s.teaching.history(row) if row and self.s.grant else []
        self.fill(self.log, [f"v{r.revision}  {r.created}   {STATUS[r.status]}    {self.describe(r)}" for r in history])
        self.log.see("end")
        if row and not row.compatible():
            self.app.status("原版本记录仅供查阅，当前规则不复用。")
            return
        if row and row.kind == "skill":
            self.set_kind("skill")
            episode_id, step = row.evidence.split("/")
            if episode_id in self.episodes:
                self.subject.current(self.episodes.index(episode_id))
                self.fill_subject()
                for i, (step_index, _) in enumerate(self.steps):
                    if step_index == int(step):
                        self.value.current(i)
        elif row:
            self.set_kind(row.level if row.kind == "tip" else row.kind)
            if row.kind == "field" and row.evidence:
                self.subject.current(list(dict(self.policy.fields)).index(row.evidence.split("/")[-1]))
            if row.value in self.options:
                self.value.current(list(self.options).index(row.value))
            else:
                self.value.set(row.value)

    def change(self, operation):
        m, row = self.s.teaching, self.selection()
        if not row:
            return
        if operation == "correct":
            kind = row.level if row.kind == "tip" else row.kind
            if self.current_kind != kind or (row.kind == "field" and row.evidence and
                    row.evidence != "field/" + self.policy.fields[self.subject.current()][0]):
                raise ValueError("纠正时不能替换类型或字段，请重新选择原记录。")
            updated = m.correct(row, self.content())
        else:
            shared = operation == "approve" and row.level != "private"
            if shared or operation == "withdraw":
                prompt = (f"发布为「{TITLES[row.level]}」？\n仅共享固定提示，其他对应档案可见。"
                          if shared else "撤销此记录并使相应导出失效？修订历史仍保留至撤回授权。")
                if not messagebox.askyesno("确认审核范围", prompt, default="no", parent=self):
                    return
            updated = m.approve(row, share=shared) if operation == "approve" else getattr(m, operation)(row)
        self.refresh(updated.id)
        self.app.status(f"已更新至 v{updated.revision}  ·  {STATUS[updated.status]}")

    def export_labels(self):
        path = self.s.teaching.export()
        self.app.status(f"仅导出当前档案的已审核标签，保存在 learning/labels/{path.name}")
