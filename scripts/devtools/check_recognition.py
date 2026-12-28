"""Compare a frozen annotation CSV with offline OCR results. No game interaction."""
import argparse
import csv
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

TARGET_PERCENT = 98


@dataclass(frozen=True)
class Score:
    frames: int
    failed: int
    fields: int
    missing: int
    wrong: int

    def passes(self, independent=False):
        allowed = 100 - TARGET_PERCENT
        if (not self.frames or not self.fields or self.wrong
                or self.failed * 100 > allowed * self.frames
                or self.missing * 100 > allowed * self.fields):
            return False
        if not independent:
            return True
        # Exact one-sided binomial test. Count entire independent images, not
        # individual boxes, and never apply this to the tuning set.
        n = self.frames
        target = TARGET_PERCENT / 100
        probability = math.fsum(math.exp(
            math.lgamma(n+1) - math.lgamma(k+1) - math.lgamma(n-k+1)
            + k * math.log1p(-target) + (n-k) * math.log(target)
        ) for k in range(self.failed+1))
        return probability <= .05


def read_rows(path, *, truth, independent=False):
    rows, paths, groups = {}, {}, {}
    column = "人工标注" if truth else "实际读数"
    with path.open(encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream):
            frame, field, source = ((row[key] or "").strip() for key in ("截图编号","检查项","相对路径"))
            key = (frame,field)
            if not (frame and source and field) or key in rows:
                raise ValueError(f"缺失标识或重复检查项 {key}")
            if paths.setdefault(frame,source) != source:
                raise ValueError(f"同一编号使用了多个路径 {frame}")
            if truth and independent:
                group = (row.get("抽样单元") or "").strip()
                if not group or groups.setdefault(frame,group) != group:
                    raise ValueError(f"独立验收需要预先标注每张图的抽样单元 {frame}")
            value = row[column]
            if value is None or (truth and not value.strip()):
                raise ValueError(f"标注或列缺失 {key}")
            rows[key] = (source,value.strip())
    if not rows or len(set(paths.values())) != len(paths):
        raise ValueError("样本为空或同一路径被重复计数")
    if groups and len(set(groups.values())) != len(groups):
        raise ValueError("一个抽样单元只能计一张图，请先去掉同轮连拍和相似帧")
    return rows


def compare(labels, results, *, independent=False):
    expected = read_rows(labels,truth=True,independent=independent)
    observed = read_rows(results,truth=False)
    if observed.keys() != expected.keys():
        raise ValueError("截图或检查项集合变化，漏读请保留行并将实际读数留空")
    errors = {}
    for key,(source,value) in expected.items():
        path,actual = observed[key]
        if path != source:
            raise ValueError(f"图片路径变化 {key}")
        if actual != value:
            errors[key] = "误读" if actual else "漏读"
    counts = Counter(errors.values())
    score = Score(len({f for f,_ in expected}),len({f for f,_ in errors}),len(expected),
                  counts["漏读"],counts["误读"])
    return score, errors


def main():
    parser = argparse.ArgumentParser(description="截图识别 98% 离线验收")
    parser.add_argument("labels",type=Path,help="核对过且已冻结的标注 CSV")
    parser.add_argument("results",type=Path,help="新回放生成的实际读数 CSV")
    parser.add_argument("--independent",action="store_true",help="仅用于预先抽取、从未参与调试的独立样本")
    args = parser.parse_args()
    try:
        score,errors = compare(args.labels,args.results,independent=args.independent)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    for label,total,failed in (("整图",score.frames,score.failed),
                               ("字段",score.fields,score.missing+score.wrong)):
        print(f"{label} {total-failed}/{total}  {1-failed/total:.2%}")
    print(f"漏读 {score.missing}，误读 {score.wrong}")
    for (frame,field),kind in errors.items():
        print(frame,field,kind)
    passed = score.passes(args.independent)
    print("独立验收（单侧 95%）" if args.independent else "回放检查（不推断新图表现）",
          "通过" if passed else "未通过")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
