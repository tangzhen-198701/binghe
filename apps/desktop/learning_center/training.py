"""Local scene training panel. Torch runs only in the explicit worker process."""
import json
import sqlite3
import tkinter as tk
from collections import Counter
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .job import Job
from .style import BG, INK, SUB, BLUE, LIGHT, LINE, SCENES, font, card, text, button


ERRORS = {
    "invalid_checkpoint": "断点不匹配。请使用相同的数据、设备和训练选项，并增加目标总轮数。",
    "low_memory": "显存余量低于 256 MiB，训练已停止。可从上个完整轮次继续。",
    "checkpoint_busy": "无法写入断点，请检查目录。",
    "invalid_arguments": "请检查设备、训练轮数和初始化方式。",
    "output_exists": "模型目录已存在，请重新开始训练。",
    "missing_weights": "未找到预训练权重。请先准备本地权重，或选择随机初始化。",
    "invalid_weights": "预训练权重校验失败，请检查本地文件。",
    "invalid_dataset": "数据集校验失败，请重新审核并冻结。",
    "dataset_changed": "数据集已失效，请重新冻结。",
    "unavailable_device": "所选设备不可用，请改选自动或 CPU。",
    "nonfinite_loss": "损失值异常，训练已停止。",
    "missing_dependencies": "请使用已安装 PyTorch、TorchVision 和 Pillow 的解释器。",
    "training_failed": "训练失败，请检查训练环境、显存和数据集。",
    "cancelled": "已停止本轮训练。",
}


def error_text(code):
    return ERRORS.get(code, ERRORS["training_failed"])


def metric_line(event):
    return (f"第 {event['epoch']}/{event['epochs']} 轮   训练损失 {event['loss']:.3f}   "
            f"验证损失 {event['val_loss']:.3f}   准确率 {event['val_accuracy']:.1%}   "
            f"宏 F1 {event['macro_f1']:.1%}")


def split_counts(doc, grant, allowed=SCENES):
    if not isinstance(doc, dict) or doc.get("version") != 1 or doc.get("grant_id") != grant:
        raise ValueError("数据集授权不一致。")
    rows = doc.get("samples")
    if not isinstance(rows, list) or not rows:
        raise ValueError("冻结样本清单无效。")
    splits = {"train": Counter(), "val": Counter()}
    for row in rows:
        if (not isinstance(row, dict) or row.get("scene") not in tuple(allowed)
                or row.get("split") not in ("train", "val")):
            raise ValueError("样本分类或分组无效。")
        splits[row["split"]][row["scene"]] += 1
    return splits["train"], splits["val"]


class TrainingPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.session = app.session
        self.job = self.output = self._timer = None
        self._grant = self._snapshot = None
        self.python = tk.StringVar(self, str(app.python))
        self.epochs = tk.StringVar(self, "3")
        self.init = tk.StringVar(self, "pretrained")
        self.device = tk.StringVar(self, "auto")
        self.columnconfigure(0, weight=2, uniform="panel")
        self.columnconfigure(1, weight=3, uniform="panel")
        self.rowconfigure(0, weight=1)
        self._dataset_panel()
        self._training_panel()
        self.refresh()

    @property
    def busy(self):
        return self.job is not None and not self.job.done

    def _dataset_panel(self):
        panel = card(self)
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)
        text(panel, "场景数据集", 18, bold=True).grid(row=0, sticky="w", padx=18, pady=(16, 5))
        self.summary = text(panel, "", 13, color=SUB)
        self.summary.grid(row=1, sticky="w", padx=18, pady=(0, 14))
        table = tk.Frame(panel, bg=panel["bg"])
        table.grid(row=2, sticky="ew", padx=18)
        self.counts = {}
        for col, name in enumerate(("场景", "已通过", "训练", "验证")):
            table.columnconfigure(col, weight=1)
            text(table, name, 13, color=SUB, anchor="w" if not col else "center").grid(
                row=0, column=col, sticky="ew", pady=(0, 5))
        tk.Frame(table, height=1, bg=LINE).grid(row=1, columnspan=4, sticky="ew")
        names = list(SCENES.items())
        if self.session.storage:
            names.append(("custom","自定义场景"))
        for row, (scene, name) in enumerate([*names, ("total", "合计")], 2):
            total = scene == "total"
            text(table, name, bold=total).grid(row=row, column=0, sticky="w", pady=6)
            cells = self.counts[scene] = []
            for col in (1, 2, 3):
                label = text(table, "—", bold=total, color=BLUE if total else INK)
                label.grid(row=row, column=col, pady=6)
                cells.append(label)
        self.hint = text(panel, "", 13, color=SUB, wraplength=288, justify="left")
        self.hint.grid(row=3, sticky="sw", padx=18, pady=10)
        self.freeze_btn = button(panel, "冻结已审核样本", self.freeze)
        if self.session.storage:
            self.freeze_btn.configure(text="仅冻结模拟样本")
        self.freeze_btn.grid(row=4, sticky="ew", padx=18, pady=(0, 16))

    def _training_panel(self):
        panel = card(self)
        panel.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        inner = tk.Frame(panel, bg=panel["bg"])
        inner.pack(fill="both", expand=True, padx=18, pady=16)
        text(inner, "MobileNetV3-Small", 18, bold=True).pack(anchor="w")
        text(inner, "仅在本机训练场景分类器，产物不会自动部署。", 13, color=SUB).pack(
            anchor="w", pady=(4, 12))
        runtime = tk.Frame(inner, bg=inner["bg"])
        runtime.pack(fill="x")
        text(runtime, "训练解释器", 13).pack(side="left", padx=(0, 8))
        self.browse = button(runtime, "选择", self._choose)
        self.browse.pack(side="right", padx=(8, 0))
        self.path = ttk.Entry(runtime, textvariable=self.python, width=8, font=font(13))
        self.path.pack(side="left", fill="x", expand=True, ipady=3)
        self.path.xview_moveto(1)
        opts = tk.Frame(inner, bg=inner["bg"])
        opts.pack(fill="x", pady=(10, 4))
        text(opts, "设备", 13).pack(side="left", padx=(0, 8))
        self.devices = ttk.Combobox(opts, textvariable=self.device, width=9, font=font(13),
                                    values=("auto", "cpu", "cuda", "mps"), state="readonly")
        self.devices.pack(side="left", ipady=2)
        text(opts, "轮数", 13).pack(side="left", padx=(20, 8))
        self.spin = ttk.Spinbox(opts, textvariable=self.epochs, width=6, font=font(13), from_=1, to=100)
        self.spin.pack(side="left", ipady=2)
        text(opts, "1–100", 12, color=SUB).pack(side="left", padx=7)
        methods = tk.Frame(inner, bg=inner["bg"])
        methods.pack(fill="x", pady=5)
        self.inputs = [self.browse, self.path, self.spin]
        for name, key in (("本地预训练权重", "pretrained"), ("随机初始化", "scratch")):
            radio = tk.Radiobutton(methods, text=name, font=font(13), variable=self.init, value=key,
                                   bg=inner["bg"], activebackground=inner["bg"], fg=INK)
            radio.pack(side="left", padx=(0, 14))
            self.inputs.append(radio)
        options = tk.Frame(inner, bg=inner["bg"])
        options.pack(fill="x")
        self.resume, self.eco, self.augment = (tk.BooleanVar(self) for _ in range(3))
        for name, var in (("低负载", self.eco), ("边框增强", self.augment), ("从断点续训", self.resume)):
            check = tk.Checkbutton(options, text=name, variable=var, font=font(13),
                                   bg=inner["bg"], activebackground=inner["bg"], fg=INK)
            check.pack(side="left", padx=(0,12))
            self.inputs.append(check)
        actions = tk.Frame(inner, bg=inner["bg"])
        actions.pack(fill="x", pady=(4, 12))
        self.start_btn = button(actions, "开始训练", self.train, primary=True)
        self.start_btn.pack(side="left")
        self.stop_btn = button(actions, "停止", self.cancel)
        self.stop_btn.pack(side="left", padx=8)
        self.copy_btn = button(actions, "复制模型目录", self._copy)
        self.copy_btn.pack(side="right")
        self.progress = ttk.Progressbar(inner, mode="determinate")
        self.progress.pack(fill="x")
        self.metrics = text(inner, "等待训练", 13, bold=True, color=BLUE)
        self.metrics.pack(anchor="w", pady=(9, 6))
        body = tk.Frame(inner, bg=LIGHT)
        body.pack(fill="both", expand=True)
        self.log = tk.Text(body, width=1, height=3, wrap="char", font=font(13), fg=INK,
                           bg=LIGHT, state="disabled", borderwidth=0, padx=10, pady=7, spacing3=3)
        scroll = ttk.Scrollbar(body, command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.config(yscrollcommand=scroll.set)
        self.log.pack(fill="both", expand=True)

    def _choose(self):
        path = filedialog.askopenfilename(parent=self, title="选择本机训练环境的 Python 解释器",
                                          filetypes=(("Python", "python*"),))
        if path:
            self.python.set(path)
            self.path.xview_moveto(1)

    def _write(self, value):
        self.log.configure(state="normal")
        if value:
            self.log.insert("end", value + "\n")
            self.log.see("end")
        else:
            self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _reset(self):
        self._stop()
        self.job = self.output = None
        self._write("")
        self.metrics.configure(text="等待训练")
        self.progress.configure(value=0)

    def refresh(self):
        grant = self.session.grant
        allowed = set(SCENES)
        try:
            approved = Counter(i.scene for i in self.session.items() if i.status == "approved")
            if grant and self.session.storage:
                approved.update(i.label for i in self.session.teaching.scenes.items() if i.status in ("train","val"))
                allowed.update(approved)
        except (ValueError, sqlite3.Error):
            grant, approved = None, Counter()
        snapshot = self.session.snapshot if grant else None
        train, val = Counter(), Counter()
        if snapshot:
            try:
                path = snapshot / "manifest.json"
                if path.is_symlink() or path.stat().st_size > 2 * 1024 * 1024:
                    raise ValueError
                train, val = split_counts(json.loads(path.read_text(encoding="utf-8")), grant, allowed)
            except (ValueError, OSError, RecursionError):
                snapshot = None
        if (grant, snapshot) != (self._grant, self._snapshot):
            self._reset()
            self.resume.set(False)
        self._grant, self._snapshot = grant, snapshot
        for scene, cells in self.counts.items():
            for cell, counts in zip(cells, (approved, train, val)):
                n = sum(counts.values()) if scene == "total" else counts[scene]
                if scene == "custom":
                    n = sum(v for k,v in counts.items() if k not in SCENES)
                cell.configure(text=n if grant and (snapshot or counts is approved) else "—")
        summary = "已冻结 · 按主题分组" if snapshot else "待冻结 · 仅采用审核通过的样本"
        self.summary.configure(text=summary if grant else "请先开启本地采集授权")
        if snapshot and (snapshot / "checkpoint.pt").is_file():
            self.summary.configure(text="已冻结 · 有断点，可增加总轮数续训")
        self.hint.configure(text="同一主题的图片只进入一个分组。合成验证成绩不能代表真实界面表现。"
                            if snapshot else "至少审核通过两种场景，每种场景需包含两个不同主题。")
        if self.session.storage:
            extra = set(train) - set(SCENES)
            if extra:
                self.hint.configure(text=f"含 {len(extra)} 种自定义场景，按观察批次隔离。点击「开始训练」创建新候选，控件框不参与分类。")
            elif allowed-set(SCENES):
                self.hint.configure(text="如需训练自定义场景，请在「场景管理」中冻结合并样本。")
        enabled = bool(grant and not self.busy)
        self.freeze_btn.configure(state="normal" if enabled else "disabled")
        self.start_btn.configure(state="normal" if enabled and snapshot else "disabled")
        self.stop_btn.configure(state="normal" if self.busy else "disabled")
        self.copy_btn.configure(state="normal" if enabled and self.output else "disabled")
        for widget in self.inputs:
            widget.configure(state="normal" if enabled else "disabled")
        self.devices.configure(state="readonly" if enabled else "disabled")

    def freeze(self):
        if self.busy:
            return
        try:
            self.session.freeze()
        except ValueError as exc:
            self.app.status(str(exc))
            return
        except (OSError, sqlite3.Error):
            self.app.status("无法冻结样本，请检查学习目录。")
            return
        self.refresh()
        self.app.sync()
        self.app.status("已冻结审核通过的样本。")

    def train(self):
        if self.busy:
            return
        self.refresh()
        if not self._snapshot:
            self.app.status("请先冻结审核通过的样本。")
            return
        try:
            epochs = int(self.epochs.get())
            if not 1 <= epochs <= 100:
                raise ValueError
        except ValueError:
            self.app.status("训练轮数须为 1 到 100 的整数。")
            return
        if (not self.resume.get() and (self._snapshot / "checkpoint.pt").is_file()
                and not messagebox.askyesno("重新训练", "完成第一轮后将替换当前断点，已保存的模型版本仍保留。继续吗？",
                                            default="no", parent=self.app.root)):
            return
        self._reset()
        try:
            output = self.session.new_output()
            self.job = Job(Path(self.python.get().strip()), self._snapshot, output,
                           plan=self.session.training_plan(output),
                           epochs=epochs, device=self.device.get(), init=self.init.get(),
                           eco=self.eco.get(), augment=self.augment.get(), resume=self.resume.get())
        except ValueError as exc:
            self.app.status(str(exc))
            self.refresh()
            return
        except (OSError, sqlite3.Error):
            self.app.status("无法启动训练，请检查本地目录和解释器。")
            self.refresh()
            return
        self.progress.configure(maximum=epochs, value=0)
        self.metrics.configure(text="正在加载训练环境…")
        self._write("正在校验冻结样本与模型配置。")
        self.refresh()
        self.app.sync()
        self.app.status("本地训练已启动。")
        self._timer = self.after(120, self._poll)

    def _poll(self):
        self._timer = None
        try:
            if self.session.require() != self._grant or self.session.snapshot != self._snapshot:
                raise ValueError
        except (ValueError, sqlite3.Error):
            self._reset()
            self.refresh()
            self.app.sync()
            return
        for info in self.job.poll():
            kind = info["event"]
            if kind == "start":
                self._write(f"设备 {info['device'].upper()}    训练 {info['train_size']} 张    验证 {info['val_size']} 张")
                self.metrics.configure(text="训练中…")
            elif kind == "epoch":
                self.progress.configure(value=info["epoch"])
                self._write(metric_line(info))
                self.metrics.configure(text=f"训练进度    {info['epoch']} / {info['epochs']} 轮")
            elif kind == "done":
                if self.session.models:
                    try:
                        self.session.models.register(self.job.output)
                    except (ValueError, OSError, sqlite3.Error):
                        self.metrics.configure(text="候选未通过档案校验")
                        self.app.status("候选来源或模型包校验失败，未启用。")
                        continue
                self.output = self.job.output
                self.metrics.configure(text=f"最佳轮次 {info['best_epoch']}    验证准确率 {info['val_accuracy']:.1%}"
                                            f"    宏 F1 {info['macro_f1']:.1%}")
                self._write("已保存 model.pt 和 metrics.json，可复制模型目录。")
                self.app.status("训练完成，模型仅保存在本机。")
            elif kind == "error":
                self.metrics.configure(text="训练未完成")
                self._write(error_text(info["code"]))
                self.app.status(error_text(info["code"]))
        if self.busy:
            self._timer = self.after(120, self._poll)
        else:
            self.refresh()
            self.app.sync()

    def _stop(self):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None
        if self.busy:
            self.job.cancel()

    def cancel(self):
        if self.busy:
            self._stop()
            self.metrics.configure(text="已停止")
            self._write(error_text("cancelled"))
            self.refresh()
            self.app.sync()
            self.app.status(error_text("cancelled"))

    def _copy(self):
        self.refresh()
        if self.output and self.output.is_dir():
            self.clipboard_clear()
            self.clipboard_append(str(self.output))
            self.app.status("已复制模型目录。")
