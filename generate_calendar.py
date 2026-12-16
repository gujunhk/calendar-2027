#!/usr/bin/env python3
"""Generate a 2027 monthly wall calendar with Python + LaTeX (XeLaTeX).

- Selects 12 photos at random from input/ and center-crops them to the
  full-height photo panel (148mm x 210mm, ~143 DPI source crop).
- Renders Gregorian dates, lunar dates, the 24 solar terms and mainland
  China statutory holidays / adjusted working days for 2027.
- Writes main.tex and compiles main.pdf.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import random
import subprocess
import sys
from pathlib import Path

import sxtwl
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:  # 仅缺少 HEIC 支持时仍可处理其他格式
    pillow_heif = None

YEAR = 2027
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff",
              ".heic", ".heif"}

# Photo panel size on the A4 landscape page (297mm x 210mm)
PHOTO_W_MM = 148
PHOTO_H_MM = 210
CROP_PX = (1480, 2100)  # same 148:210 aspect ratio

# Page background. Plain white keeps ink use low and matches the printer's own
# margins; set to "paper" to restore the warm beige background.
PAGE_BACKGROUND = "white"

MONTHS_CN = ["一月", "二月", "三月", "四月", "五月", "六月",
             "七月", "八月", "九月", "十月", "十一月", "十二月"]
MONTHS_EN = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
             "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]
LUNAR_MONTHS = ["正月", "二月", "三月", "四月", "五月", "六月",
                "七月", "八月", "九月", "十月", "冬月", "腊月"]
GAN = "甲乙丙丁戊己庚辛壬癸"
ZHI = "子丑寅卯辰巳午未申酉戌亥"
ZODIAC = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
JIEQI_NAMES = ["冬至", "小寒", "大寒", "立春", "雨水", "惊蛰", "春分",
               "清明", "谷雨", "立夏", "小满", "芒种", "夏至", "小暑", "大暑",
               "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪", "大雪"]

# 国务院办公厅关于2027年部分节假日安排的通知（国办发明电〔2026〕10号）
# https://www.gov.cn/zhengce/content/202611/content_7085101.htm
HOLIDAY_RANGES = [
    ("元旦", (1, 1), (1, 3)),
    ("春节", (2, 5), (2, 13)),
    ("清明节", (4, 3), (4, 5)),
    ("劳动节", (5, 1), (5, 5)),
    ("端午节", (6, 9), (6, 9)),
    ("中秋节", (9, 15), (9, 15)),
    ("国庆节", (10, 1), (10, 7)),
]
WORKDAY_ADJUST = [(1, 31), (2, 14), (5, 8), (9, 26), (10, 9)]

ANNIVERSARY_FILE = "anniversaries.json"

HOLIDAY_NOTES = {
    1: "元旦：1月1日至3日放假，共3天。",
    2: "春节：2月5日至13日放假调休，共9天；1月31日（周日）、2月14日（周日）上班。",
    4: "清明节：4月3日至5日放假，共3天。",
    5: "劳动节：5月1日至5日放假调休，共5天；5月8日（周六）上班。",
    6: "端午节：6月9日放假，共1天。",
    9: "中秋节：9月15日放假，共1天；9月26日（周日）上班（国庆节调休）。",
    10: "国庆节：10月1日至7日放假调休，共7天；10月9日（周六）上班。",
}

SOLAR_FESTIVALS = {(1, 1): "元旦", (5, 1): "劳动节", (10, 1): "国庆节"}
LUNAR_FESTIVALS = {
    (1, 1): "春节", (1, 15): "元宵节", (2, 2): "龙头节",
    (5, 5): "端午节", (7, 7): "七夕节", (7, 15): "中元节",
    (8, 15): "中秋节", (9, 9): "重阳节", (12, 8): "腊八节", (12, 23): "小年",
}

OFF_DAYS = set()
for _, (m1, d1), (m2, d2) in HOLIDAY_RANGES:
    cur = dt.date(YEAR, m1, d1)
    end = dt.date(YEAR, m2, d2)
    while cur <= end:
        OFF_DAYS.add(cur)
        cur += dt.timedelta(days=1)
WORKDAYS = {dt.date(YEAR, m, d) for m, d in WORKDAY_ADJUST}


def tex_escape(s: str) -> str:
    repl = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
            "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
            "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(repl.get(ch, ch) for ch in s)


def lunar_info(d: dt.date) -> dict:
    day = sxtwl.fromSolar(d.year, d.month, d.day)
    return {
        "year": day.getLunarYear(),
        "month": day.getLunarMonth(),
        "day": day.getLunarDay(),
        "leap": bool(day.isLunarLeap()),
        "jieqi": JIEQI_NAMES[day.getJieQi()] if day.hasJieQi() else None,
    }


def lunar_day_name(d: int) -> str:
    ones = ["", "一", "二", "三", "四", "五", "六", "七", "八", "九"]
    if d == 10:
        return "初十"
    if d == 20:
        return "二十"
    if d == 30:
        return "三十"
    if d < 10:
        return "初" + ones[d]
    if d < 20:
        return "十" + ones[d - 10]
    return "廿" + ones[d - 20]


def lunar_month_name(m: int, leap: bool) -> str:
    return ("闰" if leap else "") + LUNAR_MONTHS[m - 1]


def day_label(d: dt.date, info: dict) -> tuple[str, str]:
    """Return (text, kind) where kind is festival / term / month / lunar."""
    fest = SOLAR_FESTIVALS.get((d.month, d.day))
    if not fest and not info["leap"]:
        fest = LUNAR_FESTIVALS.get((info["month"], info["day"]))
    if not fest:
        nxt = lunar_info(d + dt.timedelta(days=1))
        if nxt["month"] == 1 and nxt["day"] == 1 and not nxt["leap"]:
            fest = "除夕"
    if fest:
        return fest, "festival"
    if info["jieqi"]:
        if info["jieqi"] == "清明":
            return "清明节", "festival"
        return info["jieqi"], "term"
    if info["day"] == 1:
        return lunar_month_name(info["month"], info["leap"]), "month"
    return lunar_day_name(info["day"]), "lunar"


def pick_and_crop_images(input_dir: Path, build_dir: Path, count: int = 12,
                         seed: int | None = None) -> tuple[Path, list[Path]]:
    candidates = sorted(
        p for p in input_dir.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTS
    )
    if len(candidates) < count:
        raise SystemExit(f"input/ 中只有 {len(candidates)} 张图片，至少需要 {count} 张。")
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    pool = rng.sample(candidates, min(len(candidates), count + 1))
    if len(pool) >= count + 1:
        cover_src, month_srcs = pool[0], pool[1:count + 1]
    else:
        # 不足 13 张时，封面从已选出的 12 张中随机复用一张
        month_srcs = pool[:count]
        cover_src = rng.choice(month_srcs)

    img_dir = build_dir / "images"
    if img_dir.exists():
        for old in img_dir.glob("*.jpg"):
            old.unlink()
    img_dir.mkdir(parents=True, exist_ok=True)

    def crop_to(src: Path, out: Path) -> None:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            cropped = ImageOps.fit(im, CROP_PX, method=Image.Resampling.LANCZOS,
                                   centering=(0.5, 0.5))
            cropped.save(out, "JPEG", quality=90, optimize=True, progressive=True)

    cover_path = img_dir / "cover.jpg"
    crop_to(cover_src, cover_path)

    out_paths: list[Path] = []
    months_sel = []
    for idx, src in enumerate(month_srcs, start=1):
        out = img_dir / f"month-{idx:02d}.jpg"
        crop_to(src, out)
        out_paths.append(out)
        months_sel.append({"month": idx, "source": src.name})

    selection = {"cover": cover_src.name, "months": months_sel}
    (build_dir / "selection.json").write_text(
        json.dumps(selection, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return cover_path, out_paths


PREAMBLE = r"""% Generated by generate_calendar.py — do not edit by hand.
\documentclass[11pt,fontset=none]{ctexart}
\usepackage[a4paper,landscape,margin=0mm]{geometry}
\usepackage{xcolor}
\usepackage{graphicx}
\usepackage{tikz}
\usetikzlibrary{svg.path}

\setCJKmainfont{Noto Serif CJK SC}[BoldFont={Noto Serif CJK SC Bold}]
\setCJKsansfont{Noto Sans CJK SC}[BoldFont={Noto Sans CJK SC Bold}]
\setCJKmonofont{Noto Sans CJK SC}
\setmainfont{Noto Serif CJK SC}[BoldFont={Noto Serif CJK SC Bold}]
\setsansfont{Noto Sans CJK SC}[BoldFont={Noto Sans CJK SC Bold}]

\definecolor{paper}{HTML}{F8F4EC}
\definecolor{ink}{HTML}{2A2724}
\definecolor{labeldark}{HTML}{6B6257}
\definecolor{muted}{HTML}{8B8175}
\definecolor{accent}{HTML}{B8432A}
\definecolor{termgreen}{HTML}{55705A}
\definecolor{workblue}{HTML}{5C6B7A}
\definecolor{annivrose}{HTML}{9A4F58}
\definecolor{annivbg}{HTML}{F3E2DE}
\definecolor{linec}{HTML}{DED5C6}

\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}

% Personal anniversaries are loaded from a git-ignored fragment under input/.
\InputIfFileExists{input/anniversaries.tex}{}{}
\providecommand{\AnnivTags}[1]{}
\providecommand{\AnnivFooterNote}[1]{}

\begin{document}
"""


def _lunar_year_dates() -> dict[tuple[int, int, bool], list[tuple[dt.date, int]]]:
    """Map (lunar month, lunar day, leap) -> [(solar date, lunar year)] within YEAR."""
    result: dict[tuple[int, int, bool], list[tuple[dt.date, int]]] = {}
    cur = dt.date(YEAR, 1, 1)
    while cur.year == YEAR:
        info = lunar_info(cur)
        result.setdefault((info["month"], info["day"], info["leap"]), []).append(
            (cur, info["year"])
        )
        cur += dt.timedelta(days=1)
    return result


def load_anniversaries(input_dir: Path) -> dict[dt.date, list[str]]:
    """Load input/anniversaries.json and resolve each entry to a date in YEAR.

    Solar entries: {"name": ..., "calendar": "solar", "month": M, "day": D}
    Lunar entries: {"name": ..., "calendar": "lunar", "month": M, "day": D}
    Optional: "leap": true for a leap lunar month, "since": year (informational only).
    """
    path = input_dir / ANNIVERSARY_FILE
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} 不是合法 JSON：{exc}")
    items = raw.get("anniversaries", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise SystemExit(f"{path} 应为数组，或包含 anniversaries 数组的对象。")

    lunar_map: dict[tuple[int, int, bool], list[tuple[dt.date, int]]] | None = None
    result: dict[dt.date, list[str]] = {}
    for item in items:
        if not isinstance(item, dict) or "name" not in item:
            raise SystemExit(f"{path} 中有条目缺少 name 字段。")
        name = str(item["name"]).strip()
        calendar = str(item.get("calendar", "solar")).lower()
        month, day = int(item["month"]), int(item["day"])
        if calendar == "solar":
            try:
                d = dt.date(YEAR, month, day)
            except ValueError:
                raise SystemExit(f"{path} 中「{name}」的公历日期 {month}-{day} 无效。")
        elif calendar == "lunar":
            leap = bool(item.get("leap", False))
            if lunar_map is None:
                lunar_map = _lunar_year_dates()
            candidates = lunar_map.get((month, day, leap), [])
            same_lunar_year = [d for d, ly in candidates if ly == YEAR]
            if same_lunar_year:
                d = same_lunar_year[0]
            elif candidates:
                d = candidates[-1][0]
            else:
                raise SystemExit(
                    f"{path} 中「{name}」的农历日期 {'闰' if leap else ''}{month}月{day}日 在 {YEAR} 年没有对应公历日。"
                )
        else:
            raise SystemExit(f"{path} 中「{name}」的 calendar 只能是 solar 或 lunar。")
        result.setdefault(d, []).append(name)
    return result


ANNIVERSARY_TEX_FILE = "anniversaries.tex"


def anniversary_tag_coords(month: int, day: int) -> tuple[float, float]:
    first = dt.date(YEAR, month, 1)
    start_col = first.weekday()  # Monday-first grid: Monday is column 0
    idx = start_col + day - 1
    row, col = divmod(idx, 7)
    cellw = (285.0 - 160.0) / 7.0
    cx = 160.0 + (col + 0.5) * cellw
    y = 166.0 - row * 22.0 - 19.15
    return cx, y


def write_anniversary_tex(input_dir: Path,
                          anniversaries: dict[dt.date, list[str]]) -> Path | None:
    r"""Export anniversary labels to a git-ignored LaTeX fragment under input/.

    main.tex only contains \AnnivTags{month} and \AnnivFooterNote{month}
    placeholders; personal dates/names stay in input/ and the built PDF.
    """
    path = input_dir / ANNIVERSARY_TEX_FILE
    if not anniversaries:
        if path.exists():
            path.unlink()
        return None

    by_month: dict[int, list[tuple[dt.date, list[str]]]] = {}
    for d, names in sorted(anniversaries.items()):
        by_month.setdefault(d.month, []).append((d, names))

    lines = [
        "% Generated by generate_calendar.py from input/anniversaries.json.",
        "% Contains personal data — git-ignored; do not commit.",
        r"\newcommand{\AnnivTags}[1]{%",
    ]
    for month in sorted(by_month):
        lines.append(r"  \ifnum#1=%d\relax" % month)
        for d, names in by_month[month]:
            cx, y = anniversary_tag_coords(month, d.day)
            ann_text = "、".join(names)
            lines.append(
                r"    \node[fill=annivbg, text=annivrose, rounded corners=0.9mm, "
                r"inner xsep=1.0mm, inner ysep=0.45mm, "
                r"font=\sffamily\bfseries\fontsize{5.3}{5.3}\selectfont] "
                r"at (%.2f,%.2f) {%s};" % (cx, y, tex_escape(ann_text))
            )
        lines.append(r"  \fi")
    lines += [r"}", r"\newcommand{\AnnivFooterNote}[1]{%"]
    for month in sorted(by_month):
        parts = [f"{d.day}日 {'、'.join(names)}" for d, names in by_month[month]]
        foot = "　纪念日：" + "；".join(parts) + "。"
        lines.append(r"  \ifnum#1=%d\relax %s\fi" % (month, tex_escape(foot)))
    lines += [r"}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def build_page(month: int, img_rel: str, last: bool) -> str:
    x0, x1 = 160.0, 285.0
    width = x1 - x0
    cellw = width / 7.0
    grid_top = 166.0
    rowh = 22.0

    mid = dt.date(YEAR, month, 15)
    mid_lunar = lunar_info(mid)
    gz = GAN[(mid_lunar["year"] - 4) % 10] + ZHI[(mid_lunar["year"] - 4) % 12]
    zodiac = ZODIAC[(mid_lunar["year"] - 4) % 12]
    ganzhi_label = f"{gz} · {zodiac}年"

    out: list[str] = []
    add = out.append
    add(r"\begin{tikzpicture}[remember picture, overlay, x=1mm, y=1mm, shift={(current page.south west)}]")
    add(r"  \fill[%s] (0,0) rectangle (297,210);" % PAGE_BACKGROUND)
    add(
        r"  \node[anchor=north west, inner sep=0pt] at (0,210) "
        r"{\includegraphics[width=%smm,height=%smm]{%s}};"
        % (PHOTO_W_MM, PHOTO_H_MM, tex_escape(img_rel))
    )

    # Header
    add(r"  \node[anchor=base west, font=\sffamily\bfseries\fontsize{11}{11}\selectfont, text=ink] "
        r"at (%.1f,199.5) {%d};" % (x0, YEAR))
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{8}{8}\selectfont, text=muted] "
        r"at (%.1f,199.5) {%s};" % (x1, tex_escape(ganzhi_label)))
    add(r"  \node[anchor=base west, font=\bfseries\fontsize{26}{26}\selectfont, text=ink] "
        r"at (%.1f,188.0) {%s};" % (x0, MONTHS_CN[month - 1]))
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{8.5}{8.5}\selectfont, text=muted] "
        r"at (%.1f,189.0) {%s};" % (x1, MONTHS_EN[month - 1]))
    add(r"  \draw[accent, line width=0.6pt] (%.1f,179.0) -- (%.1f,179.0);" % (x0, x1))

    # Weekday header (Monday first)
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    for col, wd in enumerate(weekdays):
        cx = x0 + (col + 0.5) * cellw
        color = "accent" if col in (5, 6) else "labeldark"
        weight = r"\bfseries" if col in (5, 6) else ""
        add(r"  \node[anchor=center, font=\sffamily%s\fontsize{8}{8}\selectfont, text=%s] "
            r"at (%.2f,172.3) {%s};" % (weight, color, cx, wd))

    # Grid horizontal lines
    for r in range(0, 7):
        y = grid_top - r * rowh
        add(r"  \draw[linec, line width=0.35pt] (%.1f,%.2f) -- (%.1f,%.2f);" % (x0, y, x1, y))

    # Dates
    first = dt.date(YEAR, month, 1)
    start_col = first.weekday()  # Monday-first grid: Monday is column 0
    ndays = calendar.monthrange(YEAR, month)[1]
    slots: list[int | None] = [None] * start_col + list(range(1, ndays + 1))
    slots += [None] * (42 - len(slots))

    for idx, daynum in enumerate(slots):
        if daynum is None:
            continue
        row, col = divmod(idx, 7)
        d = dt.date(YEAR, month, daynum)
        info = lunar_info(d)
        label, kind = day_label(d, info)

        row_top = grid_top - row * rowh
        cx = x0 + (col + 0.5) * cellw
        xl = x0 + col * cellw

        if d in WORKDAYS:
            day_color = "ink"
        elif d in OFF_DAYS or d.weekday() >= 5:  # Saturday / Sunday
            day_color = "accent"
        else:
            day_color = "ink"

        add(r"  \node[anchor=center, font=\bfseries\fontsize{16}{16}\selectfont, text=%s] "
            r"at (%.2f,%.2f) {%d};" % (day_color, cx, row_top - 7.8, daynum))

        if kind == "festival":
            lab_font, lab_color = r"\sffamily\bfseries", "accent"
        elif kind == "term":
            lab_font, lab_color = r"\sffamily", "termgreen"
        elif kind == "month":
            lab_font, lab_color = r"\sffamily\bfseries", "labeldark"
        else:
            lab_font, lab_color = r"\sffamily", "muted"
        add(r"  \node[anchor=center, font=%s\fontsize{6.4}{6.4}\selectfont, text=%s] "
            r"at (%.2f,%.2f) {%s};" % (lab_font, lab_color, cx, row_top - 14.8, tex_escape(label)))

        if d in OFF_DAYS:
            add(r"  \node[fill=accent, text=white, rounded corners=0.7mm, inner sep=0pt, "
                r"minimum width=3.3mm, minimum height=3.3mm, "
                r"font=\sffamily\bfseries\fontsize{4.6}{4.6}\selectfont] "
                r"at (%.2f,%.2f) {休};" % (xl + cellw - 2.4, row_top - 2.7))
        elif d in WORKDAYS:
            add(r"  \node[fill=workblue, text=white, rounded corners=0.7mm, inner sep=0pt, "
                r"minimum width=3.3mm, minimum height=3.3mm, "
                r"font=\sffamily\bfseries\fontsize{4.6}{4.6}\selectfont] "
                r"at (%.2f,%.2f) {班};" % (xl + cellw - 2.4, row_top - 2.7))

    # Footer
    add(r"  \draw[linec, line width=0.35pt] (%.1f,27.5) -- (%.1f,27.5);" % (x0, x1))
    note = HOLIDAY_NOTES.get(month, "本月无法定节假日调休安排。")
    add(r"  \node[anchor=north west, align=left, text width=%.0fmm, "
        r"font=\sffamily\fontsize{6.6}{9.2}\selectfont, text=muted] "
        r"at (%.1f,26.2) {%s\AnnivFooterNote{%d}};" % (width, x0, tex_escape(note), month))

    # Legend
    add(r"  \node[fill=accent, text=white, rounded corners=0.6mm, inner sep=0pt, "
        r"minimum width=3.0mm, minimum height=3.0mm, "
        r"font=\sffamily\bfseries\fontsize{4.4}{4.4}\selectfont] at (161.6,11.8) {休};")
    add(r"  \node[anchor=west, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (163.4,11.8) {放假};")
    add(r"  \node[fill=workblue, text=white, rounded corners=0.6mm, inner sep=0pt, "
        r"minimum width=3.0mm, minimum height=3.0mm, "
        r"font=\sffamily\bfseries\fontsize{4.4}{4.4}\selectfont] at (180.0,11.8) {班};")
    add(r"  \node[anchor=west, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (181.8,11.8) {调休上班};")
    add(r"  \node[font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=termgreen] "
        r"at (198.5,11.8) {节气};")
    add(r"  \node[anchor=west, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (202.6,11.8) {二十四节气};")
    add(r"  \node[anchor=west, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (216.0,11.8) {灰色：农历日期};")
    add(r"  \node[anchor=west, fill=annivbg, text=annivrose, rounded corners=0.6mm, "
        r"inner xsep=0.8mm, inner ysep=0.35mm, "
        r"font=\sffamily\bfseries\fontsize{4.8}{4.8}\selectfont] "
        r"at (237.5,11.8) {纪念日};")
    add(r"  \node[anchor=east, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (%.1f,11.8) {%d 年历 · %02d / 12};" % (x1, YEAR, month))

    add(r"  \AnnivTags{%d}" % month)

    add(r"\end{tikzpicture}")
    if not last:
        add(r"\newpage")
    return "\n".join(out)


def season_icon(kind: str) -> list[str]:
    """Minimal line-drawn season icons (centered on origin, ~4mm tall)."""
    if kind == "sprout":
        return [
            r"\draw[termgreen, line width=0.5pt] (0,-2.0) -- (0,0.4);",
            r"\fill[termgreen] (0,0.3) .. controls (-0.6,0.0) and (-1.9,0.2) .. (-2.0,1.15) "
            r".. controls (-1.1,1.45) and (-0.3,0.9) .. cycle;",
            r"\fill[termgreen] (0,-0.2) .. controls (0.6,-0.5) and (1.9,-0.3) .. (2.0,0.65) "
            r".. controls (1.1,0.95) and (0.3,0.4) .. cycle;",
        ]
    if kind == "sun":
        return [
            r"\draw[termgreen, line width=0.55pt] (0,0) circle (0.9);",
            r"\foreach \a in {0,45,...,315} \draw[termgreen, line width=0.45pt] (\a:1.35) -- (\a:1.95);",
        ]
    if kind == "leaf":
        return [
            r"\begin{scope}[rotate=25]",
            r"\draw[termgreen, line width=0.5pt] (0,-2.0) -- (0,-1.0);",
            r"\draw[termgreen, line width=0.5pt] (0,-1.0) .. controls (1.5,-0.8) and (1.7,1.1) .. (0,2.0) "
            r".. controls (-1.7,1.1) and (-1.5,-0.8) .. cycle;",
            r"\draw[termgreen, line width=0.3pt] (0,-0.7) -- (0,1.5);",
            r"\draw[termgreen, line width=0.25pt] (0,0.0) -- (0.8,0.55);",
            r"\draw[termgreen, line width=0.25pt] (0,0.0) -- (-0.8,0.55);",
            r"\end{scope}",
        ]
    if kind == "snowflake":
        lines = []
        for angle in (0, 60, 120):
            lines.append(r"\begin{scope}[rotate=%d]" % angle)
            lines.append(r"\draw[termgreen, line width=0.5pt] (-2.0,0) -- (2.0,0);")
            lines.append(r"\foreach \s in {-1,1}{")
            lines.append(r"  \draw[termgreen, line width=0.38pt] ({1.3*\s},0) -- ({1.65*\s},0.42);")
            lines.append(r"  \draw[termgreen, line width=0.38pt] ({1.3*\s},0) -- ({1.65*\s},-0.42);")
            lines.append(r"  \draw[termgreen, line width=0.38pt] ({0.65*\s},0) -- ({0.95*\s},0.3);")
            lines.append(r"  \draw[termgreen, line width=0.38pt] ({0.65*\s},0) -- ({0.95*\s},-0.3);")
            lines.append(r"}")
            lines.append(r"\end{scope}")
        return lines
    return []


# Red paper-cut zodiac ram among blossoms, traced as vector curves from the
# supplied reference image (the grey watermark was ignored). The compound SVG
# path is already scaled so the default motif is 27 mm wide; TikZ's svg.path
# reads its coordinates as TeX points. One even-odd fill lets the paper show
# through every cut-out detail.
GOAT_PAPER_CUT_SVG = r"""
M7.67 36.35 c-0.01 -0.02 -0.02 -0.08 -0.02 -0.12 -0.01 -0.08 -0.01 -0.08 -0.39 -0.1 l-0.38 -0.02
-0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 0 -0.25 0 -0.25 0.51 0 0.51 0 0.02 0.12 0.02 0.12 0.25
0 0.25 0 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0 -0.51 0 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.77 -0.02
-0.77 -0.02 -0.02 -0.12 -0.02 -0.12 -1.3 -0.02 -1.3 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12
-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51
-0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 c-0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.02 0.11 -0.03 0.12
-0.14 0.12 l-0.12 0.01 0.01 0.25 0.01 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
l0.12 0.02 0 1.04 0 1.04 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -1.3 0 -1.3 0 -0.02 -0.12 c-0.01 -0.1
-0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.25 0 -0.25 0.12 0 c0.11 0
0.12 0.01 0.13 0.12 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0 0.25 0 0.02 -0.12 0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.51 0 -0.51 -0.12 -0.02 -0.12
-0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12
-0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.02 0.77 0.02
0.77 0.12 0.02 0.12 0.02 0 0.51 0 0.51 -0.12 0.02 -0.12 0.02 -0.02 0.51 -0.02 0.51 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25
-0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 l-0.02 0.12 -1.04 0 -1.04 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 0 -0.38 0 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25
0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 0 0.25 0 0.02 0.9 0.02 0.9 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.77 0 0.77 0
0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.51 0.02 -0.51 0.12 -0.02 0.12 -0.02 0 -0.64 0 -0.64
-0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02
-0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 0 -0.51 0 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 0.77 0
0.77 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.51 -0.02 0.51 -0.12 0.02
-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1
-0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12
-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.51 0 -0.51 0 -0.02 -0.12 -0.02 -0.12 -0.38 0 -0.38 0 -0.02
0.12 -0.02 0.12 -0.64 0 -0.64 0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02
-0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 -0.02
0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.51 0 -0.51 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.11 -0.02 -0.12 -0.03 -0.12 -0.14 l-0.01 -0.12
-0.38 -0.01 -0.38 -0.01 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.38 0 -0.38 0 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 -0.12 -0.02 0 -1.17 0 -1.17 0.12 -0.02 0.12 -0.02 0.02 -1.04 0.02 -1.04 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02
-0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12
-0.13 l0 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 0 -0.25 0 -0.25 0.25 -0.02 0.25
-0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.51 -0.02 0.51 -0.02 0.02 -0.12
c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02
-0.12 0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 1.3 -0.02 1.3 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02
-0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12
-0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25
-0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.64 -0.02 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12
-0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.64 -0.02 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02
-0.25 -0.38 0 -0.38 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.12 -0.02 0.12 -0.51 0 -0.51 0 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 0 -0.25 0 -0.25 0.25 0 0.25 0 0.02 0.25 0.02
0.25 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 1.3 0 1.3 0
0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0 -0.51 0
-0.51 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 0.12 -0.02 0.12 -0.38 0 -0.38
0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.77 -0.02 -0.77 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.38 -0.02
0.38 -0.25 0 -0.25 0 0 -0.51 0 -0.51 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12
0.02 -0.12 0.38 0 0.38 0 0 0.64 0 0.64 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38
0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12
0.02 0.12 0.77 0 0.77 0 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12
-0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12
-0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.64 0.02 -0.64 0.12 -0.02 0.12 -0.02 0.02 -1.69 0.02 -1.69
0.12 -0.02 0.12 -0.02 0.02 -0.9 0.02 -0.9 0.12 -0.02 0.12 -0.02 0 -0.51 0 -0.51 -0.12 0 c-0.11 0 -0.12 0.01 -0.13
0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -1.56 0 -1.56 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12
-0.02 0 -0.25 0 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 l0.02 -0.12 0.51 0 0.51 0 0 0.12 c0 0.11 -0.01 0.12 -0.12 0.13 l-0.12 0.02 0 0.25 0 0.25 0.64 0 0.64 0
0.02 -0.12 0.02 -0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02
0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.38 0 -0.38 0 0 -0.12 c0 -0.11 0.01 -0.12 0.12 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 0 -1.3 0 -1.3 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12
-0.03 0.13 -0.13 l0.02 -0.12 0.77 0 0.77 0 0.02 0.12 0.02 0.12 0.38 0 0.38 0 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02
0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1
0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12
-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02
-0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02
-0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -1.3 0 -1.3 0.12
-0.02 0.12 -0.02 0 -0.51 0 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25
-0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02
0 -0.25 0 -0.25 0.9 0 0.9 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13
0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01
0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.38
-0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.77 0 -0.77 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 -0.02 -0.51 -0.02 0 -0.25 0 -0.25 0.38 0 0.38 0 0.02
0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02
0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.9 0 0.9 -0.12 0.02 -0.12 0.02 0 0.25
0 0.25 0.51 0.02 0.51 0.02 0.02 0.12 0.02 0.12 1.17 0.02 1.17 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 l0
0.12 -0.64 0 -0.64 0 -0.02 -0.12 -0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11
0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13
0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0 0.64 0 0.64 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.25 0
-0.25 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.77 -0.02 -0.77 -0.12 -0.02 -0.12 -0.02
-0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12
c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 -0.02 0.12
-0.51 0.02 -0.51 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01
0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.51 0.02 0.51 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02
0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
-0.02 0.11 -0.03 0.12 -0.13 0.12 -0.11 0 -0.12 -0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -1.04 0 -1.04 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12
c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.64 0 0.64 0.12 0.02 0.12
0.02 0.02 0.51 0.02 0.51 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.02 0.11 0.03 0.12 0.13 0.12
l0.12 0 0.02 -1.17 0.02 -1.17 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.51 0 0.51 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02
0.25 0.02 0.25 0.38 0.02 0.38 0.02 0 0.38 0 0.38 -0.12 0 c-0.11 0 -0.12 -0.01 -0.13 -0.12 l-0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02
-0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0
-0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.51 -0.02 0.51 -0.12 0.02 -0.12 0.02 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.02 0.64 0.02 0.64 0.12 0.02 c0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1
0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 1.3 0
1.3 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13
l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.64 0 -0.64 0.12 -0.02 0.12 -0.02 0.02 -0.51 0.02 -0.51
0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.64 0 0.64 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0 0.25 0 0.02 -0.25 0.02 -0.25 0.12
-0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12
-0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02
-0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02
0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.25 0 -0.25 -1.3 -0.02 -1.3 -0.02 -0.02
-0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.01 -0.12 -0.01 -0.12 -0.52 -0.01 -0.52 -0.01 -0.02 -0.25 -0.02 -0.25 -0.51
-0.02 -0.51 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38
-0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12
c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25
-0.02 -0.25 -0.51 -0.02 -0.51 -0.02 0 -0.25 0 -0.25 0.38 0 0.38 0 0.02 0.12 0.02 0.12 1.17 0 1.17 0 0.02 -0.12
0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.64 0
-0.64 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02
-0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.11 -0.02 -0.12 -0.03 -0.12
-0.13 l0 -0.12 0.51 0 0.51 0 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0 1.56 0 1.56 -0.12 0.02 c-0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.14 0.02 0.18 0.24 0.18 0.27 -0.01
l0.02 -0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 0.02 -0.12 0.9 -0.02 0.9 -0.02 0.02 -0.12 0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02
-0.12 0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0
-0.64 0 -0.64 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02
0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12
0.77 0 0.77 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 l0.12 0.02 0 0.77 0 0.77 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0 -0.25 0
-0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02
-0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 l-0.12 0.02 0 0.77 0 0.77 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.51 0.02
0.51 0.02 0.02 0.12 0.02 0.12 1.04 0 1.04 0 0.02 -0.12 0.02 -0.12 0.77 -0.02 0.77 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25
-0.02 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 0 -0.77
0 -0.77 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12
-0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 1.04 0 1.04 0 0.02 0.12
c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02
0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 0.64 0 0.64 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0 -0.25
0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.02 0.11 -0.03 0.12 -0.13 0.12 -0.11
0 -0.12 -0.01 -0.13 -0.12 l-0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02
0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02
0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.51 0.02 0.51 0.02 0.02
0.12 0.02 0.12 0.9 0 0.9 0 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02
-0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02
-0.25 0.25 -0.02 0.25 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0 -0.25 0 0 -0.38
0 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.77 0 0.77 0 0.02 0.12 0.02 0.12
0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.25 0 0.25 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02
-0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.51 0 0.51 0 0 0.38 0 0.38 -0.12 0.02 c-0.1 0.01 -0.12
0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.26 -0.01 0.25 0.78 -0.01 0.78 -0.01 0.02 -0.12 c0.02 -0.11 0.03
-0.12 0.13 -0.12 0.11 0 0.12 0.01 0.13 0.12 0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 0.02 -0.11 0.03 -0.12 0.13
-0.12 0.11 0 0.12 0.01 0.13 0.12 l0.02 0.12 0.25 0.02 0.25 0.02 0 0.12 c0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 1.17 0.02 1.17 0.02 0.02
0.12 c0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 l0.02 -0.12 1.43 -0.02 1.43 -0.02 0.02 -0.12 c0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13
0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0 -0.77 0 -0.77 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.11 -0.02 -0.12
-0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 0 0.38 0 0.02 0.12 0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.77 0 0.77 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.25
0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.9 0 0.9 0 0.02 -0.51 0.02 -0.51 0.12 -0.02 0.12 -0.02 0.02
-0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02
0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12
0.02 -0.12 0.51 0 0.51 0 0 0.25 0 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02
-0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.51 0 0.51 0.12 0.02 0.12 0.02 0.02
0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02
0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.64 0 0.64 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12
-0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12
-0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02
0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.38 0 0.38
0 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0
1.17 0 1.17 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
l-0.02 0.12 -0.25 0 -0.25 0 0 -0.12 c0 -0.11 0.01 -0.12 0.12 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01
-0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12
l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
l-0.12 0.02 -0.02 0.64 -0.02 0.64 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02
c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 1.04 0 1.04 0 0.02 -0.12
0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25
-0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 l0.02 -0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.64 0 0.64 0 0
0.38 0 0.38 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.38 -0.02 0.38
-0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.25 0.02
0.25 0.02 0.02 0.12 0.02 0.12 0.64 0.02 0.64 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.13 l0 0.12 -1.04
0.02 -1.04 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03
0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.51 0.02 0.51 0.02 0.02 0.12 0.02 0.12 1.04 0 1.04 0 0.02 -0.12
0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.11
-0.02 -0.12 -0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 0 0.25 0 0.02 0.12 0.02 0.12
0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.25
0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12
0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0 -0.25
0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 -0.02 -0.64 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03
-0.12 -0.13 -0.12 l-0.12 0 0 0.51 0 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02
0.02 0.51 0.02 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 l0.12 0 0.02 -0.25 0.02 -0.25 0.25 0 0.25
0 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25
0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02
0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02
0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 0.51 0 0.51 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.38
0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25
0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02
0.38 0.02 0.38 0.12 0.02 0.12 0.02 0 0.9 0 0.9 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03
-0.13 0.13 l-0.02 0.12 -0.25 0 -0.25 0 0 -0.38 0 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12
-0.02 0 -0.51 0 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25
0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.64 0.02
0.64 0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0 c0.11 0 0.12 -0.01 0.13 -0.12 0.02 -0.11 0.03 -0.12 0.13 -0.12 0.11 0
0.12 0.01 0.13 0.12 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.25 0 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02
c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0 1.43 0 1.43 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02
0.38 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.51 0 -0.51 0 -0.02
-0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.9 0 -0.9 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02
-0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02
0.12 0.02 0.02 1.56 0.02 1.56 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.51 0 0.51 0 0.02 -0.12 0.02 -0.12 1.17 0
1.17 0 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.9 0.02 0.9 0.12 0.02 0.12 0.02 0 1.04 0 1.04 -0.12 0.02 -0.12 0.02 -0.02 0.51 -0.02 0.51 -0.12
0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01
-0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 l-0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 0.12 -0.02 0.12 -0.51 0 -0.51 0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25
-0.02 0 -0.25 0 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03
-0.12 0.13 -0.13 l0.12 -0.02 0 -0.9 0 -0.9 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 c-0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25
-0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03
0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02
0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.38
0.02 0.38 0.12 0.02 0.12 0.02 0 0.9 0 0.9 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02
0.38 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1
-0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 1.69 -0.02 1.69 -0.12 0.02 -0.12 0.02 -0.02 0.25
-0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02
c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25
0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -3.4 0 -3.4 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0
-0.25 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1
-0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.38 0 -0.38 0 0
-0.12 c0 -0.11 0.01 -0.12 0.12 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25
-0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25
0.12 -0.02 0.12 -0.02 0 -0.51 0 -0.51 -0.51 0 -0.51 0 -0.02 0.12 -0.02 0.12 -0.77 0 -0.77 0 -0.02 -0.12 -0.02
-0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02
-0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38
-0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 0 -0.77 0 -0.77 0.12 -0.02 0.12 -0.02 0.02
-0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.25 0 -0.25 0 -0.02 0.51 -0.02 0.51 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 -0.02 0.25
-0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02
0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25
-0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02
-0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
l-0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12
0.02 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0 1.04 0 1.04 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25
-0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1
-0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02
0.12 -0.38 0.02 -0.38 0.02 -0.01 0.12 c-0.01 0.12 -0.01 0.12 0.12 0.13 0.12 0.01 0.12 0.02 0.14 0.12 l0.02 0.12 0.64 0 0.64 0
0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13
0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02
c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.64 0
0.64 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.51 0 0.51 -0.12 0.02 -0.12
0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.38
0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -1.04 0.02 -1.04 0.02 0 0.12 c0 0.11 0.01
0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02
0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.51
0.02 0.51 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.51 0.02 0.51 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02
0.12 0.02 0.12 1.17 0 1.17 0 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12
c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.64 0 -0.64 -0.12 -0.02
-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.64 -0.02 -0.64 -0.02
0 -0.25 0 -0.25 0.9 0 0.9 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25
0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 1.04 0 1.04 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02
0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.25 0.02 -0.25 0.02 0 0.25 0 0.25 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.77 0
0.77 0 0.02 -0.12 0.02 -0.12 0.77 0 0.77 0 0 0.25 0 0.25 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25
0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.38 0 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12
0.02 0 0.9 0 0.9 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 0.12 c-0.02 0.12 -0.21 0.2 -0.25 0.09z m-10.28 -7.45
c-0.01 -0.16 -0.23 -0.2 -0.25 -0.05 -0.02 0.13 0.02 0.17 0.14 0.17 0.12 0 0.12 0 0.11 -0.12z m26.31 -0.27 l0.02
-0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.64 0.02 -0.64
0.12 -0.02 0.12 -0.02 0 -0.64 0 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0
-0.25 0 0 0.25 0 0.25 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.38 0 0.38 -0.25 0 -0.25 0 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 0 -0.25 0 0
0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 l0 0.12 -0.25 0 -0.25 0
-0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12
-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.64 0 -0.64 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0 0.38 0 0.38 -0.25 0.02 -0.25 0.02 -0.02 0.12
-0.02 0.12 -0.25 0 -0.25 0 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.02 0.11 -0.03
0.12 -0.13 0.12 -0.11 0 -0.12 -0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02
-0.38 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.25 -0.02 0.25 -0.12 0 -0.12 0
-0.02 -0.64 -0.02 -0.64 -0.12 -0.02 c-0.19 -0.03 -0.19 -0.25 -0.01 -0.27 0.12 -0.01 0.12 -0.02 0.12 -0.12 0 -0.18 -0.22
-0.18 -0.24 0.01 -0.01 0.12 -0.02 0.12 -0.13 0.13 -0.11 0.01 -0.12 0.02 -0.14 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02
-0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 1.04 0 1.04 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.77 0.02 0.77 0.02
0.02 0.12 0.02 0.12 0.64 0.02 0.64 0.02 0.01 0.08 c0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.29 0.04 1.31 0.03 l1.29 -0.01 0.02 -0.12z
m-42.35 -0.53 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02
0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.51 0 -0.51 -0.12
-0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12
c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12
-0.02 -0.12 -0.25 0 -0.25 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0 0.38 0 0.38 -0.25 0.01 -0.25 0.01 -0.01
-0.12 c-0.01 -0.12 -0.02 -0.12 -0.12 -0.12 -0.18 0 -0.18 0.22 0.01 0.24 0.12 0.01 0.12 0.02 0.13 0.13 0.01 0.11 0.02 0.12 0.12
0.14 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.13 l0 0.12 -0.25 0 -0.25 0 -0.02 -0.12
c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.38 0 0.38 0.12 0.02 0.12 0.02 0 0.25 0 0.25 -0.12 0 c-0.11 0
-0.12 -0.01 -0.13 -0.12 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.38 0 0.38 0.12 0.02 c0.11 0.02 0.12 0.03 0.12
0.13 l0 0.12 -0.25 0 -0.25 0 -0.02 -0.25 -0.02 -0.25 -0.12 0 -0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0 c-0.11 0 -0.12
-0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13
-0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.25 0 -0.25 0 -0.02 -0.25 -0.02
-0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.64 -0.02
-0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 0 -0.12 0 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0
0.77 0 0.77 0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02
0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.64 0.02 0.64 0.02 0.01 0.08 c0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.26 0.04 1.17 0.03
l1.16 -0.01 0.02 -0.12z m-7.36 -2.37 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02
0.12 -0.02 0 -0.64 0 -0.64 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.51 0 -0.51 0 -0.02 -0.12
-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.02 0.11
-0.03 0.12 -0.13 0.12 -0.11 0 -0.12 -0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02
-0.38 -0.12 -0.02 -0.12 -0.02 0 -0.51 0 -0.51 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12
-0.25 0 -0.25 0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 0 -0.25 0 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25
0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.51 0 -0.51 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 2.61 0 2.61 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.14 l0.01 0.12 1.17 -0.01
1.17 -0.01 0.02 -0.12z m22.35 -0.27 l0.01 -0.12 -0.12 0.01 c-0.13 0.01 -0.17 0.09 -0.13 0.21 0.05 0.12 0.23 0.04 0.24
-0.1z m-3.15 -0.78 l0.02 -0.12 0.25 0 0.25 0 0.02 0.12 0.02 0.12 0.38 0 0.38 0 0.02 -0.12 0.02 -0.12 0.9 -0.02
0.9 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02
-0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0
-0.38 0 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.02
0.11 -0.03 0.12 -0.13 0.12 l-0.12 0 0 -0.51 0 -0.51 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02
0.25 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12
-0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.64 -0.02 -0.64 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02
-0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12
0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25
0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12
0.38 0.02 0.38 0.02 0.02 0.12 0.02 0.12 0.64 0 0.64 0 0.02 -0.12 0.02 -0.12 0.51 -0.02 0.51 -0.02 0.02 -0.12 c0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02
0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 -0.02 -0.64 -0.02 0 -0.25 0 -0.25 1.17 0 1.17
0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 0.64
0 0.64 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 c-0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02
0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11 -0.02 0.12 -0.12z m20.52 0 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.01 -0.12 c0.01
-0.12 0.02 -0.12 0.13 -0.13 0.11 -0.01 0.12 -0.02 0.14 -0.12 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.25
0 -0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.01
0.26 -0.01 0.26 -0.12 -0.01 c-0.11 -0.01 -0.12 -0.02 -0.14 -0.12 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01
-0.13 0.12 l-0.02 0.12 -0.25 0 -0.25 0 0 -0.51 0 -0.51 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03
-0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.11 -0.02 -0.12 -0.03 -0.12 -0.13 l0 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 0 -0.12 -0.25 -0.02
-0.25 -0.02 0 -0.25 0 -0.25 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.38 -0.02 -0.38 -0.02 0 -0.25 0
-0.25 0.25 -0.02 0.25 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.25 0 -0.25 0.12 -0.02 0.12 -0.02 0 -0.38 0
-0.38 -0.12 -0.02 -0.12 -0.02 0 -0.38 0 -0.38 0.9 -0.02 0.9 -0.02 0 -0.25 0 -0.25 -0.51 -0.02 -0.51 -0.02
-0.02 -0.12 -0.02 -0.12 -0.77 0 -0.77 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12
0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.9 0 0.9 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 1.04 0.02 1.04 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25
0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.51 0.02 0.51
0.02 0.01 0.08 c0.02 0.17 -0.02 0.17 0.93 0.16 l0.9 -0.01 0.02 -0.12z m14.2 -2.37 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02
-0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.77 0.02 -0.77 0.12
-0.02 0.12 -0.02 0 -0.64 0 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 -0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 0.12
-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.12 0 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25
0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03
0.12 0.13 0.13 l0.12 0.02 0 0.38 0 0.38 -0.38 0.02 -0.38 0.02 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13
0.13 l0.02 0.12 0.51 0.02 0.51 0.02 0 0.12 c0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.38 0.02 -0.38 0.02 0 0.25 0 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12
0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 l-0.02 0.12 -0.51 0.02 -0.51 0.02 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25
0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.24 0.04 1.04 0.03
l1.03 -0.01 0.02 -0.12z m-13.43 -0.53 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1 -0.01 0.11
-0.02 0.11 -0.12z m-47.07 -1.45 l0.01 -0.52 0.25 -0.01 0.25 -0.01 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.01 -0.52
0.01 -0.52 0.12 -0.01 c0.11 -0.01 0.12 -0.02 0.14 -0.12 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 l0
-0.12 -0.25 0 -0.25 0 -0.01 0.25 -0.01 0.25 -0.12 0.01 -0.12 0.01 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02
0.38 -0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.14 -0.01 0.12 -0.02 0.12 -0.13 0.13 l-0.12 0.01 -0.01 0.48 c-0.01 0.56 -0.01
0.57 0.13 0.55 l0.11 -0.01 0.01 -0.52z m13.95 -0.65 l0.02 -0.12 0.51 -0.02 0.51 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02
0.25 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0 -1.3 0 -1.3 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 0 -0.38 0 -0.38 0.25 0
0.25 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11
-0.01 0.12 -0.12 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0
0.38 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12
0.25 -0.02 0.25 -0.02 0 -1.69 0 -1.69 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38
-0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02
-0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 0 -0.25 0 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03
-0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.25 -0.02 0.25 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 c-0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.65 -0.01 -0.65 -0.01 -0.01 -0.12 c-0.02 -0.18 -0.24 -0.19 -0.24 -0.01 0 0.11 0.01
0.12 0.12 0.12 0.18 0.02 0.18 0.24 -0.01 0.27 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02
0.25 0.12 0.02 0.12 0.02 0 0.38 0 0.38 -0.64 0 -0.64 0 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12
c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12
c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 -0.02 0.9 -0.02 0.9 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13
0.13 l-0.02 0.12 -0.25 0 -0.25 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02
-0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.9 -0.02 -0.9 -0.12 -0.02 -0.12 -0.02 -0.02 -0.64 -0.02 -0.64
-0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 0 -0.12 0 -0.02
0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.51 -0.02 0.51
-0.12 0.02 -0.12 0.02 -0.02 0.51 -0.02 0.51 -0.12 0.02 -0.12 0.02 -0.02 1.82 -0.02 1.82 -0.12 0.02 -0.12 0.02 0 0.77 0 0.77
0.12 0.02 0.12 0.02 0.02 0.77 0.02 0.77 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 0.12 0.02 0.02
0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12
0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.77 0 0.77 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.64 0 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 0 -0.12 0 -0.12 0.77 0 0.77 0 0.02 0.12 c0.01 0.1 0.03
0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12
0.02 0.12 0.02 0.02 0.64 0.02 0.64 0.9 0.02 0.9 0.02 0.02 0.12 0.02 0.12 0.64 0.02 0.64 0.02 0.02 0.12 0.02 0.12 1.04 0.02 1.04 0.02
0 0.51 0 0.51 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12
-0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02
0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.38 0 0.38 -0.12
0 c-0.11 0 -0.12 -0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -1.04
0 -1.04 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.12 0 0.12 0.64 0.02
0.64 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01
0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13
0.13 0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.25 0.02 0.25 0.02 0.02
0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0
0.38 0 0.38 -0.38 0.02 -0.38 0.02 0 0.25 0 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13
l-0.12 0.02 -0.02 0.64 -0.02 0.64 -0.25 0.02 -0.25 0.02 0 0.12 0 0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.15
0.04 0.17 0.14 0.16 0.1 -0.01 0.11 -0.02 0.12 -0.12z m39.18 -0.66 l0 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 0 -0.64 0 0
0.25 0 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 -0.01 0.17 0.8 0.16 l0.77 -0.01 0 -0.51z
m-21.03 -0.66 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.77 0 -0.77 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.64 -0.02 0.64 -0.12 0.02 -0.12 0.02 -0.01 0.34 c-0.01 0.45 -0.02 0.43 0.26 0.42
l0.24 -0.01 0.02 -0.12z m-2.37 -0.26 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13
-0.12 l-0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01
-0.12 0.03 -0.12 0.09 -0.03 0.17 -0.01 0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m-2.63 -1.05 c0.01 -0.1 0.03 -0.12 0.13
-0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.25 0 -0.25 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 -0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01 -0.12 0.03 -0.12 0.09 -0.03 0.17 -0.01
0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m7.63 -0.13 l0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.38 0 -0.38 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.38 0 -0.38 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38
0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0.02 -0.25z m-32.11 -1.05 l0 -0.25
-0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 c-0.23 0.02 -0.25 0.02 -0.26 0.09 -0.03 0.17 -0.02 0.17 0.66 0.16 l0.63
-0.01 0 -0.25z m54.46 -0.14 c0.01 -0.12 0.02 -0.12 0.13 -0.13 0.11 -0.01 0.12 -0.02 0.14 -0.12 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.77 0 -0.77 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02
-0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.9 0 -0.9 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02
0.25 -0.02 0.25 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 0 0.38 0 0.38 0.12 0 c0.11 0 0.12 -0.01 0.13 -0.12 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 0 0.25 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0 c0.11 0
0.12 -0.01 0.13 -0.12 l0.02 -0.12 0.25 0 0.25 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02
0.25 0.02 0.25 0.12 0.02 0.12 0.02 0 0.25 0 0.25 -0.12 0.02 -0.12 0.02 -0.01 0.25 -0.01 0.25 -0.12 0.01 c-0.12 0.01 -0.17 0.09 -0.12
0.21 0.04 0.12 0.23 0.04 0.24 -0.09z m-32.35 -0.26 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38
-0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.77 0.02 -0.77 0.02 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13
l0.02 0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.17 0.01 0.17 0.54 0.16 l0.5 -0.01 0.02 -0.12z m11.31 -0.53 c0.01
-0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.51 -0.02
-0.51 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11
0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16
0.1 -0.01 0.11 -0.02 0.12 -0.12z m11.56 -0.26 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.25
0 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02 -0.25 0.25 0 0.25 0 0.02 0.38 0.02 0.38
0.25 0 0.25 0 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.38 0 -0.38 0.12 0 c0.11 0 0.12 0.01 0.13 0.12 0.01
0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0 c0.11 0 0.12 -0.01 0.13 -0.12 0.01
-0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 0 c0.11 0 0.12 0.01 0.13 0.12 0.02 0.11 0.03 0.12 0.13 0.12
l0.12 0 0.02 -0.38 0.02 -0.38 0.12 0 c0.11 0 0.12 0.01 0.13 0.12 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.77 0.02 0.77
0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 l0.12 0 0.02 -0.9 0.02 -0.9 0.25 0 0.25 0 0.02 0.38 0.02
0.38 0.25 0.02 0.25 0.02 0.02 0.51 0.02 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 l0.12 0 0.02
-0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.9 0 -0.9 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -1.3 0 -1.3 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12
-0.9 0.02 -0.9 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02
0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13
0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0 -0.12z m-16.29 -0.26
l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.64 -0.02 -0.64 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02
-0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02
-0.12 -0.02 -0.12 -0.77 0 -0.77 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.38 0 0.38 0.12 0.02 0.12 0.02 0.02 0.25
0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12
0.03 0.12 0.1 0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.26 0.04 1.17 0.03 l1.16 -0.01 0.02 -0.12z m37.09 -0.66 l0.02 -0.25
0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02
0 -0.25 0 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.11 -0.02 -0.12 -0.03 -0.12 -0.13 0
-0.11 0.01 -0.12 0.12 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0 0.25 0 0.25 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25
0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02
0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.01 0.61 c0.01 0.71 0.01 0.7 0.14 0.68 l0.11 -0.01 0.02
-0.25z m-23.94 -0.13 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 0 -1.43
0 -1.43 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03
0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.51 -0.02 0.51 -0.02 0.02 -0.12 0.02 -0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 1.04 0 1.04 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02
0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 l0.02 0.12 1.56 0.02 1.56 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12
0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.64 0.02 0.64 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38
0 0.38 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03
0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12
-0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.51 0 -0.51 0 0
-0.25 0 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25
0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.64 0 0.64 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0 0.25 0
0.02 -1.82 0.02 -1.82 0.12 -0.02 0.12 -0.02 0 -1.04 0 -1.04 -0.51 0 -0.51 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25
0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 l-0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.38
0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.38
0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.64 0.02 -0.64 0.02 -0.02 0.12 -0.02 0.12 -1.82 0 -1.82 0 -0.02 -0.12 -0.02 -0.12
-0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51 -0.02
-0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02
-0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12
-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.77 -0.02
-0.77 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.77 0.02 -0.77 0.02 -0.02 0.12 c-0.01 0.1
-0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.64 0.02 0.64 0.12 0.02 0.12 0.02 0 0.64 0 0.64 -0.12
0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 1.04 -0.02 1.04 -0.12 0.02
-0.12 0.02 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.77 0.02 0.77 0.02 0.02 0.12 0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11
-0.02 0.12 -0.12z m-19.73 -0.93 l0.01 -0.25 0.12 -0.01 c0.18 -0.02 0.19 -0.24 0.01 -0.24 -0.11 0 -0.12 0.01 -0.12 0.12
l-0.01 0.12 -0.25 -0.01 -0.25 -0.01 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 0
-0.38 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 -0.01
0.17 0.8 0.16 l0.77 -0.01 0.01 -0.25z m12.62 0.14 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.11 -0.02 -0.12 -0.03 -0.12
-0.13 0 -0.11 0.01 -0.12 0.12 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02
c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.12z m10.78 -0.26 c0 -0.11 -0.01 -0.12 -0.12
-0.12 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 -0.02 -0.18 -0.24 -0.19 -0.24 -0.01 0 0.11 0.01 0.12 0.12 0.12 0.12 0.01 0.12 0.02
0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02 0.1 -0.12z m-42.33 -0.26 c0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02
-0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38
-0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02
0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.51
0.02 0.51 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03
0.17 0.28 0.16 l0.24 -0.01 0.02 -0.12z m2.88 -0.53 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1
-0.01 0.11 -0.02 0.11 -0.12z m23.43 0 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.51 0 -0.51 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12
0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.01 0.34 c-0.01 0.42 -0.01 0.44 0.13 0.42 0.1 -0.01 0.11 -0.02 0.12 -0.12z
m-22.37 -0.53 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1 -0.01 0.11 -0.02 0.11 -0.12z
m24.74 0 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0
-0.38 0 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 0 -0.25 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13
0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 l-0.12 0.02 -0.01 0.61 c-0.01 0.7 -0.01 0.7 0.13 0.68 0.1 -0.01
0.11 -0.02 0.12 -0.12z m-23.43 -0.39 l0 -0.25 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 c-0.23 0.02 -0.25 0.02
-0.26 0.09 -0.03 0.17 -0.01 0.17 0.53 0.16 l0.5 -0.01 0 -0.25z m19.22 -0.13 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38 -0.12 0 c-0.11 0 -0.12 0.01
-0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01 -0.12 0.03 -0.12 0.09 -0.03
0.17 -0.01 0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m7.09 -1.97 l0 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13
-0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0 0.38 0 0.38 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.31 0 0.3 0.28 0.29 l0.24 -0.01
0 -0.51z m-3.93 -1.45 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1
0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1
0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.25
0 -0.25 -0.12 -0.02 c-0.11 -0.02 -0.12 -0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0
-0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.51 0.02 0.51 0.02 0 0.64 0 0.64 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
l-0.12 0.02 -0.01 0.21 c-0.02 0.32 -0.03 0.3 0.39 0.29 l0.37 -0.01 0.02 -0.12z m-10.78 -0.79 l0.02 -0.12 0.38 -0.02
0.38 -0.02 0.01 -0.12 c0.01 -0.12 0.02 -0.12 0.13 -0.13 0.18 -0.02 0.19 -0.24 0.01 -0.24 -0.11 0 -0.12 0.01 -0.12 0.12 -0.02
0.18 -0.24 0.18 -0.27 -0.01 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.77 -0.02 -0.77 -0.02 -0.02 -0.12
-0.02 -0.12 -0.25 -0.01 -0.25 -0.01 -0.01 -0.12 c-0.01 -0.12 -0.02 -0.12 -0.12 -0.12 -0.18 0 -0.18 0.22 0.01 0.24 0.12 0.01
0.12 0.02 0.13 0.13 0.01 0.11 0.02 0.12 0.12 0.14 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.16 0.03 0.17
0.28 0.16 l0.24 -0.01 0.02 -0.12z m15.78 0 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01
-0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02
-0.25 -0.25 0 -0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12
0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.01 0.21 c0.01 0.29 0.02 0.3 0.14 0.29 0.1 -0.01 0.11 -0.02 0.12 -0.12z
m-13.43 -2.1 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02
-0.12 -0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.01 0.21 c-0.02 0.33 -0.08 0.3 0.79 0.29
l0.77 -0.01 0 -0.12z m27.89 -0.27 l0.01 -0.12 0.91 -0.01 0.91 -0.01 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.77 0 -0.77 0 -0.01 0.25 -0.01 0.25 -0.12 0.01 c-0.12 0.01 -0.17 0.09
-0.12 0.21 0.04 0.12 0.23 0.04 0.24 -0.09z m-31.82 -0.39 l0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.38 0 -0.38 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12
-0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13
0.13 l0.02 0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0.02 -0.25z m29.18 -0.39 c0
-0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.64 0 -0.64 0 -0.01 0.34 c0 0.19 0 0.36 0.01 0.39 0.02 0.04 0.21 0.04 1.05 0.04 l1.03 -0.01 0 -0.12z
m7.38 -0.26 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 0 -0.12 -0.51 0
-0.51 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.21 c-0.01 0.28 0 0.31 0.13 0.29 0.1 -0.01 0.11 -0.02
0.12 -0.12z m-3.95 -0.53 l0.02 -0.12 0.25 -0.01 0.25 -0.01 0.01 0.12 c0.01 0.12 0.02 0.12 0.12 0.12 0.18 0 0.18 -0.22 -0.01
-0.24 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 -0.01 -0.11 -0.02 -0.12 -0.12 -0.14 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.51 0 -0.51 0 0 0.25 0 0.25 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11
-0.02 0.12 -0.12z m15.52 0 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25
0.12 -0.02 0.12 -0.02 0.02 -0.51 0.02 -0.51 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13
l-0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51
-0.02 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12
0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13
l-0.12 0.02 0 0.51 0 0.51 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.9 0 0.9 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13
0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11 -0.02 0.12 -0.12z m-54.2 -0.26 l0 -0.12
-0.38 0 c-0.37 0 -0.38 0 -0.39 0.08 -0.02 0.16 0 0.17 0.39 0.16 l0.37 -0.01 0 -0.12z m35.51 -0.26
l0 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.64 0 -0.64 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0 0.12 0.38 0.02 0.38 0.02
0.02 0.12 0.02 0.12 0.51 0.02 0.51 0.02 0.01 0.08 c0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0 -0.38z m-26.57 -0.26 c0
-0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.64 0 -0.64
0 -0.02 0.12 c-0.02 0.11 -0.03 0.12 -0.13 0.12 -0.11 0 -0.12 -0.01 -0.13 -0.12 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12
0 0 0.25 0 0.25 0.9 0.02 0.9 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28
0.16 l0.24 -0.01 0 -0.12z m21.83 0 c0 -0.11 -0.01 -0.12 -0.12 -0.12 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 l-0.01
-0.12 -0.38 0 -0.38 0 0 0.12 0 0.12 0.39 0.01 0.38 0.01 0 0.11 c0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02
0.1 -0.12z m11.59 0 l0.02 -0.12 0.77 -0.02 0.77 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 c0 -0.11
-0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.9 0 -0.9 0 -0.02 0.12 c-0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.34 c-0.01 0.42 -0.01 0.44 0.13 0.42 0.1 -0.01 0.11 -0.02 0.12 -0.12z m-10.8
-1.05 l0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01
-0.13 0.12 l-0.02 0.12 -0.38 0.02 -0.38 0.02 0 0.25 0 0.25 0.51 0.02 0.51 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1
0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0 -0.38z
m-4.73 -0.39 l0 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.64 0 -0.64 0 0 0.12
0 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01
0 -0.25z m-8.94 -0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0 0.25 0 0.25 0.25 0.02 c0.23 0.02 0.25 0.02
0.26 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.12z m18.95 0 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1
0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 0
c-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.77 0 -0.77 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.9 0 0.9 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.51 0.02
0.51 0.02 0.01 0.08 c0.02 0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11 -0.02 0.12 -0.12z m-41.05 -0.39 l0 -0.25 -0.12 -0.02
-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 0 0.38 0
0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12
0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.25z m-3.68 -1.05 l0 -1.04 -0.12
-0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.77 0 0.77 0.12 0.02 0.12 0.02 0.02
0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.01 0.35 c0.01 0.46 -0.01
0.43 0.28 0.42 l0.24 -0.01 0 -1.04z m22.88 0.39 c0 -0.11 -0.01 -0.12 -0.12 -0.12 -0.12 -0.01 -0.12 -0.02 -0.13
-0.13 -0.02 -0.18 -0.24 -0.19 -0.24 -0.01 0 0.11 0.01 0.12 0.12 0.12 0.12 0.01 0.12 0.02 0.12 0.12 0 0.13 0.02 0.16 0.15 0.14
0.09 -0.01 0.1 -0.02 0.1 -0.12z m3.95 -0.39 l0 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.65
-0.01 -0.65 -0.01 -0.01 -0.12 c-0.01 -0.11 -0.02 -0.12 -0.12 -0.14 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.01 0.25 0.01 0.01 0.12 c0.01 0.11
0.02 0.12 0.12 0.14 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02
0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12
0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0 -0.51z m8.42 0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.13
l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 c-0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0
0.12 0.77 0.02 0.77 0.02 0.01 0.08 c0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0 -0.12z m18.16 -0.01 c0.01 -0.12 0.02 -0.12
0.13 -0.13 l0.12 -0.01 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12
-0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1
0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02
-0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 0 c-0.11 0
-0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12
-0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 -0.02
0.77 -0.02 0.77 -0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.14 -0.01 0.12 -0.02 0.12 -0.13 0.13 -0.19 0.02 -0.19 0.23 0 0.25
0.12 0.01 0.12 0.02 0.12 0.12 0 0.21 0.24 0.22 0.26 0.01z m-28.94 -0.39 l0 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12
l-0.12 0 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02
0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0 -0.25z m-17.34 -0.26 l0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25
-0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02
0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.03 -0.19 0.25 -0.19 0.27 -0.01 0.01 0.12 0.02 0.12
0.12 0.12 0.18 0 0.18 -0.22 -0.01 -0.24 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 l-0.01 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02
-0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 -0.02 -0.64 -0.02 0 -0.25 0 -0.25 0.51 -0.02
0.51 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03
0.12 -0.13 l0 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 0 -0.25 0 -0.25 0.25 0
0.25 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0 0.25 0 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13
-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 0 -0.25 0 -0.25 0.38 0 0.38 0
0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.02 0.11 0.03 0.12 0.13 0.12 l0.12
0 0 -0.25 0 -0.25 -0.12 -0.02 c-0.11 -0.02 -0.12 -0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 0.02 -0.11 0.03 -0.12 0.13 -0.12 l0.12 0 0.02 0.25 0.02 0.25 0.25 0.01 0.25 0.01 0.01 0.12 c0.01 0.11 0.02 0.12 0.12 0.14
0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 l0.12 0 0 -0.25 0 -0.25 -0.26 -0.01 -0.26 -0.01 0.01 -0.25 0.01 -0.25
0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.02 -0.11 0.03 -0.12 0.13 -0.12 0.11 0 0.12 0.01 0.13 0.12 0.01 0.1 0.03 0.12 0.13
0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13
l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01
0.13 -0.12 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -1.3 0 -1.3 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 -0.02 0.12 c-0.01 0.1
-0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.64 0 -0.64
0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 -0.02 -0.64 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 -0.02 -0.25 -0.02 0 -0.12 0 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.64 0 0.64 0 0.02 0.12 0.02 0.12 0.77
0 0.77 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12
-0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.38 0 -0.38 0 -0.02 0.12 c-0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.77 0 -0.77 0 -0.02 -0.12 -0.02 -0.12 -0.38
-0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 0 0.38 0
0.38 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 l0 0.12 -0.25 0 -0.25 0 -0.02 -0.12 c-0.01
-0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02
-0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13
-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.38 -0.02
0.38 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 0 0.51 0 0.51 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25
0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0 0.38 0 0.38 -0.51 0
-0.51 0 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01
-0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 0 -0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0.02
-0.12 0.02 0 0.9 0 0.9 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02
0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1
0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1
0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39
0.1 0.02 0.17 0.01 0.17 0.54 0.16 l0.5 -0.01 0.02 -0.25z m14.98 0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.12 -0.12 -0.01
-0.12 -0.02 -0.13 -0.13 -0.01 -0.12 -0.02 -0.12 -0.13 -0.13 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 -0.01 -0.11 -0.02 -0.12
-0.12 -0.14 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02
-0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 0 -0.38 0 0 0.25 0 0.25
0.51 0.02 0.51 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.38 0.01 0.38 0.01 0.01 0.12 c0.01 0.12 0.02 0.12 0.13 0.13
0.12 0.01 0.12 0.02 0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02 0.1 -0.12z m14.99 -1.18 l0 -0.25 -0.12
-0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 0 -0.38 0 -0.38 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12
-0.13 l0 -0.12 -0.25 0 -0.25 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.64 0 0.64 0.12 0.02 c0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.25z m10.8
0.13 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.9
0 -0.9 -0.25 0 -0.25 0 -0.02 0.12 c-0.02 0.11 -0.03 0.12 -0.13 0.12 -0.11 0 -0.12 -0.01 -0.13 -0.12 -0.02 -0.11 -0.03
-0.12 -0.13 -0.12 l-0.12 0 0 0.9 0 0.9 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02 0.3 0.14 0.29 0.1 -0.01 0.11 -0.02
0.12 -0.12z m3.4 -0.92 l0 -0.77 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25
-0.02 -0.02 -0.25 -0.02 -0.25 -0.25 0 -0.25 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.02
0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.01 0.21 c0.01 0.32 -0.01 0.3 0.41 0.29
l0.37 -0.01 0 -0.77z m-49.19 0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0
0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02
0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17
0.01 0.17 0.54 0.16 l0.5 -0.01 0 -0.12z m20.78 0 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13
-0.13 l-0.02 -0.12 -0.51 0 -0.51 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0.01 0.17
0.54 0.16 l0.5 -0.01 0 -0.12z m17.38 0 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 0 -0.12 -0.51 -0.02 -0.51
-0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.38
0 -0.38 0.12 -0.02 0.12 -0.02 0.01 -0.38 0.01 -0.38 0.12 -0.01 c0.12 -0.01 0.12 -0.02 0.12 -0.12 0 -0.18 -0.22 -0.18
-0.24 0.01 l-0.01 0.12 -0.25 0.01 -0.25 0.01 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02
-0.12 0.02 0 0.64 0 0.64 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0.02 -0.12z m4.73 0 l0.02 -0.12 0.25
-0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.01 -0.38 0.01
-0.38 0.12 -0.01 c0.18 -0.02 0.19 -0.24 0.01 -0.24 -0.11 0 -0.12 0.01 -0.12 0.12 -0.01 0.12 -0.01 0.12 -0.13 0.12 l-0.12
-0.01 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.11 -0.02 -0.12 -0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12 -0.13 0.11 -0.02 0.12
-0.03 0.12 -0.13 l0 -0.12 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.87 c-0.01 1.05 -0.03 0.96 0.26
0.95 l0.24 -0.01 0.02 -0.12z m-27.37 -0.26 l0 -0.12 -0.25 0 c-0.23 0 -0.25 0 -0.26 0.08 -0.02 0.15 0.01 0.17 0.26
0.16 l0.24 -0.01 0 -0.12z m17.11 -0.26 l0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -1.17 0 -1.17 -0.12 -0.02 -0.12 -0.02
-0.02 -0.64 -0.02 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12
-0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 0 0.51 0 0.51 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.64 0.02 0.64 0.12 0.02 c0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12
-0.12 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.01 0.61 c0.01 0.75 -0.01 0.7 0.28 0.68 l0.24 -0.01 0.02 -0.38z m-13.69 -0.79
c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 -0.01 0.21 c-0.02
0.32 -0.05 0.3 0.53 0.29 l0.5 -0.01 0 -0.12z m-2.35 -0.79 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03
0.12 -0.13 l0 -0.12 -0.51 0 -0.51 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01 -0.12 0.03 -0.12 0.09
-0.03 0.17 -0.01 0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m9.72 -0.26 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02
0.18 0.13 0.16 0.1 -0.01 0.11 -0.02 0.11 -0.12z m1.58 -0.53 l0 -0.64 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 0 -0.51 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02
0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12
0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25
0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29
0.02 0.3 0.14 0.29 l0.11 -0.01 0 -0.64z m23.69 0.26 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.38 0 -0.38
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02
-0.38 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02
-0.02 0.38 -0.02 0.38 -0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 -0.02 0.17 0.93 0.16 l0.9 -0.01 0.02 -0.12z m-25.78 -0.26
c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13 -0.12 l-0.12 0 0 0.25 0 0.25 0.12 0.02
0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16 0.1 -0.01 0.11 -0.02 0.12 -0.12z m16.05 0 l0.02
-0.12 0.38 -0.02 0.38 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 -0.01 -0.25 -0.01 -0.25 0.12 -0.01 c0.12 -0.01 0.12
-0.02 0.12 -0.12 0 -0.18 -0.22 -0.18 -0.24 0.01 l-0.01 0.12 -0.52 0.01 -0.52 0.01 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02
-0.01 0.21 c-0.02 0.33 -0.08 0.3 0.79 0.29 l0.77 -0.01 0.02 -0.12z m-27.36 -0.66 l0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02
-0.25 0.02 -0.25 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02
-0.38 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02
-0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0 -0.25 0 -0.02 -0.12 c-0.02 -0.11 -0.03
-0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.38 0 0.38 0 0.02 -0.12 0.02
-0.12 0.51 0 0.51 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.01 0.61 c0.01 0.71 0.01 0.7 0.14 0.68 l0.11 -0.01 0.02 -0.25z
m22.08 -0.79 l0 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.25 0 -0.25 0.25 -0.02 0.25 -0.02 0 -0.25 0 -0.25 -1.3 0
-1.3 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.24 0.04 1.04 0.03 l1.03 -0.01 0
-0.25z m10 -0.66 l0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0
0.38 0 0.38 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.38z m-22.36 -0.26
l0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.77 -0.02 -0.77 -0.02 -0.02
-0.12 -0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 -0.02 0.12 -0.51 0.02 -0.51 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02
0.25 0.25 0.02 0.25 0.02 0.02 0.12 c0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.02 -0.11 0.03 -0.12 0.13 -0.12 0.11 0 0.12 0.01 0.13
0.12 0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 l0.02 -0.12 0.9 0 0.9 0 0.02 0.12 0.02 0.12 0.38 0.02 0.38
0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0 -0.38z
m-25.25 -0.26 l0 -0.38 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12
-0.02 -0.12 -0.02 -0.02 -0.64 -0.02 -0.64 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12
0.02 0 1.04 0 1.04 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.38 0.02 0.38 0.02 0.02 0.12 c0.01
0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.01 0.21 c0.01 0.31 0 0.3 0.28 0.29 l0.24 -0.01 0 -0.38z m55.77 0.26 c0.01 -0.12 0.02
-0.12 0.13 -0.13 0.12 -0.01 0.12 -0.02 0.13 -0.13 l0.01 -0.12 0.25 -0.01 0.25 -0.01 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.64 -0.02 -0.64
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.9 0 -0.9 0 0 0.25 0 0.25 0.38 0.02 0.38 0.02 0.02
0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
l0.12 0.02 0 0.25 0 0.25 -0.12 0.02 -0.12 0.02 -0.01 0.52 -0.01 0.52 -0.12 0.01 c-0.12 0.01 -0.12 0.02 -0.13 0.13 l-0.01 0.12
-0.25 0.01 c-0.24 0.01 -0.25 0.02 -0.26 0.09 -0.02 0.15 0.01 0.17 0.26 0.16 l0.24 -0.01 0.01 -0.12z m-4.2 -0.26 l0.02 -0.12
0.51 -0.02 0.51 -0.02 0.02 -0.25 0.02 -0.25 0.38 -0.02 0.38 -0.02 0 -0.12 0 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -1.04 0 -1.04 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.12 0.02 c0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0.02 -0.12z
m-8.15 -0.53 l0.02 -0.38 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.77 0 -0.77 0 -0.02 0.12
c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 c0.23 0.02
0.25 0.02 0.26 0.1 0.02 0.17 0 0.17 0.67 0.16 l0.63 -0.01 0.02 -0.38z m-49.19 -0.26 c0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12
-0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12
-0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02
0.25 -0.02 0.25 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.02 0.11 -0.03 0.12 -0.13 0.12 l-0.12 0 -0.02 -0.25 -0.02 -0.25 -0.51 -0.02
-0.51 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.11 -0.02 -0.12 -0.03 -0.12 -0.13 0 -0.11 0.01 -0.12 0.12
-0.13 l0.12 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38
0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12
0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02
0 0.51 0 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12
0.1 0.01 0.05 0.02 0.1 0.02 0.12 0.01 0.03 0.26 0.04 1.17 0.03 l1.16 -0.01 0.02 -0.12z m18.68 0 l0.02 -0.12 0.25 -0.02 0.25
-0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02
-0.12 0.25 -0.02 0.25 -0.02 0 -0.51 0 -0.51 -0.12 -0.02 -0.12 -0.02 0 -0.25 0 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02
-0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25
0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01
-0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 l-0.12 -0.02 0 -1.43 0 -1.43 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12
-0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13
l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12
0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12
0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 1.3 0 1.3 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0
0.25 0 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 l0
0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0 0.25 0 0 -0.77 0 -0.77 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02
-0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03
-0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.9 0
-0.9 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.64 0 0.64 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12
0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.11 0.02 0.12 0.03 0.12 0.13 0 0.11 -0.01 0.12 -0.12 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -1.04 0 -1.04 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01
-0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11 -0.03 -0.12 -0.13
-0.12 l-0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 -0.02 0.64 -0.02 0.64
-0.12 0.02 -0.12 0.02 -0.02 0.64 -0.02 0.64 -0.12 0.02 -0.12 0.02 -0.02 1.04 -0.02 1.04 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25
-0.25 0 -0.25 0 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02
-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -2.22 0 -2.22 0.12 -0.02 0.12 -0.02 0 -0.25 0 -0.25
-0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02
0.38 -0.02 0.38 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.51 0 0.51
0.77 0.02 0.77 0.02 0.02 0.12 0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38
0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 0.12 0.02 0 0.38 0 0.38 -0.12 0.02 -0.12
0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1
0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02
0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.51 0.02 0.51 0.12 0.02 c0.1
0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03
0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0.02
-0.12z m25.76 0 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1 -0.01 0.11 -0.02 0.11 -0.12z
m11.33 -1.32 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13
0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.11
-0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.64 0 -0.64 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11
0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16
l0.24 -0.01 0.02 -0.12z m-12.36 -0.66 l0.02 -0.51 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.12
c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.01 0.38 -0.01 0.01 0.12 c0.01 0.12 0.02 0.12
0.12 0.12 0.18 0 0.18 -0.22 -0.01 -0.24 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 -0.01 -0.11 -0.02 -0.12 -0.12 -0.14 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1
-0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 -0.01 0.61 c-0.01 0.7 -0.01 0.7 0.13 0.68
l0.11 -0.01 0.02 -0.51z m7.36 0.26 l0.02 -0.25 0.25 -0.02 0.25 -0.02 0 -0.38 0 -0.38 -0.12 -0.02 c-0.1 -0.01 -0.12
-0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02
-0.12 -0.25 0 -0.25 0 0 0.77 0 0.77 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02 0.15
0.04 0.17 0.14 0.16 l0.11 -0.01 0.02 -0.25z m-13.69 -0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 0 -0.25 0 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02
0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.12z m-15.5 -0.39 l0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02
-0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 0.51 0 0.51 0 0.02 0.25 0.02 0.25 0.12 0 c0.11 0 0.12 -0.01 0.13 -0.12
0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25
-0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12
-0.25 0 -0.25 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0
0.38 0 0.38 0.12 0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.15 0.04 0.17 0.14 0.16 l0.11 -0.01 0.02 -0.25z m32.07 -0.92
l0 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.02 -0.11
-0.03 -0.12 -0.13 -0.12 l-0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 -0.12 0.02 -0.01
0.34 c-0.01 0.48 -0.08 0.43 0.66 0.42 l0.63 -0.01 0 -0.38z m-13.14 -1.58 l0.02 -0.9 0.12 -0.02 0.12 -0.02
0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.38 -0.02 0.38 -0.02 0.02 -0.12 0.02 -0.12 0.25 0 0.25 0 0.02
0.12 0.02 0.12 0.25 0 0.25 0 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.77 0 -0.77 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 1.04 0 1.04 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02 0.3 0.14
0.29 l0.11 -0.01 0.02 -0.9z m-6.59 0.53 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1 -0.01
0.11 -0.02 0.11 -0.12z m12.91 -1.05 l0.02 -0.64 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.64 0
0.64 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0 0.25 0 0 -0.12 c0 -0.11 -0.01
-0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13
-0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1
-0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 0 -0.51 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12
-0.25 0.02 -0.25 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.64 0 0.64 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02 0.3
0.14 0.29 l0.11 -0.01 0.02 -0.64z m13.14 -0.39 l0 -1.04 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11
-0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25
0.02 0 0.25 0 0.25 0.77 0.02 0.77 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13
0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.64 0.02 0.64 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02
0.3 0.14 0.29 l0.11 -0.01 0 -1.04z m-34.44 0.66 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13
0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13
0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02
-0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.01 0.34 c-0.01 0.45 -0.02 0.43 0.26 0.42 l0.24 -0.01 0.02 -0.12z m3.42
-1.32 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.77 0 -0.77
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.38 0 -0.38 0 -0.02
0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1
-0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02
-0.12 0.02 0 0.38 0 0.38 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01
0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.01 0.48 c0.01 0.6 -0.01 0.56 0.28 0.55 l0.24 -0.01 0.02 -0.12z m25.5 -0.26 l0
-0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02
-0.02 -0.12 -0.02 -0.12 -0.9 0 -0.9 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.25 -0.01 0.25
-0.12 0.01 c-0.12 0.01 -0.12 0.02 -0.12 0.12 0 0.18 0.22 0.18 0.24 -0.01 l0.01 -0.12 0.25 -0.01 0.25 -0.01 0.02 -0.12 0.02 -0.12
0.64 0 0.64 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25
0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02 0.3 0.14 0.29 l0.11 -0.01 0 -0.38z m-40.23 -0.26 c0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 -0.02 -0.12 -0.02
-0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.51 -0.02 -0.51 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 0 0.12 c0
0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.77 0.02 0.77 0.12 0.02 0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 c0.11 0.02 0.12 0.03 0.12 0.13
0 0.11 -0.01 0.12 -0.12 0.13 l-0.12 0.02 -0.02 0.38 -0.02 0.38 -0.12 0.02 c-0.09 0.01 -0.12 0.03 -0.12 0.09 -0.02 0.15 0.01
0.17 0.26 0.16 l0.24 -0.01 0.02 -0.12z m-3.42 -0.79 c0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.02 -0.11 -0.03 -0.12 -0.13 -0.12 -0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.25 0.02 -0.25 0.02 0 0.38 0 0.38 0.12
0.02 c0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0.02 0.17 0.41 0.16 l0.37 -0.01 0.02 -0.12z m12.63 0 l0.02 -0.12 0.25 -0.02 0.25
-0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 l0
-0.12 -0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.01 0.34 c-0.01 0.42 -0.01 0.44 0.13 0.42 0.1
-0.01 0.11 -0.02 0.12 -0.12z m9.19 0 c0 -0.15 -0.22 -0.18 -0.24 -0.04 -0.02 0.13 0.02 0.18 0.13 0.16 0.1 -0.01 0.11
-0.02 0.11 -0.12z m-25.25 -0.79 c0 -0.11 -0.01 -0.12 -0.12 -0.12 l-0.12 -0.01 0.01 -0.38 0.01 -0.38 0.12 -0.02 0.12
-0.02 0.02 -0.38 0.02 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.38
0.02 -0.38 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01
-0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.64 -0.02 0.64 -0.02 0 -0.12 c0 -0.11 -0.01
-0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38
0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.51 -0.02 0.51 -0.38
0.02 -0.38 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.38 0 0.38 0.12 0.02
c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.02 0.11 0.03 0.12 0.14 0.12 0.12 0.01 0.12 0.02
0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02 0.1 -0.12z m25.27 -0.13 l0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12
-0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12
-0.03 0.13 -0.13 l0.02 -0.12 0.51 0 0.51 0 0.02 0.12 0.02 0.12 0.25 0 0.25 0 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12
-0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38
0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01
0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.48 c-0.01 0.56
-0.01 0.57 0.13 0.55 l0.11 -0.01 0.02 -0.25z m-6.07 -1.71 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.64 0 -0.64 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02
c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.12z m24.46 0 c0 -0.11 -0.01 -0.12 -0.12
-0.12 -0.12 -0.01 -0.12 -0.02 -0.13 -0.13 -0.01 -0.12 -0.02 -0.12 -0.13 -0.13 l-0.12 -0.01 -0.01 -0.25 -0.01 -0.25 -0.12
-0.01 -0.12 -0.01 0.01 -0.25 0.01 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12
-0.03 0.13 -0.13 l0.02 -0.12 0.38 0 0.38 0 0.02 0.12 c0.02 0.11 0.03 0.12 0.13 0.12 0.11 0 0.12 -0.01 0.13 -0.12 0.01 -0.1
0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01
0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.01 0.12 0.01 0.01 0.25 0.01 0.25 0.12 0.01 c0.12 0.01 0.12 0.02 0.13 0.13 0.01 0.12 0.02
0.12 0.13 0.13 0.12 0.01 0.12 0.02 0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02 0.1 -0.12z m-12.35 -0.53 l0.02
-0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 0.02 -0.12 1.56 0 1.56 0 0.02 0.12 0.02 0.12 2.09 0 2.09 0 0 -0.25 0 -0.25
-0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13
-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02
-0.02 -0.64 -0.02 -0.64 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 0 c-0.11 0 -0.12 0.01
-0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.77 -0.02 0.77 -0.12 0.02 -0.12 0.02 -0.02 0.38 -0.02 0.38
-0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.02 0.11 -0.03 0.12 -0.13 0.12 -0.11 0
-0.12 -0.01 -0.13 -0.12 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02
-0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 0
c-0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.38 0 -0.38 0 0
-0.38 0 -0.38 0.12 -0.02 0.12 -0.02 0 -0.64 0 -0.64 -0.38 0 -0.38 0 -0.02 0.12 -0.02 0.12 -0.9 0 -0.9
0 0 -0.38 0 -0.38 0.12 -0.02 0.12 -0.02 0 -0.25 0 -0.25 -0.9 -0.02 -0.9 -0.02 0 -0.38 0 -0.38 0.12 -0.02
c0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12
-0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02
-0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0 -0.25 0 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -1.17 0 -1.17
0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.77
0.02 0.77 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02
0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02
c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.12 0.02
c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03
0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03
0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0.02 -0.12z m18.13 -0.53 c0 -0.11 -0.01 -0.12 -0.12 -0.12 -0.12 -0.01
-0.12 -0.01 -0.12 -0.13 l0.01 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.64 -0.02 0.64 -0.02 0.02 -0.12 0.02 -0.12 0.51
0 0.51 0 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13
0.13 l0.02 0.12 0.25 0 0.25 0 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01
-0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13
-0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -1.3 0 -1.3 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.25 0
0.25 0.12 0.01 c0.12 0.01 0.12 0.02 0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1 -0.02 0.1 -0.12z m-39.44 -1.58
l0.02 -0.38 0.12 -0.02 0.12 -0.02 0 -0.9 0 -0.9 -0.12 0 -0.12 0 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25
-0.02 0.25 -0.12 0.02 -0.12 0.02 0 0.51 0 0.51 0.12 0.02 0.12 0.02 0.01 0.21 c0.01 0.29 0.02 0.3 0.14 0.29 l0.11 -0.01 0.02 -0.38z
m13.15 -0.39 l0.02 -0.25 0.25 -0.02 0.25 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12
0.38 0 0.38 0 0.02 0.12 0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.02 0.11 0.03 0.12 0.13 0.12 l0.12 0 0.02 -0.25 0.02 -0.25 0.12
-0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.38 -0.02
-0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 0 -0.64 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03
-0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.87 c-0.01 0.99 -0.01 0.96 0.13 0.95 l0.11 -0.01 0.02 -0.25z
m23.13 -0.53 l0 -0.51 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02
-0.25 -0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01
-0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02
-0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 -0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 0 -0.38 0
0 0.12 c0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.25 0.02 0.25 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01
0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12
0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13
0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.16 0.03 0.17
0.28 0.16 l0.24 -0.01 0 -0.51z m11.84 -0.13 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25
-0.12 -0.02 -0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02
-0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12
-0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.51 -0.02 -0.51 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03 -0.12
-0.13 -0.12 l-0.12 0 0 0.51 0 0.51 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1
0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.38 0.02 0.38 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.38 0.02 c0.37 0.02 0.38 0.02 0.39 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.12z m-21.55 -0.53 c0.01
-0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.9 0 -0.9 -0.12 -0.02 -0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 -0.02
-0.12 -0.02 -0.02 -0.38 -0.02 -0.38 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02
0 1.17 0 1.17 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 l0.12 0.02 0.01 0.35 c0.01 0.43 0.01 0.43
0.14 0.42 0.1 -0.01 0.11 -0.02 0.12 -0.12z m3.68 -0.26 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13
l0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1
-0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.38 0 -0.38 0 -0.02 0.12 c-0.01 0.1 -0.03
0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.48 c-0.01 0.61 -0.05 0.56 0.39 0.55 l0.37 -0.01 0.02 -0.12z m-24.99 -0.26
c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.11 -0.02 0.12 -0.03 0.12 -0.13 0 -0.11 -0.01 -0.12 -0.12 -0.13 -0.1 -0.01 -0.12 -0.03
-0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13
l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 -0.12 -0.02 0 -0.38 0 -0.38 0.12 -0.02 0.12 -0.02 0.02 -0.64 0.02 -0.64
0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 c0.11 -0.02 0.12 -0.03 0.12 -0.13 l0 -0.12 -0.25 0 -0.25 0 -0.02 0.12
-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01
-0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 -0.12 0.02 -0.02 0.25 -0.02 0.25
-0.12 0.02 c-0.11 0.02 -0.12 0.03 -0.12 0.13 0 0.11 0.01 0.12 0.12 0.13 l0.12 0.02 0.02 0.38 0.02 0.38 0.12 0.02 0.12 0.02 0.02 0.25
0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13
0.09 0.01 0.12 0.03 0.12 0.1 0.02 0.17 0 0.17 0.67 0.16 l0.63 -0.01 0.02 -0.12z m18.15 0 c0.01 -0.1 0.03 -0.12 0.13
-0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 l0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 -0.02 0.12 -0.02 0.01
-0.38 0.01 -0.38 0.12 -0.01 c0.12 -0.01 0.12 -0.02 0.12 -0.12 0 -0.18 -0.22 -0.18 -0.24 0.01 -0.01 0.12 -0.02 0.12 -0.13
0.13 -0.11 0.01 -0.12 0.02 -0.14 0.12 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13
0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 -0.01 0.48 c-0.01 0.56 -0.01 0.57 0.13
0.55 0.1 -0.01 0.11 -0.02 0.12 -0.12z m14.19 -0.26 c0 -0.11 -0.01 -0.12 -0.12 -0.12 l-0.12 -0.01 0.01 -0.52 0.01
-0.52 0.12 -0.02 0.12 -0.02 0.02 -0.25 0.02 -0.25 0.12 0 c0.11 0 0.12 0.01 0.13 0.12 l0.02 0.12 0.25 0 0.25 0 0.02 -0.12 0.02
-0.12 0.25 -0.02 0.25 -0.02 0 -0.25 0 -0.25 -0.51 0 -0.51 0 -0.02 0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.25 -0.02
0.25 -0.12 0.02 -0.12 0.02 0 0.64 0 0.64 0.12 0.01 c0.12 0.01 0.12 0.02 0.12 0.12 0 0.13 0.02 0.16 0.15 0.14 0.09 -0.01 0.1
-0.02 0.1 -0.12z m-16.03 -0.53 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01
0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0
-0.38 0 -0.38 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
-0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13
l-0.12 0.02 -0.02 0.25 -0.02 0.25 -0.12 0.02 c-0.09 0.01 -0.12 0.03 -0.12 0.09 -0.02 0.16 0 0.17 0.39 0.16 l0.37 -0.01 0.02
-0.12z m-1.32 -1.32 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1
-0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13
l0.12 -0.02 0 -0.25 0 -0.25 -0.25 0 -0.25 0 -0.02 0.12 -0.02 0.12 -0.38 0.02 -0.38 0.02 -0.02 0.12 -0.02 0.12 -0.25 0.02
-0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12
c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13
0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01 -0.12 0.03
-0.12 0.09 -0.03 0.17 -0.01 0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m7.63 -0.13 l0.02 -0.25 0.25 -0.02 0.25 -0.02 0 -0.25
0 -0.25 -0.12 -0.02 c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25 -0.02 -0.25 -0.02 -0.02 -0.12 c-0.02 -0.11 -0.03
-0.12 -0.13 -0.12 l-0.12 0 0 0.25 0 0.25 0.12 0.02 0.12 0.02 0.01 0.48 c0.01 0.57 0.01 0.57 0.14 0.55 l0.11 -0.01 0.02
-0.25z m-16.83 -0.92 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03
0.13 -0.13 l0.02 -0.12 0.25 -0.02 0.25 -0.02 0.02 -0.12 c0.02 -0.11 0.03 -0.12 0.13 -0.12 0.11 0 0.12 0.01 0.13 0.12 0.02 0.11 0.03
0.12 0.13 0.12 l0.12 0 0 -0.25 0 -0.25 -1.04 0 -1.04 0 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02
-0.01 0.48 c-0.01 0.56 -0.01 0.57 0.13 0.55 0.1 -0.01 0.11 -0.02 0.12 -0.12z m22.08 -0.39 l0 -0.25 -0.12 -0.02
c-0.1 -0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.38 -0.02 -0.38 -0.02 -0.02 -0.12 c-0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12
-0.77 0 -0.77 0 0 0.12 c0 0.11 0.01 0.12 0.12 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12
0.03 0.13 0.13 l0.02 0.12 0.25 0.02 0.25 0.02 0.02 0.12 0.02 0.12 0.64 0.02 0.64 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.09 0.01 0.12
0.03 0.12 0.1 0.02 0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0 -0.25z m1.86 0 l0.02 -0.25 0.51 0 0.51 0 0.02 0.12 0.02 0.12
0.38 0 0.38 0 0 -0.12 c0 -0.11 -0.01 -0.12 -0.12 -0.13 l-0.12 -0.02 -0.02 -0.25 -0.02 -0.25 -0.12 -0.02 c-0.1
-0.01 -0.12 -0.03 -0.13 -0.13 -0.01 -0.1 -0.03 -0.12 -0.13 -0.13 -0.1 -0.01 -0.12 -0.03 -0.13 -0.13 l-0.02 -0.12 -0.25
-0.02 -0.25 -0.02 -0.02 -0.12 -0.02 -0.12 -0.38 -0.02 -0.38 -0.02 -0.02 -0.12 -0.02 -0.12 -0.64 -0.02 -0.64 -0.02 -0.02
-0.12 -0.02 -0.12 -0.77 0 -0.77 0 0 0.12 0 0.12 0.25 0.02 0.25 0.02 0.02 0.12 c0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12
0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 0.01 0.1 0.03 0.12 0.13 0.13 0.1 0.01 0.12 0.03 0.13 0.13 l0.02
0.12 0.25 0.02 0.25 0.02 0.02 0.25 0.02 0.25 0.12 0.02 c0.1 0.01 0.12 0.03 0.13 0.13 l0.02 0.12 0.25 0.02 c0.23 0.02 0.25 0.02 0.26 0.1 0.02
0.16 0.03 0.17 0.28 0.16 l0.24 -0.01 0.02 -0.25z m10 -0.39 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13
-0.13 l0.02 -0.12 0.38 -0.02 0.38 -0.02 0.02 -0.12 c0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1
0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1 0.03 -0.12 0.13 -0.13 0.1 -0.01 0.12 -0.03 0.13 -0.13 0.01 -0.1
0.03 -0.12 0.13 -0.13 l0.12 -0.02 0 -0.25 0 -0.25 -0.12 0 c-0.11 0 -0.12 0.01 -0.13 0.12 l-0.02 0.12 -0.38 0.02
-0.38 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 l-0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02
0.12 -0.02 0.12 -0.25 0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03
0.12 -0.13 0.13 -0.1 0.01 -0.12 0.03 -0.13 0.13 -0.01 0.1 -0.03 0.12 -0.13 0.13 -0.09 0.01 -0.12 0.03 -0.12 0.09 -0.03 0.17
-0.01 0.17 0.53 0.16 l0.5 -0.01 0.02 -0.12z m-24.46 -0.79 l0.02 -0.12 0.51 -0.02 0.51 -0.02 0.02 -0.12 0.02 -0.12 0.25
-0.02 0.25 -0.02 0.02 -0.12 0.02 -0.12 0.25 -0.02 0.25 -0.02 0 -0.25 0 -0.25 -1.56 0 -1.56 0 -0.02 0.12 -0.02 0.12 -0.25
0.02 -0.25 0.02 -0.02 0.12 c-0.01 0.1 -0.03 0.12 -0.13 0.13 l-0.12 0.02 0 0.25 0 0.25 0.51 0.02 0.51 0.02 0.01 0.08 c0.02 0.17 0.02
0.17 0.41 0.16 l0.37 -0.01 0.02 -0.12z m2.89 -4.74 l0.01 -0.12 -0.12 0.01 c-0.13 0.01 -0.17 0.09 -0.13 0.21 0.05 0.12
0.23 0.04 0.24 -0.1z M21.87 25.3 c-0.06 -0.16 -0.01 -0.2 0.25 -0.2 l0.25 0 0 0.12 0 0.12 -0.24 0.01
c-0.18 0.01 -0.24 0 -0.26 -0.04z M27.64 -1.36 l0 -0.13 0.12 0.01 c0.12 0.01 0.12 0.02 0.13 0.13 l0.01 0.12 -0.13 0
-0.13 0 0 -0.13z M-38.37 -30.2 c-0.05 -0.12 0 -0.2 0.12 -0.2 0.17 0 0.18 0.22 0.01 0.24 -0.07 0.01 -0.11 -0.01
-0.12 -0.04z"""


def zodiac_goat_emblem(cx: float, cy: float, radius: float = 13.5) -> list[str]:
    """Traditional red paper-cut ram among blossoms, centred at (cx, cy).

    The motif is 2 * radius wide (27 mm at the default radius). It is one
    ``accent`` even-odd fill, so the paper background shows through its
    cut-out details; blossoms, ram, vine and grass scale together.
    """
    lines = [
        r"  \begin{scope}[shift={(%.2f,%.2f)}, scale=%.4f]" % (cx, cy, radius / 13.5),
        r"    \fill[accent, even odd rule] svg{",
    ]
    lines.extend("      " + line for line in GOAT_PAPER_CUT_SVG.strip().splitlines())
    lines.extend([
        r"    };",
        r"  \end{scope}",
    ])
    return lines


def solar_terms_by_season() -> list[tuple[str, str, list[tuple[str, str, bool]]]]:
    """Collect 2027 solar terms and group them into the four seasons."""
    term_dates: dict[str, dt.date] = {}
    cur = dt.date(YEAR, 1, 1)
    while cur.year == YEAR:
        day = sxtwl.fromSolar(cur.year, cur.month, cur.day)
        if day.hasJieQi():
            term_dates[JIEQI_NAMES[day.getJieQi()]] = cur
        cur += dt.timedelta(days=1)
    groups = [
        ("春", "SPRING", ["立春", "雨水", "惊蛰", "春分", "清明", "谷雨"]),
        ("夏", "SUMMER", ["立夏", "小满", "芒种", "夏至", "小暑", "大暑"]),
        ("秋", "AUTUMN", ["立秋", "处暑", "白露", "秋分", "寒露", "霜降"]),
        ("冬", "WINTER", ["立冬", "小雪", "大雪", "冬至", "小寒", "大寒"]),
    ]
    key_terms = {"立春", "立夏", "立秋", "立冬", "春分", "夏至", "秋分", "冬至"}
    result = []
    for cn, en, names in groups:
        entries = []
        for name in names:
            d = term_dates[name]
            entries.append((name, f"{d.month:02d}.{d.day:02d}", name in key_terms))
        result.append((cn, en, entries))
    return result


def build_cover_page(img_rel: str) -> str:
    x0, x1 = 160.0, 285.0
    out: list[str] = []
    add = out.append
    add(r"\begin{tikzpicture}[remember picture, overlay, x=1mm, y=1mm, shift={(current page.south west)}]")
    add(r"  \fill[%s] (0,0) rectangle (297,210);" % PAGE_BACKGROUND)
    add(
        r"  \node[anchor=north west, inner sep=0pt] at (0,210) "
        r"{\includegraphics[width=%smm,height=%smm]{%s}};"
        % (PHOTO_W_MM, PHOTO_H_MM, tex_escape(img_rel))
    )
    add(r"  \node[anchor=base west, font=\sffamily\fontsize{8}{8}\selectfont, text=muted] "
        r"at (%.1f,199.5) {YEARLY CALENDAR};" % x0)
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{8}{8}\selectfont, text=muted] "
        r"at (%.1f,199.5) {YEAR OF THE GOAT};" % x1)
    add(r"  \node[anchor=base west, font=\bfseries\fontsize{68}{68}\selectfont, text=ink] "
        r"at (158.0,140.0) {2027};")
    for emblem_line in zodiac_goat_emblem(259.5, 147.0, 13.5):
        add(emblem_line)
    add(r"  \node[anchor=north, font=\sffamily\bfseries\fontsize{8.2}{8.2}\selectfont, text=labeldark] "
        r"at (259.5,129.2) {丁未 · 羊年};")
    add(r"  \draw[accent, line width=0.8pt] (%.1f,126.0) -- (%.1f,126.0);" % (x0, x0 + 26))
    add(r"  \node[anchor=base west, font=\bfseries\fontsize{22}{22}\selectfont, text=ink] "
        r"at (%.1f,111.0) {月历};" % x0)
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{8.5}{8.5}\selectfont, text=muted] "
        r"at (%.1f,112.0) {CALENDAR};" % x1)
    add(r"  \node[anchor=base west, font=\sffamily\fontsize{8.5}{8.5}\selectfont, text=labeldark] "
        r"at (%.1f,97.0) {二〇二七 · 岁次丁未};" % x0)

    # 24 solar terms, grouped by season (4 rows x 6 columns; seasons as row headers)
    label_w = 14.0
    colw = (x1 - x0 - label_w) / 6.0
    terms_top = 85.0
    terms_rowh = 11.5
    terms_bottom = terms_top - 4 * terms_rowh

    for r_i in range(1, 4):
        ysep = terms_top - r_i * terms_rowh
        add(r"  \draw[linec, line width=0.25pt] (%.1f,%.2f) -- (%.1f,%.2f);"
            % (x0, ysep, x1, ysep))
    add(r"  \draw[linec, line width=0.35pt] (%.1f,%.2f) -- (%.1f,%.2f);"
        % (x0, terms_top, x1, terms_top))
    add(r"  \draw[linec, line width=0.35pt] (%.1f,%.2f) -- (%.1f,%.2f);"
        % (x0, terms_bottom, x1, terms_bottom))
    add(r"  \draw[linec, line width=0.25pt] (%.2f,%.2f) -- (%.2f,%.2f);"
        % (x0 + label_w, terms_top, x0 + label_w, terms_bottom))

    season_icons = {"春": "sprout", "夏": "sun", "秋": "leaf", "冬": "snowflake"}
    for r_i, (season_cn, season_en, entries) in enumerate(solar_terms_by_season()):
        row_top = terms_top - r_i * terms_rowh
        row_mid = row_top - terms_rowh / 2.0
        add(r"  \node[anchor=west, font=\bfseries\fontsize{10}{10}\selectfont, text=termgreen] "
            r"at (%.2f,%.2f) {%s};" % (x0 + 1.5, row_mid + 1.4, season_cn))
        add(r"  \node[anchor=west, font=\sffamily\fontsize{5.2}{5.2}\selectfont, text=muted] "
            r"at (%.2f,%.2f) {%s};" % (x0 + 1.5, row_mid - 3.4, season_en))
        add(r"  \begin{scope}[shift={(%.2f,%.2f)}]" % (x0 + label_w - 2.35, row_mid))
        for icon_line in season_icon(season_icons[season_cn]):
            add("    " + icon_line)
        add(r"  \end{scope}")
        for c, (name, date_str, is_key) in enumerate(entries):
            cx = x0 + label_w + (c + 0.5) * colw
            weight = r"\bfseries" if is_key else ""
            add(r"  \node[anchor=center, font=%s\fontsize{7.6}{7.6}\selectfont, text=termgreen] "
                r"at (%.2f,%.2f) {%s};" % (weight, cx, row_mid + 2.1, name))
            add(r"  \node[anchor=center, font=\sffamily\fontsize{5.7}{5.7}\selectfont, text=muted] "
                r"at (%.2f,%.2f) {%s};" % (cx, row_mid - 2.6, date_str))

    add(r"  \draw[linec, line width=0.35pt] (%.1f,21.0) -- (%.1f,21.0);" % (x0, x1))
    add(r"  \node[anchor=base west, font=\sffamily\fontsize{7}{7}\selectfont, text=muted] "
        r"at (%.1f,12.0) {岁序更新 · 四时有序};" % x0)
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (%.1f,12.0) {%d 年历 · 封面};" % (x1, YEAR))
    add(r"\end{tikzpicture}")
    add(r"\newpage")
    return "\n".join(out)


def build_tex(cover_image: Path, month_images: list[Path]) -> str:
    pages = [build_cover_page(cover_image.as_posix())]
    for i, img in enumerate(month_images):
        rel = img.as_posix()
        pages.append(build_page(i + 1, rel, last=(i == len(month_images) - 1)))
    body = "\n\n".join(pages)
    return PREAMBLE + "\n" + body + "\n\n\\end{document}\n"


def compile_pdf(tex_path: Path, pdf_path: Path, build_dir: Path) -> None:
    for _ in range(2):
        cmd = ["xelatex", "-interaction=nonstopmode", "-halt-on-error",
               "-output-directory", str(build_dir), tex_path.name]
        res = subprocess.run(cmd, cwd=tex_path.parent, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if res.returncode != 0:
            print(res.stdout[-4000:], file=sys.stderr)
            raise SystemExit(f"XeLaTeX 编译失败（退出码 {res.returncode}）")
    built_pdf = build_dir / (tex_path.stem + ".pdf")
    if not built_pdf.exists():
        raise SystemExit("未找到编译生成的 PDF")
    pdf_path.write_bytes(built_pdf.read_bytes())


def main() -> None:
    ap = argparse.ArgumentParser(description="生成 2027 年月历（Python + LaTeX）")
    ap.add_argument("--input", default="input", help="图片目录（默认 input）")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（可选，便于复现选图）")
    ap.add_argument("--no-compile", action="store_true", help="只生成 main.tex 与裁切图片，不编译 PDF")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent
    input_dir = (root / args.input).resolve()
    build_dir = root / "build"
    build_dir.mkdir(exist_ok=True)

    cover_image, images = pick_and_crop_images(input_dir, build_dir, 12, args.seed)
    anniversaries = load_anniversaries(input_dir)
    anniv_tex = write_anniversary_tex(input_dir, anniversaries)
    tex_path = root / "main.tex"
    tex_path.write_text(build_tex(cover_image, images), encoding="utf-8")
    print(f"已生成 {tex_path} 与 13 张裁切图片 -> {build_dir / 'images'}")
    if anniv_tex:
        print(f"纪念日数据片段 -> {anniv_tex}（{len(anniversaries)} 条，git 忽略）")
    else:
        print("未找到纪念日配置，main.tex 将不含任何纪念日数据。")

    if not args.no_compile:
        compile_pdf(tex_path, root / "main.pdf", build_dir)
        print(f"已生成 {root / 'main.pdf'}")


if __name__ == "__main__":
    main()
