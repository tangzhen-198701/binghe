"""One opt-in Tk window. No dependency on the production desktop app."""
import tkinter as tk
from tkinter import messagebox

from .session import Session
from .style import BG, BLUE, INK, LIGHT, LINE, MINT, SUB, button, font, setup, text


class Center:
    def __init__(self, root, folder, python, *, storage=None, pool=None):
        self.root, self.python = root, python
        self.session = Session(folder, storage=storage, pool=pool)
        self.switching, self.next_scope = False, None
        self.queue = self.session.queue
        self.knowledge = None
        title = (f"{self.session.spec.title}   /   {storage.scope.account_id}   /   {storage.scope.profile_id}"
                 if storage else "冰河   /   原学习中心")
        root.title("GUI Agent 学习中心   ·   " + title)
        root.configure(bg=BG)
        setup(root)
        width = min(1180, root.winfo_screenwidth()-32)
        height = min(836, root.winfo_screenheight()-80)
        root.geometry(f"{width}x{height}")
        root.minsize(950, 665)
        top = tk.Frame(root, bg=INK)
        top.pack(fill="x")
        self.consent = button(top, "授权本地采集", self.authorization)
        self.consent.pack(side="right", padx=18)
        self.policy = text(top, size=13, color="#AEEADE")
        self.policy.pack(side="right")
        button(top, "切换档案", self.choose_profile).pack(side="right", padx=14)
        text(top, title, 18, bold=True, color="white").pack(
            side="left", fill="x", expand=True, padx=20, pady=13)
        row = tk.Frame(root, bg="white")
        row.pack(fill="x")
        self.nav = {}
        tabs = [("capture", "演示与采集"), ("review", "样本审核"), ("training", "本地训练"),
                ("lab", "模型测试"), ("shadow", "影子观察")] if self.queue else []
        if storage:
            if self.queue:
                tabs.append(("scenes","场景管理"))
            tabs.append(("knowledge", "示教与经验"))
        for name, title in tabs:
            b = button(row, title, lambda name=name: self.show(name))
            b.config(pady=10, padx=7)
            b.pack(side="left")
            self.nav[name] = b
        self.counts = text(row, size=13, color=SUB)
        self.counts.pack(side="right", padx=18)
        tk.Frame(root, bg=LINE, height=1).pack(fill="x")
        self.footer = text(root, color=SUB, size=13)
        self.footer.pack(side="bottom", fill="x", padx=20, pady=(0, 11))
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=12)
        self.pages = {}
        if self.queue:
            from .capture import CapturePage
            from .lab import ModelLab
            from .review import ReviewPage
            from .shadow_page import ShadowPage
            from .training import TrainingPage
            self.training = TrainingPage(body, self)
            self.review = ReviewPage(body, self)
            self.capture = CapturePage(body, self)
            self.lab = ModelLab(body, self)
            self.shadow = ShadowPage(body, self)
            self.pages.update(capture=self.capture, review=self.review, training=self.training,
                              lab=self.lab, shadow=self.shadow)
            if storage:
                from .scenes import ScenePage
                self.scenes = ScenePage(body,self)
                self.pages["scenes"] = self.scenes
        if storage:
            from .knowledge import KnowledgePage
            self.knowledge = KnowledgePage(body, self)
            self.pages["knowledge"] = self.knowledge
        self.current = None
        self.show("capture" if self.queue else "knowledge")
        self.status("请先核对档案并授权。影子观察需另行确认。" if storage else
                    "原学习中心保留原数据。点击「切换档案」进入分游戏示教与经验。")
        root.protocol("WM_DELETE_WINDOW", self.exit)
        root.report_callback_exception = self.on_error

    def status(self, message):
        self.footer.config(text=message)

    def choose_profile(self):
        from .knowledge import ProfileDialog
        dialog = ProfileDialog(self.root, self.session)
        if dialog.accepted:
            self.switch_to(dialog.result)

    def switch_to(self, scope):
        if self.queue and (self.capture.busy or self.session.demo or self.training.busy
                           or self.lab.busy or self.shadow.busy):
            self.status("请先停止采集、演示、训练、测试和观察。")
            return
        if not messagebox.askyesno("切换学习档案", "将关闭本窗口，未保存的编辑会丢弃。"
                                   "已保存的内容仍留在原档案，切换后需要重新授权。继续吗？",
                                   default="no", parent=self.root):
            return
        self.switching, self.next_scope = True, scope
        self.close()

    def on_error(self, exc_type, error, traceback):
        if isinstance(error, ValueError) and str(error) and len(str(error)) < 90 and not str(error).isascii():
            self.status(str(error))
        else:
            self.status("操作未完成，请检查本地存储和输入。未启动任何真实设备操作。")
        if self.session.grant and self.session.store.active() != self.session.grant:
            self.session.grant = None
            self.reset()

    def authorization(self):
        if self.session.grant:
            if not messagebox.askyesno("撤回本地授权", "这会撤销本档案发布的提示，清除示教及经验、模拟轨迹、"
                                       "样本、修订历史、数据集、本地模型、屏幕校准和已保存的影子审核图。\n\n确定撤回并清除吗？",
                                       default="no", parent=self.root):
                return
            self.stop_workers()
            self.session.revoke()
            self.status("本次授权及对应的本地学习数据已清除。")
        else:
            detail = ("允许保存队列模拟画面、标注和轨迹，用于本地回放和手动启动的训练。影子观察须另行授权。"
                      if self.queue else "只读库存示教，不允许操作、录屏或训练。")
            if self.knowledge:
                detail += "示教与经验保存在本档案。共享固定提示需要另行审核。"
            if not messagebox.askyesno("本地学习授权", detail + "\n\n关闭后保留数据，再次进入需重新确认。"
                                       "不联网，可随时撤回并清除。是否同意？",
                                       default="no", parent=self.root):
                return
            self.session.authorize()
            self.status("已授权。请核对当前游戏和档案后开始本地学习。")
        self.reset()

    def reset(self):
        if self.knowledge:
            self.knowledge.reset()
        if not self.queue:
            self.sync()
            return
        self.shadow.cancel()
        self.capture.reset()
        self.review.refresh()
        self.training.refresh()
        self.lab.refresh()
        self.shadow.refresh()
        if "scenes" in self.pages:
            self.scenes.refresh(reset=True)
        self.sync()

    def show(self, name):
        if self.current == name:
            return
        if self.queue and (self.capture.busy or self.session.demo):
            self.status("请先完成或停止当前演示与采集。")
            return
        if self.queue and self.lab.busy:
            self.status("模型测试进行中，请等待完成。")
            return
        if self.queue and self.training.busy:
            self.status("训练进行中，请等待完成或先停止训练。")
            return
        if self.current == "shadow":
            self.shadow.cancel()
        if self.current == "knowledge":
            self.knowledge.pause()
        if self.current:
            self.pages[self.current].pack_forget()
        self.current = name
        self.pages[name].pack(fill="both", expand=True)
        for key, widget in self.nav.items():
            widget.config(bg=LIGHT if key == name else "white", fg=BLUE if key == name else SUB)
        if name == "knowledge":
            self.knowledge.reset()
            self.status("记录先进入待审核。检索结果只供查看，不产生任何游戏输入。")
        elif name == "review":
            self.review.refresh()
            self.status("核对场景和框选范围。仅确认通过的样本可以进入训练集。")
        elif name == "shadow":
            self.lab.refresh()
            self.shadow.refresh()
            self.status("授权本地采集后，选择游戏浏览器窗口或测试 PNG。离开本页会停止观察并清空预览。")
        elif name == "lab":
            self.status("模拟测试使用自绘画面。已授权的新场景验证图可单独对比，均不执行游戏操作。")
            self.lab.refresh()
        elif name == "scenes":
            self.scenes.refresh(reset=True)
            self.status("仅管理本档案的脱敏图。标注控件后请保存，训练和验证必须使用不同批次。")
        elif name == "training":
            self.training.refresh()
            self.status("请使用已安装 torch 和 torchvision 的本地解释器。训练不会更改现有助手。")
        else:
            self.status("手动演示自动记为一条轨迹，批量采集自动生成多组模拟样本。")
        self.sync()

    def sync(self):
        allowed = self.session.grant is not None
        self.consent.config(text="撤回并清除" if allowed else "授权本地采集")
        self.policy.config(text="已授权  ·  本地" if allowed else "采集已关闭")
        if not self.queue:
            self.counts.config(text="只读示教   ·   无动作与训练")
            return
        rows = self.session.items()
        pending = sum(i.status == "pending" for i in rows)
        approved = sum(i.status == "approved" for i in rows)
        self.counts.config(text=f"轨迹  {len(self.session.ids())}      样本  {len(rows)}      待审核  {pending}      已通过  {approved}")
        self.capture.sync()
        self.review.sync()

    def exit(self):
        if self.queue and (self.shadow.busy or self.lab.busy or self.training.busy or self.session.demo or self.capture.busy):
            if not messagebox.askyesno("关闭学习中心", "停止当前任务并关闭？未完成的演示不会保存。",
                                       default="no", parent=self.root):
                return
        self.close()

    def stop_workers(self):
        if not self.queue:
            return
        self.capture.stop_batch()
        self.training.cancel()
        self.lab.cancel()
        self.shadow.cancel()

    def close(self):
        if self.knowledge:
            self.knowledge.pause()
        self.stop_workers()
        self.session.close()
        self.root.destroy()
