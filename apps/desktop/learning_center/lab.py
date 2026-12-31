"""On-demand regression testing of local model versions. No input authority."""
import base64
import json
import math
import queue
import re
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path

from game_packs.sgbh.agent.validation import Example, examples, decide
from .job import ROOT, _local, _plain
from .style import BG, BLUE, SUB, MINT, INK, LIGHT, SCENES, panels, text, choice, button, font
from .viewer import Viewer


def read_metrics(path):
    """Ignore corrupt versions without preventing access to older local runs."""
    def valid(value, upper=1):
        return type(value) in (float, int) and 0 <= value <= upper and math.isfinite(value)

    try:
        if not _plain(path) or not path.is_file() or path.stat().st_size > 262144:
            return None
        doc = json.loads(path.read_text(encoding="utf8"))
        if type(doc["best_epoch"]) is not int or not 1 <= doc["best_epoch"] <= 100:
            return None
        if not valid(doc["val_accuracy"]) or not valid(doc["macro_f1"]):
            return None
        history = doc.get("history", [])
        if not isinstance(history, list) or len(history) > 100:
            return None
        for row in history:
            if not valid(row["val_accuracy"]) or not all(valid(row[k], 1e300) for k in ("loss", "val_loss")):
                return None
        return doc
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def batch(cases):
    return [[base64.b64encode(c.png).decode("ascii"), c.crop] for c in cases if c.crop]


def chunks(cases):
    """Stay below the worker's 64-image and 8 MiB limits, including JSON overhead."""
    part, size = [], 0
    for case in cases:
        cost = 4*((len(case.png)+2)//3)+128 if case.crop else 0
        if part and (len(part)>=64 or size+cost>=8*1024*1024):
            yield part
            part, size = [], 0
        part.append(case)
        size += cost
    if part:
        yield part


def validate_reply(cases, predictions, allowed=SCENES):
    if not isinstance(predictions, list) or len(predictions) != sum(c.crop is not None for c in cases):
        raise ValueError
    it = iter(predictions)
    rows = []
    for case in cases:
        if not case.crop:
            rows.append(dict(decision="blocked"))
            continue
        raw, a, label, b = next(it)
        if (raw not in allowed or label not in allowed or
                any(type(v) not in (float, int) or not 0 <= v <= 1 for v in (a,b))):
            raise ValueError
        decision = decide(case,label,b)
        if case.group=="custom":
            decision = "match" if label==case.scene else "miss"
        if case.group=="pending":
            decision = "suggest"
        rows.append(dict(raw=raw, label=label, score=b, initial=a, expected=case.scene,decision=decision))
    return rows


def summarize(rows):
    known = [row for row in rows if row["decision"] != "blocked"]
    return (len(known), sum(r["raw"]==r["expected"] for r in known),
            sum(r["label"]==r["expected"] for r in known),
            sum(r["decision"]=="accepted" for r in known), len(rows)-len(known))


def _communicate(proc, data, replies):
    try:
        response = proc.communicate(input=data, timeout=90)[0]
        replies.put(json.loads(response) if proc.returncode == 0 and len(response)<32768 else None)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        if proc.poll() is None:
            proc.kill()
        proc.communicate()
        replies.put(None)


class ModelLab(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.proc = self.timer = None
        self.grant = None
        self.results, self.cache = [], {}
        self.cases = list(examples())
        self.synthetic = self.cases
        self.custom_cache = {}
        self.custom_data = None
        self.custom = False
        self.pending = None
        left, middle, right = panels(self, 278, 302)
        text(left, "离线模型测试", 18, bold=True).pack(fill="x", padx=14, pady=(12,8))
        self.versions = choice(left, ["尚无模型"])
        self.versions.pack(fill="x", padx=12)
        self.versions.bind("<<ComboboxSelected>>", lambda _: self.select_model())
        self.start_btn = button(left, "运行模拟测试", self.start, True)
        self.start_btn.pack(fill="x", padx=12, pady=7)
        if app.session.storage:
            self.check_custom = button(left,"对比新场景验证图",lambda:self.start(custom=True))
            self.check_custom.pack(fill="x",padx=12,pady=(0,4))
            self.selection = text(left, "影子观察默认使用规则", 12, color=SUB)
            self.selection.pack(fill="x", padx=12)
            bar = tk.Frame(left, bg="white")
            bar.pack(fill="x", padx=10, pady=4)
            for title, action in (("选作影子", "activate"), ("禁用", "disable"), ("回滚", "rollback")):
                button(bar, title, lambda op=action: self.manage(op)).pack(side="left", expand=True, fill="x")
        self.total = text(left, size=13, color=SUB, wraplength=248)
        self.total.pack(fill="x", padx=14, pady=3)
        self.only = tk.BooleanVar(self)
        tk.Checkbutton(left, text="只看误判、弃权和拦截", variable=self.only, command=self.fill,
                       bg="white", fg=INK, font=font(13)).pack(anchor="w",padx=10)
        holder = tk.Frame(left, bg="white")
        holder.pack(fill="both", expand=True, padx=10, pady=8)
        bar = tk.Scrollbar(holder)
        self.listing = tk.Listbox(holder, font=font(13), bd=0, width=8, exportselection=False,
                                 activestyle="none", highlightthickness=0, fg=INK,
                                 selectbackground=LIGHT, selectforeground=BLUE, yscrollcommand=bar.set)
        bar.config(command=self.listing.yview)
        bar.pack(fill="y",side="right")
        self.listing.pack(fill="both", expand=True)
        self.listing.bind("<<ListboxSelect>>",lambda _: self.inspect())
        self.title = text(middle, "模拟画面", 15, bold=True)
        self.title.pack(fill="x", padx=12, pady=12)
        self.viewer = Viewer(middle)
        self.viewer.pack(fill="both",expand=True,padx=8)
        self.caption = text(middle, size=13, color=MINT, anchor="center")
        self.caption.pack(fill="x",pady=10)
        text(right, "识别证据", 17, bold=True).pack(fill="x",padx=14,pady=(13,6))
        self.detail = text(right, size=13, color=INK, wraplength=270)
        self.detail.pack(fill="x",padx=14)
        text(right,"训练曲线",15,bold=True).pack(fill="x",padx=14,pady=(12,3))
        self.chart = tk.Canvas(right,bg="#F5F8FC",width=260,height=100,highlightthickness=0)
        self.chart.pack(padx=12,pady=4)
        self.meta = text(right, color=SUB, size=12, wraplength=268)
        self.meta.pack(fill="x",padx=14)
        self.compare_title = text(right,"版本对比 · 同一组合成图",15,bold=True)
        self.compare_title.pack(fill="x",padx=14,pady=(10,2))
        self.compare = tk.Listbox(right, height=4, highlightthickness=0, font=font(12), fg=INK, bd=0)
        self.compare.pack(fill="both",expand=True,padx=12,pady=(2,10))

    @property
    def busy(self):
        return self.proc is not None

    def manage(self, operation):
        manager = self.app.session.models
        if self.busy or not manager:
            self.app.status("请先授权，等待模拟测试结束。")
            return
        try:
            if operation == "activate":
                if not any(row["decision"] == "accepted" for row in self.cache.get(self.model,())):
                    self.app.status("请先完成该候选的模拟测试，至少需要一项规则一致的采信结果。")
                    return
                extra = set(manager.labels(self.model))-set(SCENES)
                if extra:
                    matches = {r["expected"] for r in self.custom_cache.get(self.model,())
                               if r["decision"]=="match" and r["score"]>=.80}
                    if not extra <= matches:
                        self.app.status("请先对比新场景验证图。每个新增类别至少需一张分类正确且置信度达到 80% 的图。")
                        return
                manager.activate(self.model, reviewed=True)
            elif operation == "disable":
                manager.disable()
            elif operation == "rollback":
                manager.rollback()
        except (ValueError, OSError):
            self.app.status("模型来源无效或没有可回滚版本，保留当前设置。")
            return
        self.refresh()
        self.app.status("已更新本档案的影子模型。观察时仍需手动选择，默认使用规则。")

    def refresh(self):
        grant = self.app.session.grant
        snapshot = self.app.session.snapshot
        self.custom = False
        self.cases = self.synthetic
        if self.grant != grant or snapshot != self.custom_data:
            self.custom_cache.clear()
            self.custom_data = snapshot
        if self.grant != grant:
            self.cache.clear()
            self.only.set(False)
            self.grant = grant
        self.models = []
        self.metrics = {}
        if grant:
            base = self.app.session.model_dir()
            for p in base.glob("*"):
                if not re.fullmatch("[a-f0-9]{32}",p.name) or not _plain(p):
                    continue
                manager = self.app.session.models
                if manager and not manager.valid(p):
                    continue
                meta = read_metrics(p / "metrics.json")
                if not meta or not _plain(p / "model.pt") or not (p / "model.pt").is_file():
                    continue
                self.metrics[p] = meta
                self.models.append(p)
        self.cache = {p: rows for p, rows in self.cache.items() if p in self.metrics}
        self.custom_cache = {p: rows for p, rows in self.custom_cache.items() if p in self.metrics}
        self.models.sort(key=lambda p:p.stat().st_mtime, reverse=True)
        names = [time.strftime("%m-%d %H:%M", time.localtime(p.stat().st_mtime))+"    "+p.name[:8] for p in self.models]
        self.versions.config(values=names or ["请先完成训练"],state="readonly" if names else "disabled")
        self.versions.current(0)
        self.start_btn.config(state="normal" if names else "disabled")
        if self.app.session.storage:
            self.check_custom.config(state="normal" if names and snapshot else "disabled")
            manager = self.app.session.models
            active = manager.active() if manager and grant else None
            self.selection.config(text="影子模型  " + active.name[:8] if active else "影子模型未启用")
        self.select_model()

    def select_model(self):
        self.pending = None
        self.custom = False
        self.cases = self.synthetic
        self.chart.delete("all")
        self.meta.config(text="")
        self.results = []
        if self.models:
            self.model = self.models[self.versions.current()]
            self.results = self.cache.get(self.model, [])
            doc = self.metrics[self.model]
            history = doc.get("history", [])
            if history:
                largest = max(1.,max(max(r["loss"],r["val_loss"]) for r in history))
                for key,color in (("loss",BLUE),("val_loss",MINT),("val_accuracy","#CC6224")):
                    scale = 1 if key=="val_accuracy" else largest
                    points = [(10+i*240/max(1,len(history)-1),90-80*r[key]/scale) for i,r in enumerate(history)]
                    if len(points)>1:
                        self.chart.create_line(*points,fill=color,width=2)
                    x,y=points[-1]
                    self.chart.create_oval(x-2,y-2,x+2,y+2,fill=color,outline=color)
            else:
                self.chart.create_text(130,50,text="此版本未记录逐轮曲线",font=font(13),fill=SUB)
            self.meta.config(text=f"蓝 训练损失   绿 验证损失   橙 验证准确率\n最佳第 {doc['best_epoch']} 轮    准确率 {doc['val_accuracy']:.1%}    F1 {doc['macro_f1']:.1%}")
        self.fill()

    def fill(self):
        self.compare.delete(0,"end")
        self.compare_title.config(text="版本对比 · 同一组验证图" if self.custom else "版本对比 · 同一组合成图")
        for p,results in (self.custom_cache if self.custom else self.cache).items():
            n,raw,correct,accepted,blocked=summarize(results)
            info = (f"新场景  {correct}/{n}  正确" if self.custom else f"原图 {raw}/{n}   裁切 {correct}/{n}   采信 {accepted}")
            self.compare.insert("end",f"{p.name[:8]}   {info}")
        self.listing.delete(0,"end")
        self.indices=[]
        self.viewer.clear()
        self.caption.config(text="")
        self.title.config(text="模拟画面")
        self.detail.config(text="运行后可对比整图和有效区域的预测。风险及未知画面不会交给模型。")
        self.total.config(text="选择已训练版本。仅测试，不操作界面。")
        if self.results:
            if self.pending:
                self.total.config(text="单图试识别 · 仅供人工核对")
                self.indices = [0]
                self.listing.insert("end","待审核   /   脱敏图")
                self.listing.selection_set(0)
                self.inspect()
                return
            n,raw,correct,accepted,blocked=summarize(self.results)
            self.total.config(text=f"原图正确 {raw}/{n}    裁切正确 {correct}/{n}\n采信 {accepted}    弃权 {n-accepted}    规则拦截 {blocked}")
            if self.custom:
                self.total.config(text=f"自定义场景验证    正确 {correct}/{n}    误判 {n-correct}")
                self.title.config(text="脱敏验证图")
                self.detail.config(text="切换候选后再次点击「对比新场景验证图」可比较同一批图片。")
            for i,(case,r) in enumerate(zip(self.cases,self.results)):
                if self.custom:
                    if self.only.get() and r["decision"]=="match" and r["score"]>=.8:
                        continue
                    tag = "误判" if r["decision"]=="miss" else ("低分" if r["score"]<.8 else "正确")
                elif r["decision"]=="blocked":
                    tag="拦截"
                elif r["decision"]=="abstain":
                    tag="弃权"
                elif r["raw"]!=case.scene:
                    tag="纠正"
                elif not self.only.get():
                    tag="通过"
                else:
                    continue
                self.indices.append(i)
                group={"risk":"拒识","dark":"深边","white":"白边","offset":"偏移","base":"原图","custom":"验证"}[case.group]
                self.listing.insert("end", f"{tag}   {group}   {case.name}")
            if self.indices:
                self.listing.selection_set(0)
                self.inspect()

    def inspect(self):
        if not self.listing.curselection():
            return
        i=self.indices[self.listing.curselection()[0]]
        case,r=self.cases[i],self.results[i]
        self.title.config(text=case.name)
        self.viewer.show(case.png)
        if self.pending:
            predicted = SCENES.get(r["label"],r["label"])
            self.detail.config(text=f"候选  {self.model.name[:8]}\n预测  {predicted}   {r['score']:.1%}\n请回到「场景管理」核对名称并手动审核。")
            self.caption.config(text="低置信度 · 请人工判断" if r["score"]<.8 else "仅为分类建议 · 未改动样本")
        elif self.custom:
            self.detail.config(text=f"人工标注    {case.name}\n模型预测    {SCENES.get(r['label'],r['label'])}   {r['score']:.1%}")
            self.caption.config(text="本档案脱敏验证图 · 不产生任何操作")
        elif r["decision"]=="blocked":
            self.detail.config(text="规则已阻断，未请求推理。\n此结果不计入分类准确率。")
            self.caption.config(text="禁止执行 · 人工处理")
        else:
            self.detail.config(text=f"场景    {SCENES[case.scene]}\n原图    {SCENES.get(r['raw'],r['raw'])}   {r['initial']:.1%}\n裁切    {SCENES.get(r['label'],r['label'])}   {r['score']:.1%}")
            self.caption.config(text="规则一致 · 仅供观察" if r["decision"]=="accepted" else "低分或规则冲突 · 弃权")

    def start(self, *, custom=False, pending=None):
        if self.busy or not self.models or self.app.session.require()!=self.grant:
            return
        python=Path(self.app.training.python.get().strip())
        if not _local(python) or not python.is_file() or not re.fullmatch(r"python(?:3(?:\.\d+)?)?t?(?:\.exe)?",python.name,re.I):
            raise ValueError("请在训练页选择本机训练解释器。")
        manager = self.app.session.models
        extra = [manager.fingerprint(self.model)] if manager else []
        self.allowed = manager.labels(self.model) if manager else tuple(SCENES)
        cases = self.synthetic
        if pending:
            if not manager or pending.status!="pending" or custom:
                raise ValueError("请重新选择待审图。")
            png = self.app.session.teaching.scenes.image(pending)
            cases = [Example("pending","单张试识别",None,png,(0,0,476,846))]
        elif custom:
            s = self.app.session
            if not manager or not self.custom_data or self.custom_data!=s.snapshot:
                self.app.status("请先在场景管理中冻结合并样本。")
                return
            items = s.teaching.scenes.validation(self.custom_data)
            if not items:
                self.app.status("此快照只有模拟样本，请在场景管理中冻结合并样本。")
                return
            cases = [Example("custom",k.split(":",1)[1],k,png,(0,0,476,846)) for k,png in items]
        self.custom,self.cases = custom,cases
        self.pending = pending
        self.results = []
        self.fill()
        self.versions.config(state="disabled")
        self.start_btn.config(state="disabled")
        self.command = [str(python.absolute()),"-I","-B","-X","utf8",
                        str(ROOT/"scripts/evaluate_agent_scene.py"),str(self.model),*extra]
        self.parts = iter(chunks(self.cases))
        self.collected = []
        self._send(next(self.parts))

    def _send(self,part):
        self.part = part
        try:
            self.proc=subprocess.Popen(self.command,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except OSError:
            self.refresh()
            raise
        self.replies=queue.SimpleQueue()
        threading.Thread(target=_communicate,args=(self.proc,json.dumps(batch(part)).encode(),self.replies),
                         daemon=True).start()
        self.app.status("正在本地核对脱敏图。" if self.custom or self.pending else "本地 CPU 正在对比整图与裁切后的预测，敏感样例仅由规则检查。")
        self.timer=self.after(120,self.poll)

    def poll(self):
        try:
            reply=self.replies.get_nowait()
        except queue.Empty:
            self.timer=self.after(120,self.poll)
            return
        self.timer=self.proc=None
        manager = self.app.session.models
        if self.app.session.require()!=self.grant or manager and not manager.valid(self.model):
            self.refresh()
            return
        try:
            self.collected.extend(validate_reply(self.part,reply,self.allowed))
            if self.custom:
                items = self.app.session.teaching.scenes.validation(self.custom_data)
                if [(c.scene,c.png) for c in self.cases]!=items:
                    self.refresh()
                    return
            if self.pending:
                self.app.session.teaching.scenes.image(self.pending)
            part = next(self.parts,None)
            if part:
                self._send(part)
                return
            self.results = self.collected
        except (ValueError,TypeError):
            self.refresh()
            self.app.status("测试失败，请核对本地训练解释器和模型文件。")
            return
        self.versions.config(state="readonly")
        self.start_btn.config(state="normal")
        if self.pending:
            self.fill()
            self.app.status("试识别完成，分类建议不改变原标注。")
            return
        if self.custom:
            self.custom_cache[self.model]=self.results
        else:
            self.cache[self.model]=self.results
        self.fill()
        self.app.status("新场景核对完成。切换候选再次对比可查看差异。" if self.custom else "测试结束。结果来自模拟画面，采信仅供离线观察。")

    def cancel(self):
        if self.timer:
            self.after_cancel(self.timer)
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.timer=self.proc=None
