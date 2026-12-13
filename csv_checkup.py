#!/usr/bin/env python3
"""csv-checkup —— 一眼看清一个 CSV：类型、缺失率、唯一值、Top 值，输出 Markdown 报告。

  python csv_checkup.py sales.csv
  python csv_checkup.py sales.csv --top 5 --sample 20000 -o report.md

零依赖，只用标准库。
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter

NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
DATE_RE = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?)?$")
BOOLS = {"true", "false", "yes", "no", "y", "n", "0", "1", "是", "否"}


def fix_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def open_csv(path: str):
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            fh = open(path, encoding=encoding, newline="")
            fh.read(4096)
            fh.seek(0)
            return fh, encoding
        except (UnicodeDecodeError, UnicodeError):
            try:
                fh.close()
            except Exception:
                pass
    raise SystemExit(f"无法解码文件：{path}")


def guess_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


class Column:
    def __init__(self, name: str) -> None:
        self.name = name
        self.total = 0
        self.nonempty = 0
        self.unique: set[str] = set()
        self.unique_capped = False
        self.numeric = 0
        self.dates = 0
        self.bools = 0
        self.nmin: float | None = None
        self.nmax: float | None = None
        self.nsum = 0.0
        self.lengths: Counter[int] = Counter()
        self.top: Counter[str] = Counter()

    def feed(self, raw: str) -> None:
        value = raw.strip()
        self.total += 1
        if not value:
            return
        self.nonempty += 1
        if len(self.unique) < 20000:
            self.unique.add(value)
        else:
            self.unique_capped = True
        self.lengths[len(value)] += 1
        self.top[value] += 1
        if NUM_RE.match(value):
            self.numeric += 1
            number = float(value)
            self.nsum += number
            self.nmin = number if self.nmin is None else min(self.nmin, number)
            self.nmax = number if self.nmax is None else max(self.nmax, number)
        elif DATE_RE.match(value):
            self.dates += 1
        elif value.lower() in BOOLS:
            self.bools += 1

    @property
    def kind(self) -> str:
        if not self.nonempty:
            return "空列"
        if self.numeric / self.nonempty >= 0.9:
            return "数值"
        if self.dates / self.nonempty >= 0.9:
            return "日期"
        if self.bools / self.nonempty >= 0.9:
            return "布尔"
        return "文本"

    @property
    def fill_rate(self) -> str:
        return f"{self.nonempty / self.total * 100:.1f}%" if self.total else "-"

    @property
    def unique_text(self) -> str:
        suffix = "+" if self.unique_capped else ""
        return f"{len(self.unique)}{suffix}"

    @property
    def range_text(self) -> str:
        if self.kind != "数值" or self.nmin is None:
            return "-"
        return f"{self.nmin:g} ~ {self.nmax:g}（均值 {self.nsum / self.numeric:.4g}）"

    @property
    def length_text(self) -> str:
        if not self.lengths:
            return "-"
        low = min(self.lengths)
        high = max(self.lengths)
        return f"{low}" if low == high else f"{low} ~ {high}"


def analyze(path: str, top_n: int, limit: int | None):
    fh, encoding = open_csv(path)
    with fh:
        sample = fh.read(1 << 16)
        fh.seek(0)
        delimiter = guess_delimiter(sample)
        reader = csv.reader(fh, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            raise SystemExit("文件是空的")
        header = [name.strip() or f"列{i + 1}" for i, name in enumerate(header)]
        columns = [Column(name) for name in header]
        rows = 0
        ragged = 0
        blanks = 0
        for record in reader:
            if limit is not None and rows >= limit:
                break
            if not record or not any(field.strip() for field in record):
                blanks += 1
                continue
            rows += 1
            if len(record) != len(header):
                ragged += 1
            for index, column in enumerate(columns):
                column.feed(record[index] if index < len(record) else "")
        # Top 值只在报告阶段截断，避免流式统计时丢信息
    return {
        "path": path,
        "encoding": encoding,
        "delimiter": delimiter,
        "header": header,
        "columns": columns,
        "rows": rows,
        "blanks": blanks,
        "ragged": ragged,
        "top_n": top_n,
        "limited": limit is not None and rows >= limit,
    }


def render(result: dict) -> str:
    delimiter_name = {"\t": "Tab", ",": "逗号", ";": "分号", "|": "竖线"}.get(result["delimiter"], repr(result["delimiter"]))
    lines: list[str] = []
    lines.append("# CSV 体检报告")
    lines.append("")
    lines.append(f"- 文件：`{result['path']}`")
    lines.append(f"- 编码：{result['encoding']}　分隔符：{delimiter_name}　列数：{len(result['header'])}")
    lines.append(f"- 数据行：{result['rows']}（空行 {result['blanks']}，列数不齐 {result['ragged']}）")
    if result["limited"]:
        lines.append(f"- 注意：只统计了前 {result['rows']} 行样本")
    lines.append("")
    lines.append("## 列概览")
    lines.append("")
    lines.append("| # | 列名 | 类型 | 非空率 | 唯一值 | 最常见值 | 数值范围 | 长度 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for index, column in enumerate(result["columns"], 1):
        top = column.top.most_common(result["top_n"])
        top_text = "<br>".join(f"`{value}` × {count}" for value, count in top) or "-"
        lines.append(
            f"| {index} | {column.name} | {column.kind} | {column.fill_rate} | "
            f"{column.unique_text} | {top_text} | {column.range_text} | {column.length_text} |"
        )
    lines.append("")
    issues: list[str] = []
    for column in result["columns"]:
        if column.total and column.nonempty / column.total < 0.8:
            issues.append(f"- `{column.name}` 缺失较多（非空率 {column.fill_rate}）")
        if column.kind == "文本" and len(column.unique) == column.nonempty and column.nonempty > 1:
            issues.append(f"- `{column.name}` 每行都不同，疑似 ID 列，别当分组维度用")
        if column.kind == "数值" and column.numeric and column.numeric / column.nonempty < 1:
            mixed = column.nonempty - column.numeric
            issues.append(f"- `{column.name}` 有 {mixed} 个非数值混在数值列里")
    if result["ragged"]:
        issues.append(f"- {result['ragged']} 行列数与表头不一致，可能有未转义的引号或逗号")
    if issues:
        lines.append("## 需要注意")
        lines.append("")
        lines.extend(issues)
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    fix_stdout()
    parser = argparse.ArgumentParser(description="生成 CSV 数据体检报告（Markdown）")
    parser.add_argument("path", help="CSV 文件路径")
    parser.add_argument("--top", type=int, default=3, help="每列展示几个最常见的值，默认 3")
    parser.add_argument("--sample", type=int, default=None, help="只统计前 N 行，大文件抽样用")
    parser.add_argument("-o", "--output", metavar="FILE", help="写入文件而不是打印")
    args = parser.parse_args()

    report = render(analyze(args.path, args.top, args.sample))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(report + "\n")
        print(f"报告已写入 {args.output}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
