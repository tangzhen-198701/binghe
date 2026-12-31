"""User-selected test windows and PNGs. Reviews cannot issue device actions."""
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from game_packs.sgbh.agent.observation import Observation, compare, cover, load_image
from .calibration import Calibration, SLOTS
from .browser_frames import windows
from .observer import Observer, Result
from .style import BG, BLUE, INK, LIGHT, MINT, SCENES, SUB, button, choice, font, panels, text
from .viewer import Viewer

STATUS = {"blocked": "拦截", "rules": "规则", "agree": "一致", "conflict": "冲突", "abstain": "弃权",
          "discovery": "待命名", "paid": "付费拦截"}
REASON = {"risk": "可能涉及隐私或敏感操作", "unknown": "未知页面或控件证据不足",
          "ocr": "OCR 不可用或无可核实文字", "size": "画面尺寸异常"}
HINT = {"drawer.open": "展开队列栏", "queue.read": "读取队列", "notice.close": "公告关闭键"}
END = {"source": "读取失败。请选择不透明的本机 PNG，最大 32 MiB、1600 万像素。",
       "window": "窗口已变化、最小化或采集失败。已停止，请确认游戏标签页后重新选择。",
       "layout": "未找到完整游戏区域。请校准区域，长屏内容重排时暂停使用。",
       "ambiguous": "画面里有多个可能的游戏区域。请调整窗口后重试，或点「校准」用同尺寸窗口截图框选游戏区。",
       "stale": "截图尺寸已改变。请重新校准或切回自动定位。",
       "ocr": "识别失败，请检查本地中文 OCR。", "model": "模型测试失败，请检查训练解释器和权重。",
       "paused": "已暂停。请人工核对最后一条记录，确认后重新选择文件继续。",
       "done": "本轮观察结束。结果仅在内存中，离开页面将清空未保存记录。"}
LABELS = {**SCENES, "unknown": "其他 / 未知"}


class ShadowPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.rows = []
        self.worker = self.timer = None
        self.models = []
        left, middle, right = panels(self, 254, 252)
        text(left, "授权测试画面", 17, bold=True).pack(fill="x", padx=12, pady=12)
        self.model = choice(left, ["仅使用本地规则"])
        self.model.pack(fill="x", padx=12)
        devices = tk.Frame(left, bg="white")
        devices.pack(fill="x", padx=12, pady=(6,0))
        self.device = choice(devices, ["自动定位"])
        self.device.pack(side="left", fill="x", expand=True)
        self.adjust = button(devices, "校准", self.calibrate)
        self.adjust.config(padx=6)
        self.adjust.pack(side="left", padx=(4,0))
        self.forget = button(devices, "移除", self.remove)
        self.forget.config(padx=6)
        self.forget.pack(side="left", padx=(4,0))
        self.live = button(left, "选择浏览器窗口", self.pick_window, True)
        if sys.platform == "win32":
            self.live.pack(fill="x", padx=12, pady=6)
        else:
            tk.Label(left, text="请用本地 PNG 回放", bg="white", fg=SUB).pack(pady=6)
        files = tk.Frame(left, bg="white")
        files.pack(fill="x", padx=12)
        self.load = button(files, "PNG 回放", lambda: self.pick(False))
        self.load.pack(side="left", expand=True, fill="x")
        self.watch = button(files, "监看 PNG", lambda: self.pick(True))
        self.watch.pack(side="left", expand=True, fill="x", padx=(6,0))
        self.discover = tk.BooleanVar(self)
        self.discover_btn = tk.Checkbutton(left, text="发现新场景 · 暂停后标注", variable=self.discover,
                                           font=font(13), bg="white", fg=INK)
        self.discover_btn.pack(anchor="w", padx=9, pady=(4,0))
        actions = tk.Frame(left, bg="white")
        actions.pack(fill="x", padx=12, pady=7)
        button(actions, "暂停核对", self.pause).pack(side="left", expand=True, fill="x")
        button(actions, "清空本轮", lambda: self.cancel(notify=True)).pack(side="left", expand=True, fill="x", padx=(6,0))
        self.summary = text(left, size=12, color=SUB, wraplength=225)
        self.summary.pack(fill="x", padx=12)
        holder = tk.Frame(left, bg="white")
        holder.pack(fill="both", expand=True, padx=10, pady=8)
        bar = tk.Scrollbar(holder)
        self.listing = tk.Listbox(holder, font=font(13), bd=0, exportselection=False,
                                  highlightthickness=0, fg=INK, selectbackground=LIGHT,
                                  selectforeground=BLUE, yscrollcommand=bar.set)
        bar.config(command=self.listing.yview)
        bar.pack(side="right", fill="y")
        self.listing.pack(fill="both", expand=True)
        self.listing.bind("<<ListboxSelect>>", lambda _: self.inspect())
        toolbar = tk.Frame(middle, bg="white")
        toolbar.pack(fill="x", padx=8, pady=8)
        self.preview_mode = text(toolbar, "完整预览", 13, bold=True)
        self.preview_mode.pack(side="left")
        self.undo_btn = button(toolbar, "撤销", self.undo)
        self.original_btn = button(toolbar, "核对保存图", self.toggle_preview)
        for btn in (self.undo_btn, self.original_btn):
            btn.config(padx=6)
            btn.pack(side="right", padx=2)
        self.full_preview = False
        self.expiry = None
        self.viewer = Viewer(middle, on_box=self.mask)
        self.viewer.pack(fill="both", expand=True, padx=8)
        self.viewer.bind("<Escape>", lambda _: self.hide_original())
        text(middle, "完整预览仅供本机查看 · 保存前核对脱敏图", 13, color=MINT).pack(pady=9)
        text(right, "规则与模型对比", 17, bold=True).pack(fill="x", padx=12, pady=12)
        self.detail = text(right, size=13, color=INK, wraplength=224)
        self.detail.pack(fill="x", padx=12)
        text(right, "人工核对", 15, bold=True).pack(fill="x", padx=12, pady=12)
        annotation = tk.Frame(right, bg="white")
        annotation.pack(fill="x", padx=12)
        self.names = dict(LABELS)
        self.label = choice(annotation, ["请选择正确场景", *LABELS.values()])
        self.label.pack(side="left", expand=True, fill="x")
        self.create = button(annotation, "新建", self.new_scene)
        self.create.config(padx=7)
        self.create.pack(side="left", padx=(4,0))
        self.commit = button(right, "确认脱敏并保存", self.save, True)
        self.commit.pack(fill="x", padx=12, pady=8)
        self.count = button(right, "查看已保存", self.history)
        self.count.pack(fill="x", padx=12)
        text(right, "仅保存手动确认的遮罩图和分类记录。请遮住残留的昵称、聊天及账号。"
             "样本与模拟训练集隔离，不自动训练。", 12, color=SUB, wraplength=218).pack(
                 fill="x", padx=12, pady=9)
        self.clear()

    @property
    def busy(self):
        return self.worker is not None

    def clear(self):
        self.source_session = None
        self.full_preview = False
        if self.expiry is not None:
            self.after_cancel(self.expiry)
            self.expiry = None
        self.edits = {}
        self.preview_mode.config(text="完整预览")
        self.undo_btn.config(state="disabled")
        self.original_btn.config(state="disabled")
        self.create.config(state="disabled")
        self.label.config(state="disabled")
        self.rows.clear()
        self.labels = {}
        self.listing.delete(0, "end")
        self.viewer.clear()
        self.summary.config(text="单次最多 30 张 · 持续观察最长 5 分钟")
        self.detail.config(text="支持游戏浏览器窗口或 PNG。\n只读观察，无点击权限。")
        self.label.current(0)
        self.commit.config(state="disabled")

    def refresh(self):
        self.clear()
        self.discover.set(False)
        self.reload_names()
        manager = self.app.session.models
        if manager:
            active = manager.active()
            self.models = [active] if active else []
        else:
            self.models = list(self.app.lab.models)
        self.model.config(values=["仅使用本地规则", *[p.name[:8] for p in self.models]])
        self.model.current(0)
        self.devices()
        self.controls()

    def reload_names(self):
        session = self.app.session
        self.names = dict(LABELS)
        if session.grant:
            for key in session.store.scene_names(session.require()):
                self.names[key] = key.split(":", 1)[1]
        self.label.config(values=["请选择正确场景", *self.names.values()])
        self.label.current(0)

    def new_scene(self):
        if (self.busy or not self.listing.curselection()
                or self.rows[self.listing.curselection()[0]].state.reason not in ("known", "discovery")):
            self.app.status("请先暂停并选中可审核的脱敏画面。")
            return
        name = simpledialog.askstring("新建场景", "请输入 2 至 16 个汉字或英文字母，例如建筑详情。\n不要使用账号、昵称等个人信息。",
                                      parent=self.app.root)
        if not name:
            return
        from gui_agent.learning_store import valid_scene_name
        name = name.strip()
        key = "自定义:" + name
        if not valid_scene_name(key):
            self.app.status("名称无效。仅支持 2 至 16 个汉字或英文字母，不能包含敏感词。")
            return
        if name not in self.names.values():
            self.names[key] = name
            self.label.config(values=["请选择正确场景", *self.names.values()])
        self.label.current(list(self.names.values()).index(name)+1)
        self.app.status("名称尚未保存。请检查遮罩，确认后点击「确认脱敏并保存」。")

    def devices(self, selected=0):
        session = self.app.session
        self.profiles = session.store.regions(session.require()) if session.grant else {}
        self.slots = [0, *sorted(self.profiles)]
        self.device.config(values=["自动定位", *[SLOTS[n-1] for n in self.slots[1:]]])
        self.device.current(self.slots.index(selected))

    def calibrate(self):
        session = self.app.session
        grant = session.require()
        path = filedialog.askopenfilename(parent=self.app.root, title="选择无隐私的校准图", filetypes=[("PNG","*.png")])
        if not path or not messagebox.askyesno("仅本次预览原图",
                "校准将显示整张未遮挡的截图。请确认已获授权且不含私人信息。不会保存原图或路径。",
                parent=self.app.root, default="no"):
            return
        def save(slot, region):
            session.store.set_region(grant, slot, region)
            self.devices(slot)
            self.app.status("已选择校准区域。窗口移动后请重新校准或改用自动定位。")
        if session.require() == grant:
            slot = self.slots[self.device.current()]
            Calibration(self.app.root, load_image(Path(path)), max(0, slot-1), save)

    def remove(self):
        slot = self.slots[self.device.current()]
        if not slot:
            self.app.status("请先从下拉框选择要移除的校准设置。")
        elif messagebox.askyesno("移除校准", f"移除「{SLOTS[slot-1]}」的区域设置？", parent=self.app.root, default="no"):
            session = self.app.session
            session.store.set_region(session.require(), slot, None)
            self.devices()

    def controls(self):
        grant = self.app.session.grant
        for b in (self.load, self.watch, self.adjust, self.forget, self.live, self.discover_btn):
            b.config(state="normal" if grant and not self.busy else "disabled")
        self.device.config(state="readonly" if grant and not self.busy else "disabled")
        self.model.config(state="disabled" if self.busy else "readonly")
        n = self.app.session.store.review_count(grant) if grant else 0
        self.count.config(text=f"查看已保存  ·  {n} 张", state="normal" if n and not self.busy else "disabled")

    def history(self):
        if self.busy or not messagebox.askyesno("查看本地影子样本",
                "清空本轮预览并读取最近 30 张已核对的脱敏图？", parent=self.app.root, default="no"):
            return
        self.grant = self.app.session.require()
        records = self.app.session.store.recent_reviews(self.grant)
        self.clear()
        self.reload_names()
        for i, record in enumerate(records):
            reason = "discovery" if record["rule"] == "unknown" else "known"
            state = Observation(reason, record["rule"], png=record["png"])
            pred, score = record["predicted"], record["score"]
            status = compare(state, pred, score) if pred else "rules"
            if reason == "discovery":
                status = "discovery"
            self.rows.append(Result(state, status, pred, score, record["version"]))
            self.labels[i] = record["label"]
            self.listing.insert("end", f"{i+1:02}   已核对 · {self.names[record['label']]}")
        self.summary.config(text="已核对样本 · 最近 30 张")
        if records:
            self.listing.selection_set(0)
            self.inspect()
        self.app.status("历史结果对应当时的模型和遮罩，未重新推理。")

    def pick(self, watch):
        select = filedialog.askopenfilename if watch else filedialog.askopenfilenames
        files = select(parent=self.app.root, filetypes=[("PNG", "*.png")], title="选择授权测试截图")
        if files:
            self.begin([Path(files)] if watch else list(map(Path, files)), watch)

    def pick_window(self):
        self.app.session.require()
        options = windows()
        if not options:
            self.app.status("未找到游戏窗口。请在 Windows Chrome 或 Edge 中打开三国冰河时代，保持游戏标签可见、窗口未最小化。")
            return
        index = 1
        if len(options) > 1:
            index = simpledialog.askinteger("选择游戏窗口", "请输入窗口序号\n" + "\n".join(
                f"{i}   {w.title}  ·  {w.hwnd}" for i,w in enumerate(options, 1)),
                minvalue=1, maxvalue=len(options), parent=self.app.root)
        if index:
            self.begin([], True, browser=options[index-1])

    def begin(self, paths, watch=False, *, browser=None):
        if self.busy:
            return
        grant = self.app.session.require()
        index = self.model.current()
        model = self.models[index-1] if index > 0 else None
        scope = "每隔至少 2 秒读取同一路径的新图，最长 5 分钟。" if watch else f"读取所选 {len(paths)} 个文件。"
        if browser:
            scope = (f"只读窗口「{browser.title}」 · {browser.hwnd}。每帧间隔至少 2 秒，最长 5 分钟。"
                     "请使用独立游戏窗口，不要切换标签。校验窗口标题与进程，不能核验网址。")
        if self.discover.get():
            scope += "\n允许在内存预览未命中风险规则的新场景，发现后暂停，不送模型。"
        scope += "\n本轮完整显示游戏区，头像和聊天等内容可能可见。原图仅在本机内存保留最多 5 分钟，不保存、不送模型。"
        if not messagebox.askyesno("本轮只读授权", scope + "\n仅选择已授权且无私人信息的测试画面。"
                "本地 OCR 和规则读取原图，所选模型只接收遮罩图。遇风险或未知画面停止。"
                "\n开始将清空上轮预览，保存样本另需确认。是否授权本轮？",
                default="no", parent=self.app.root):
            return
        if self.app.session.require() != grant:
            return
        manager = self.app.session.models
        self.binding = manager.binding() if model and manager else None
        if model and manager and (not self.binding or self.binding[0] != model):
            self.app.status("影子模型已切换或失效，请刷新后重新选择。")
            self.refresh()
            return
        region = self.profiles.get(self.slots[self.device.current()])
        worker = Observer(paths, watch, Path(self.app.training.python.get().strip()), model, region,
                          browser=browser, discover=self.discover.get(), allow_original=True,
                          fingerprint=self.binding[1] if self.binding else None)
        if model and manager:
            worker.labels = manager.labels(model)
        self.clear()
        self.source_session = uuid4().hex
        self.expiry = self.after(300000, self.expire_originals)
        self.worker, self.grant = worker, grant
        self.controls()
        self.app.status("正在只读观察所选来源。画面去重，不会点击或自动保存。")
        threading.Thread(target=worker.run, daemon=True).start()
        self.timer = self.after(120, self.poll)

    def poll(self):
        self.timer = None
        if self.app.session.store.active() != self.grant:
            self.cancel()
            self.app.session.grant = None
            self.app.reset()
            self.app.status("授权已失效，观察已停止。")
            return
        while True:
            try:
                item = self.worker.events.get_nowait()
            except queue.Empty:
                self.timer = self.after(120, self.poll)
                return
            manager = self.app.session.models
            if self.binding and (not manager or self.binding != manager.binding()):
                self.cancel()
                self.clear()
                self.app.status("影子模型已失效，本轮结果已丢弃。")
                return
            if isinstance(item, str):
                self.worker = None
                self.controls()
                self.inspect()
                if item == "paused" and self.rows and self.rows[-1].status == "paid":
                    self.app.status("检测到付费推广，已暂停。仅允许本地查看，不推理、不保存、不操作。")
                elif item == "paused" and self.rows and self.rows[-1].status == "discovery":
                    self.app.status("已发现新场景。点击右侧「新建」输入名称，再确认脱敏并保存。")
                else:
                    self.app.status(END[item])
                return
            if not self.expiry:
                item = replace(item, original=None)
            self.rows.append(item)
            title = "疑似付费推广" if item.status == "paid" else LABELS.get(item.state.scene, "停止观察")
            self.listing.insert("end", f"{len(self.rows):02}   {STATUS[item.status]}   {title}")
            self.listing.selection_clear(0, "end")
            self.listing.selection_set("end")
            self.listing.see("end")
            self.summary.config(text="  ".join(f"{v} {sum(r.status == k for r in self.rows)}"
                                               for k, v in STATUS.items() if any(r.status == k for r in self.rows)))
            self.inspect()

    def inspect(self):
        self.full_preview = False
        if not self.listing.curselection():
            return
        index = self.listing.curselection()[0]
        row = self.rows[index]
        s = row.state
        self.full_preview = bool(row.original and s.png)
        self.label.current(list(self.names).index(self.labels[index])+1 if index in self.labels else 0)
        self.preview_controls(index)
        if not s.png:
            self.viewer.clear()
            self.detail.config(text=REASON[s.reason] + "\n已拦截，未送入模型。")
            return
        self.viewer.show(row.original if self.full_preview else s.png)
        if s.reason == "paid":
            self.detail.config(text="疑似付费礼包 · 已暂停\n可核对商品与价格。禁止模型推理、保存和任何游戏操作。")
            return
        if s.reason == "discovery":
            self.detail.config(text="规则未识别 · 已暂停\n未发送给模型。请选择场景或点击「新建」。")
            return
        pred = (f"{SCENES.get(row.prediction,row.prediction)}  {row.score:.1%}"
                if row.prediction and row.score is not None else "未启用")
        count = f"\n队列    {s.count[0]} / {s.count[1]}" if s.count else ""
        if s.region:
            x, y, w, h = s.region.box
            count += f"\n原图    {s.region.size[0]} × {s.region.size[1]}\n区域    ({x}, {y})   {w} × {h}"
        self.detail.config(text=f"规则    {SCENES[s.scene]}\n模型    {pred}\n对比    {STATUS[row.status]}"
                           f"\n规则候选    {HINT.get(s.hint, '历史记录')}{count}\n版本    {row.version or '规则模式'}")

    def preview_controls(self, index):
        row = self.rows[index]
        manual = bool(self.edits.get(index))
        mode = "完整预览" if self.full_preview else ("手动遮挡" if manual else "脱敏预览")
        self.preview_mode.config(text=mode, fg=INK)
        self.original_btn.config(text="核对脱敏图" if self.full_preview else "查看原图",
                                 state="normal" if row.original else "disabled")
        self.undo_btn.config(state="normal" if manual and not self.full_preview else "disabled")
        editable = not self.busy and row.state.reason in ("known", "discovery") and row.state.png
        for b in (self.create, self.commit):
            b.config(state="normal" if editable else "disabled")
        self.commit.config(text="核对保存图" if self.full_preview and editable else "确认脱敏并保存")
        self.label.config(state="readonly" if editable else "disabled")

    def expire_originals(self):
        self.expiry = None
        self.hide_original()
        self.rows[:] = [replace(row, original=None) for row in self.rows]
        self.original_btn.config(state="disabled")

    def toggle_preview(self):
        if not self.listing.curselection():
            return
        index = self.listing.curselection()[0]
        row = self.rows[index]
        if not row.original or self.app.session.require() != self.grant:
            return
        self.full_preview = not self.full_preview
        self.viewer.show(row.original if self.full_preview else row.state.png)
        self.preview_controls(index)

    def hide_original(self):
        if self.full_preview:
            self.full_preview = False
            self.viewer.clear()
            if self.listing.curselection():
                index = self.listing.curselection()[0]
                self.preview_controls(index)
                self.viewer.show(self.rows[index].state.png)

    def undo(self):
        if self.full_preview or not self.listing.curselection():
            return
        i = self.listing.curselection()[0]
        if not self.edits.get(i):
            return
        base, boxes = self.edits[i]
        boxes.pop()
        png = base
        for box in boxes:
            png = cover(png, box)
        if not boxes:
            del self.edits[i]
        row = self.rows[i]
        self.rows[i] = replace(row, state=replace(row.state, png=png))
        self.viewer.show(png)
        self.preview_controls(i)

    def mask(self, box):
        if self.full_preview:
            return
        if self.listing.curselection():
            i = self.listing.curselection()[0]
            row = self.rows[i]
            if row.state.png:
                x, y, w, h = box
                rect = (x, y, x+w, y+h)
                state = replace(row.state, png=cover(row.state.png, rect))
                self.edits.setdefault(i, (row.state.png, []))[1].append(rect)
                self.rows[i] = replace(row, state=state)
                self.viewer.show(state.png)
                self.preview_controls(i)

    def save(self):
        if self.full_preview:
            self.hide_original()
            self.app.status("请核对将保存的脱敏图，可拖框追加遮挡。确认无隐私后再保存。")
            return
        if self.busy:
            self.app.status("请先暂停核对，再确认样本。")
            return
        if not self.listing.curselection() or self.label.current() <= 0:
            self.app.status("请先选择记录并指定正确场景。")
            return
        row = self.rows[self.listing.curselection()[0]]
        label = list(self.names)[self.label.current()-1]
        if row.state.reason not in ("known", "discovery") or not row.state.png or not messagebox.askyesno("保存当前脱敏图",
                "确认画面已获授权且不含账号、私聊、昵称等隐私？\n仅保存当前遮罩图和分类记录，同图更新标注。",
                parent=self.app.root, default="no"):
            return
        session = self.app.session
        if session.require() != self.grant:
            return
        session.store.save_observation(self.grant, row.state, label, row.prediction, row.version,
                                       confirmed=True, score=row.score,source_session=self.source_session)
        index = self.listing.curselection()[0]
        self.labels[index] = label
        self.edits.pop(index, None)
        self.rows[index] = replace(row, original=None)
        self.preview_controls(index)
        self.listing.delete(index)
        self.listing.insert(index, f"{index+1:02}   已核对 · {self.names[label]}")
        self.listing.selection_set(index)
        self.controls()
        self.app.status("已保存本地脱敏图。可到「场景管理」审核并单独授权训练。"
                        if session.storage and label.startswith("自定义:") and self.source_session else
                        "已保存本地脱敏审核记录，模拟训练集未变化。")

    def pause(self):
        if not self.busy:
            return
        self.cancel(keep=True)
        self.app.status("已暂停，保留本轮预览。可选择记录、追加遮挡并人工核对。")

    def cancel(self, keep=False, notify=False):
        if self.timer:
            self.after_cancel(self.timer)
        if self.worker:
            self.worker.cancel()
        self.worker = self.timer = None
        if keep:
            self.inspect()
        else:
            self.clear()
        if self.app.session.grant and self.app.session.store.active() == self.app.session.grant:
            self.controls()
        if notify:
            self.app.status("已停止并清空本轮预览。")
