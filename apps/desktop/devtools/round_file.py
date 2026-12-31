"""Local development only. Excluded from release archives."""
from collections import Counter
from html import escape
from account_logs import desktop


def render(report, rows, account=""):
    heading = escape(account) + " · " if account else ""
    counts = Counter(status for _, _, status, _ in rows)
    summary = "　".join(f"{state} {n}" for state, n in counts.items())
    body = []
    for group, name, state, reason in rows:
        css = ("bad" if state in ("有成功也有异常","尝试失败","待核实") else
               "good" if state == "有成功记录" else "")
        body.append(f'<tr class="{css}"><td>{escape(group)}</td><td>{escape(name)}</td>'
                    f'<td>{escape(state)}</td><td>{escape(reason)}</td></tr>')
    trace = "\n".join(f"{stamp}  {group}  {message}" for stamp, group, message in report.raw)
    scans = []
    for stamp, group, message in report.raw:
        if not message.startswith("扫描明细 · "):
            continue
        fields = message.split(" · ", 3)
        if len(fields) == 4:
            _, source, task, reason = fields
            scans.append("<tr>" + "".join(f"<td>{escape(v)}</td>" for v in
                         (stamp, group, source, task, reason)) + "</tr>")
    section = ""
    if scans:
        section = (f"<details open><summary>任务扫描明细（{len(scans)} 条）</summary>"
                   "<p>按扫描时间排列。待核对表示当时尚未执行，后续动作见本轮日志。重新进入列表后会重新记录。</p>"
                   "<table><thead><tr><th>时间</th><th>任务组</th><th>位置</th><th>任务与进度</th>"
                   "<th>扫描时的判断</th></tr></thead><tbody>" + "".join(scans) + "</tbody></table></details>")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{heading}冰河时代任务执行记录 {report.end:%Y-%m-%d %H:%M:%S}</title>
<style>
body{{max-width:1120px;margin:3em auto;padding:0 1em;color:#183244;font:16px/1.65 system-ui}}
h1{{font-size:1.55em}} table{{width:100%;border-collapse:collapse}} td,th{{padding:.65em;text-align:left;border-bottom:1px solid #d8e1e8}}
th{{background:#173d50;color:white}} td:last-child,pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
.bad{{background:#fff3ec}} .bad td:nth-child(3){{color:#a6340a}} .good td:nth-child(3){{color:#007356}}
summary{{cursor:pointer;font-weight:bold}} details{{margin-top:2em}} pre{{background:#f1f6f8;padding:1em}}
</style><h1>{heading}冰河时代任务执行记录 · {escape(report.title)}</h1>
<p>{report.start:%Y-%m-%d %H:%M:%S} 至 {report.end:%Y-%m-%d %H:%M:%S}　{escape(report.problem or "本轮结束")}</p>
<p>{escape(summary)}</p><p>按本轮日志归纳。成功仅指有对应动作的成功记录，不能据此认定整项任务达标。没有动作日志的项目保留为未知。</p>
<table><thead><tr><th>任务组</th><th>玩法</th><th>结果</th><th>原因或依据</th></tr></thead>
<tbody>{"".join(body)}</tbody></table>{section}<details><summary>查看本轮日志</summary><pre>{escape(trace)}</pre></details></html>"""


def write_report(report, rows, *, key=None, label=""):
    directory = desktop() / "冰河时代日志"
    if key:
        from scheduler.rotation import account_key
        directory /= account_key(key)
    directory.mkdir(parents=True, exist_ok=True)
    content = render(report, rows, f"{key} {label}".strip() if key else "")
    stem = f"冰河时代任务执行记录{report.end:%Y-%m-%d_%H-%M-%S}"
    if key:
        stem = key + "_" + stem
    for index in range(100):
        path = directory / (stem + (f"_{index+1}" if index else "") + ".html")
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
            return path
        except FileExistsError:
            continue
    raise FileExistsError("同秒记录过多，未覆盖已有文件")
