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
    start_col = (first.weekday() + 1) % 7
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
    add(r"  \fill[paper] (0,0) rectangle (297,210);")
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

    # Weekday header (Sunday first)
    weekdays = ["日", "一", "二", "三", "四", "五", "六"]
    for col, wd in enumerate(weekdays):
        cx = x0 + (col + 0.5) * cellw
        color = "accent" if col in (0, 6) else "labeldark"
        weight = r"\bfseries" if col in (0, 6) else ""
        add(r"  \node[anchor=center, font=\sffamily%s\fontsize{8}{8}\selectfont, text=%s] "
            r"at (%.2f,172.3) {%s};" % (weight, color, cx, wd))

    # Grid horizontal lines
    for r in range(0, 7):
        y = grid_top - r * rowh
        add(r"  \draw[linec, line width=0.35pt] (%.1f,%.2f) -- (%.1f,%.2f);" % (x0, y, x1, y))

    # Dates
    first = dt.date(YEAR, month, 1)
    start_col = (first.weekday() + 1) % 7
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
        elif d in OFF_DAYS or d.weekday() >= 5:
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


def zodiac_goat_emblem(cx: float, cy: float, radius: float = 13.5) -> list[str]:
    """Traditional red paper-cut zodiac sheep roundel centred at (cx, cy).

    Red silhouette uses `accent`; cut-out fills/lines use `paper`, so colours
    and parts (sheep, horn, blossoms, vine, grass) can be tweaked later.
    """
    lines = [
        r"  \begin{scope}[shift={(%.2f,%.2f)}, scale=%.4f]" % (cx, cy, radius / 13.5),
        r"""\draw[accent, line width=1.15pt, line cap=round, line join=round] (-9.00,4.80) .. controls (-9.33,4.72) and (-10.71,4.72) .. (-11.20,4.30) .. controls (-11.69,3.88) and (-12.12,2.79) .. (-12.25,2.00) .. controls (-12.38,1.21) and (-12.27,-0.11) .. (-12.05,-1.00) .. controls (-11.83,-1.89) and (-11.32,-3.00) .. (-10.80,-3.90) .. controls (-10.28,-4.80) and (-9.44,-6.12) .. (-8.60,-7.00) .. controls (-7.76,-7.88) and (-6.28,-9.19) .. (-5.20,-9.80) .. controls (-4.12,-10.41) and (-2.54,-10.93) .. (-1.40,-11.05) .. controls (-0.26,-11.17) and (1.27,-10.88) .. (2.40,-10.60) .. controls (3.52,-10.32) and (5.11,-9.75) .. (6.10,-9.20) .. controls (7.09,-8.64) and (8.28,-7.70) .. (9.00,-6.90) .. controls (9.72,-6.11) and (10.44,-4.80) .. (10.90,-3.90) .. controls (11.37,-3.00) and (11.90,-1.79) .. (12.10,-0.90) .. controls (12.30,-0.02) and (12.38,1.21) .. (12.25,2.00) .. controls (12.12,2.79) and (11.72,3.94) .. (11.25,4.35) .. controls (10.78,4.76) and (9.42,4.69) .. (9.10,4.75);""",
        r"""\fill[accent] (-11.80,4.68) .. controls (-11.72,4.67) and (-11.73,4.02) .. (-11.68,3.81) .. controls (-11.63,3.59) and (-11.50,3.45) .. (-11.49,3.31) .. controls (-11.49,3.17) and (-11.56,3.04) .. (-11.67,2.94) .. controls (-11.77,2.85) and (-12.02,2.68) .. (-12.15,2.70) .. controls (-12.28,2.72) and (-12.46,2.97) .. (-12.52,3.09) .. controls (-12.58,3.22) and (-12.61,3.37) .. (-12.56,3.50) .. controls (-12.51,3.63) and (-12.33,3.71) .. (-12.21,3.90) .. controls (-12.09,4.09) and (-11.88,4.70) .. (-11.80,4.68) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-12.10,2.96) .. controls (-12.11,3.02) and (-12.17,3.27) .. (-12.15,3.39) .. controls (-12.13,3.50) and (-12.00,3.67) .. (-11.97,3.72);""",
        r"""\fill[accent] (-12.36,1.56) .. controls (-12.28,1.58) and (-12.07,0.94) .. (-11.95,0.74) .. controls (-11.82,0.55) and (-11.65,0.46) .. (-11.60,0.32) .. controls (-11.55,0.19) and (-11.57,0.03) .. (-11.63,-0.10) .. controls (-11.70,-0.23) and (-11.87,-0.48) .. (-12.00,-0.50) .. controls (-12.13,-0.52) and (-12.38,-0.35) .. (-12.48,-0.25) .. controls (-12.59,-0.15) and (-12.66,-0.00) .. (-12.66,0.14) .. controls (-12.66,0.28) and (-12.52,0.42) .. (-12.48,0.65) .. controls (-12.43,0.88) and (-12.45,1.55) .. (-12.36,1.56) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-12.05,-0.23) .. controls (-12.08,-0.17) and (-12.22,0.05) .. (-12.24,0.17) .. controls (-12.26,0.29) and (-12.20,0.50) .. (-12.19,0.56);""",
        r"""\fill[accent] (-12.35,-2.61) .. controls (-12.30,-2.54) and (-11.71,-2.87) .. (-11.49,-2.94) .. controls (-11.27,-3.00) and (-11.08,-2.95) .. (-10.95,-3.02) .. controls (-10.83,-3.08) and (-10.74,-3.21) .. (-10.70,-3.35) .. controls (-10.66,-3.49) and (-10.62,-3.79) .. (-10.70,-3.90) .. controls (-10.78,-4.01) and (-11.08,-4.04) .. (-11.23,-4.03) .. controls (-11.37,-4.03) and (-11.52,-3.97) .. (-11.62,-3.87) .. controls (-11.71,-3.76) and (-11.71,-3.56) .. (-11.82,-3.36) .. controls (-11.94,-3.17) and (-12.40,-2.68) .. (-12.35,-2.61) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-10.91,-3.73) .. controls (-10.97,-3.71) and (-11.23,-3.64) .. (-11.33,-3.56) .. controls (-11.42,-3.49) and (-11.52,-3.28) .. (-11.55,-3.24);""",
        r"""\fill[accent] (-8.05,-4.26) .. controls (-7.98,-4.31) and (-8.26,-4.94) .. (-8.30,-5.17) .. controls (-8.35,-5.41) and (-8.28,-5.60) .. (-8.33,-5.73) .. controls (-8.39,-5.87) and (-8.51,-5.98) .. (-8.65,-6.04) .. controls (-8.79,-6.09) and (-9.08,-6.17) .. (-9.20,-6.10) .. controls (-9.32,-6.03) and (-9.37,-5.73) .. (-9.38,-5.58) .. controls (-9.39,-5.43) and (-9.35,-5.27) .. (-9.25,-5.16) .. controls (-9.15,-5.05) and (-8.95,-5.03) .. (-8.76,-4.89) .. controls (-8.57,-4.75) and (-8.12,-4.21) .. (-8.05,-4.26) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-9.05,-5.86) .. controls (-9.03,-5.80) and (-8.98,-5.53) .. (-8.91,-5.42) .. controls (-8.85,-5.31) and (-8.65,-5.19) .. (-8.61,-5.15);""",
        r"""\fill[accent] (11.80,4.68) .. controls (11.88,4.70) and (12.09,4.09) .. (12.21,3.90) .. controls (12.33,3.71) and (12.51,3.63) .. (12.56,3.50) .. controls (12.61,3.37) and (12.58,3.22) .. (12.52,3.09) .. controls (12.46,2.97) and (12.28,2.72) .. (12.15,2.70) .. controls (12.02,2.68) and (11.77,2.85) .. (11.67,2.94) .. controls (11.56,3.04) and (11.49,3.17) .. (11.49,3.31) .. controls (11.50,3.45) and (11.63,3.59) .. (11.68,3.81) .. controls (11.73,4.02) and (11.72,4.67) .. (11.80,4.68) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (12.10,2.96) .. controls (12.08,3.01) and (11.94,3.23) .. (11.92,3.35) .. controls (11.90,3.46) and (11.96,3.67) .. (11.97,3.72);""",
        r"""\fill[accent] (12.36,1.56) .. controls (12.45,1.55) and (12.43,0.88) .. (12.48,0.65) .. controls (12.52,0.42) and (12.66,0.28) .. (12.66,0.14) .. controls (12.66,-0.00) and (12.59,-0.15) .. (12.48,-0.25) .. controls (12.38,-0.35) and (12.13,-0.52) .. (12.00,-0.50) .. controls (11.87,-0.48) and (11.70,-0.23) .. (11.63,-0.10) .. controls (11.57,0.03) and (11.55,0.19) .. (11.60,0.32) .. controls (11.65,0.46) and (11.82,0.55) .. (11.95,0.74) .. controls (12.07,0.94) and (12.28,1.58) .. (12.36,1.56) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (12.05,-0.23) .. controls (12.04,-0.17) and (11.98,0.09) .. (12.00,0.21) .. controls (12.03,0.33) and (12.16,0.51) .. (12.19,0.56);""",
        r"""\fill[accent] (12.35,-2.61) .. controls (12.40,-2.68) and (11.94,-3.17) .. (11.82,-3.36) .. controls (11.71,-3.56) and (11.71,-3.76) .. (11.62,-3.87) .. controls (11.52,-3.97) and (11.37,-4.03) .. (11.23,-4.03) .. controls (11.08,-4.04) and (10.78,-4.01) .. (10.70,-3.90) .. controls (10.62,-3.79) and (10.66,-3.49) .. (10.70,-3.35) .. controls (10.74,-3.21) and (10.83,-3.08) .. (10.95,-3.02) .. controls (11.08,-2.95) and (11.27,-3.00) .. (11.49,-2.94) .. controls (11.71,-2.87) and (12.30,-2.54) .. (12.35,-2.61) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (10.91,-3.73) .. controls (10.95,-3.68) and (11.08,-3.45) .. (11.18,-3.37) .. controls (11.28,-3.30) and (11.50,-3.26) .. (11.55,-3.24);""",
        r"""\fill[accent] (8.05,-4.26) .. controls (8.12,-4.21) and (8.57,-4.75) .. (8.76,-4.89) .. controls (8.95,-5.03) and (9.15,-5.05) .. (9.25,-5.16) .. controls (9.35,-5.27) and (9.39,-5.43) .. (9.38,-5.58) .. controls (9.37,-5.73) and (9.32,-6.03) .. (9.20,-6.10) .. controls (9.08,-6.17) and (8.79,-6.09) .. (8.65,-6.04) .. controls (8.51,-5.98) and (8.39,-5.87) .. (8.33,-5.73) .. controls (8.28,-5.60) and (8.35,-5.41) .. (8.30,-5.17) .. controls (8.26,-4.94) and (7.98,-4.31) .. (8.05,-4.26) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (9.05,-5.86) .. controls (9.00,-5.82) and (8.78,-5.65) .. (8.71,-5.55) .. controls (8.65,-5.44) and (8.62,-5.21) .. (8.61,-5.15);""",
        r"""\fill[accent] (-6.68,-5.49) .. controls (-6.59,-5.52) and (-6.81,-6.36) .. (-6.82,-6.66) .. controls (-6.84,-6.95) and (-6.72,-7.16) .. (-6.76,-7.34) .. controls (-6.81,-7.52) and (-6.93,-7.68) .. (-7.08,-7.78) .. controls (-7.23,-7.89) and (-7.55,-8.06) .. (-7.70,-8.00) .. controls (-7.85,-7.94) and (-7.96,-7.59) .. (-8.00,-7.41) .. controls (-8.03,-7.23) and (-8.01,-7.03) .. (-7.91,-6.88) .. controls (-7.82,-6.72) and (-7.59,-6.64) .. (-7.40,-6.42) .. controls (-7.20,-6.20) and (-6.77,-5.45) .. (-6.68,-5.49) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-7.57,-7.68) .. controls (-7.56,-7.59) and (-7.54,-7.25) .. (-7.49,-7.11) .. controls (-7.43,-6.96) and (-7.22,-6.76) .. (-7.18,-6.70);""",
        r"""\fill[accent] (-5.10,-6.80) .. controls (-5.00,-6.81) and (-4.98,-7.73) .. (-4.91,-8.03) .. controls (-4.84,-8.33) and (-4.67,-8.51) .. (-4.66,-8.70) .. controls (-4.65,-8.90) and (-4.73,-9.10) .. (-4.84,-9.25) .. controls (-4.96,-9.40) and (-5.24,-9.67) .. (-5.40,-9.65) .. controls (-5.56,-9.63) and (-5.78,-9.31) .. (-5.86,-9.14) .. controls (-5.95,-8.97) and (-5.98,-8.76) .. (-5.93,-8.57) .. controls (-5.88,-8.38) and (-5.68,-8.24) .. (-5.54,-7.96) .. controls (-5.41,-7.68) and (-5.20,-6.79) .. (-5.10,-6.80) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-5.36,-9.28) .. controls (-5.37,-9.19) and (-5.46,-8.84) .. (-5.44,-8.68) .. controls (-5.42,-8.51) and (-5.27,-8.25) .. (-5.25,-8.18);""",
        r"""\fill[accent] (-3.20,-7.70) .. controls (-3.10,-7.69) and (-2.89,-8.58) .. (-2.76,-8.86) .. controls (-2.62,-9.14) and (-2.42,-9.28) .. (-2.37,-9.47) .. controls (-2.32,-9.66) and (-2.35,-9.87) .. (-2.44,-10.04) .. controls (-2.52,-10.21) and (-2.74,-10.53) .. (-2.90,-10.55) .. controls (-3.06,-10.57) and (-3.34,-10.30) .. (-3.46,-10.15) .. controls (-3.57,-10.00) and (-3.65,-9.80) .. (-3.64,-9.60) .. controls (-3.63,-9.41) and (-3.46,-9.23) .. (-3.39,-8.93) .. controls (-3.32,-8.63) and (-3.30,-7.71) .. (-3.20,-7.70) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-2.94,-10.18) .. controls (-2.97,-10.10) and (-3.12,-9.77) .. (-3.14,-9.61) .. controls (-3.16,-9.44) and (-3.07,-9.16) .. (-3.05,-9.08);""",
        r"""\fill[accent] (-0.10,-8.08) .. controls (0.00,-8.09) and (0.09,-9.00) .. (0.18,-9.30) .. controls (0.27,-9.59) and (0.45,-9.76) .. (0.48,-9.96) .. controls (0.50,-10.15) and (0.43,-10.35) .. (0.33,-10.51) .. controls (0.22,-10.67) and (-0.04,-10.96) .. (-0.20,-10.95) .. controls (-0.36,-10.94) and (-0.60,-10.64) .. (-0.70,-10.47) .. controls (-0.79,-10.31) and (-0.84,-10.10) .. (-0.80,-9.91) .. controls (-0.77,-9.72) and (-0.57,-9.56) .. (-0.46,-9.27) .. controls (-0.35,-8.99) and (-0.20,-8.08) .. (-0.10,-8.08) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-0.19,-10.58) .. controls (-0.21,-10.49) and (-0.31,-10.15) .. (-0.31,-9.98) .. controls (-0.30,-9.82) and (-0.17,-9.55) .. (-0.15,-9.47);""",
        r"""\fill[accent] (2.40,-7.63) .. controls (2.50,-7.61) and (2.78,-8.48) .. (2.93,-8.75) .. controls (3.08,-9.03) and (3.29,-9.15) .. (3.35,-9.34) .. controls (3.42,-9.52) and (3.40,-9.73) .. (3.32,-9.91) .. controls (3.25,-10.09) and (3.06,-10.42) .. (2.90,-10.45) .. controls (2.74,-10.48) and (2.44,-10.23) .. (2.32,-10.09) .. controls (2.19,-9.95) and (2.10,-9.75) .. (2.09,-9.56) .. controls (2.09,-9.37) and (2.25,-9.17) .. (2.30,-8.87) .. controls (2.34,-8.56) and (2.30,-7.64) .. (2.40,-7.63) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (2.84,-10.09) .. controls (2.80,-10.00) and (2.62,-9.69) .. (2.59,-9.53) .. controls (2.57,-9.36) and (2.64,-9.07) .. (2.64,-8.99);""",
        r"""\fill[accent] (4.97,-7.23) .. controls (5.06,-7.19) and (5.53,-7.84) .. (5.73,-8.02) .. controls (5.93,-8.20) and (6.16,-8.25) .. (6.26,-8.38) .. controls (6.37,-8.52) and (6.40,-8.70) .. (6.39,-8.87) .. controls (6.37,-9.04) and (6.28,-9.38) .. (6.15,-9.45) .. controls (6.02,-9.52) and (5.69,-9.40) .. (5.54,-9.32) .. controls (5.39,-9.24) and (5.26,-9.11) .. (5.20,-8.94) .. controls (5.15,-8.78) and (5.24,-8.57) .. (5.20,-8.30) .. controls (5.16,-8.03) and (4.89,-7.28) .. (4.97,-7.23) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (6.00,-9.16) .. controls (5.94,-9.10) and (5.71,-8.90) .. (5.64,-8.77) .. controls (5.57,-8.64) and (5.56,-8.38) .. (5.54,-8.31);""",
        r"""\fill[accent] (7.24,-5.35) .. controls (7.31,-5.30) and (7.82,-5.91) .. (8.03,-6.08) .. controls (8.24,-6.24) and (8.46,-6.27) .. (8.58,-6.40) .. controls (8.69,-6.52) and (8.74,-6.70) .. (8.73,-6.87) .. controls (8.73,-7.04) and (8.67,-7.37) .. (8.55,-7.45) .. controls (8.43,-7.53) and (8.10,-7.43) .. (7.95,-7.36) .. controls (7.79,-7.29) and (7.66,-7.17) .. (7.59,-7.01) .. controls (7.53,-6.86) and (7.60,-6.65) .. (7.54,-6.38) .. controls (7.48,-6.12) and (7.16,-5.40) .. (7.24,-5.35) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (8.38,-7.18) .. controls (8.32,-7.12) and (8.08,-6.93) .. (8.00,-6.81) .. controls (7.92,-6.69) and (7.89,-6.43) .. (7.87,-6.36);""",
        r"""\draw[accent, line width=0.88pt, line cap=round, line join=round] (-9.71,-6.01) .. controls (-9.69,-6.02) and (-9.64,-6.02) .. (-9.61,-6.02) .. controls (-9.58,-6.03) and (-9.55,-6.02) .. (-9.52,-6.02) .. controls (-9.49,-6.02) and (-9.46,-6.01) .. (-9.43,-6.00) .. controls (-9.41,-5.99) and (-9.37,-5.98) .. (-9.35,-5.97) .. controls (-9.33,-5.96) and (-9.30,-5.94) .. (-9.28,-5.93) .. controls (-9.26,-5.91) and (-9.23,-5.89) .. (-9.21,-5.87) .. controls (-9.20,-5.86) and (-9.18,-5.83) .. (-9.16,-5.81) .. controls (-9.15,-5.79) and (-9.13,-5.77) .. (-9.12,-5.75) .. controls (-9.11,-5.73) and (-9.10,-5.70) .. (-9.09,-5.68) .. controls (-9.09,-5.65) and (-9.08,-5.63) .. (-9.08,-5.60) .. controls (-9.07,-5.58) and (-9.07,-5.55) .. (-9.07,-5.53) .. controls (-9.07,-5.51) and (-9.08,-5.48) .. (-9.08,-5.46) .. controls (-9.08,-5.44) and (-9.09,-5.42) .. (-9.10,-5.40) .. controls (-9.10,-5.38) and (-9.12,-5.36) .. (-9.13,-5.34) .. controls (-9.13,-5.33) and (-9.15,-5.31) .. (-9.16,-5.29) .. controls (-9.17,-5.28) and (-9.19,-5.26) .. (-9.20,-5.25) .. controls (-9.21,-5.24) and (-9.23,-5.22) .. (-9.25,-5.21) .. controls (-9.26,-5.21) and (-9.28,-5.20) .. (-9.30,-5.19) .. controls (-9.31,-5.18) and (-9.33,-5.18) .. (-9.35,-5.17) .. controls (-9.36,-5.17) and (-9.38,-5.17) .. (-9.40,-5.17) .. controls (-9.41,-5.17) and (-9.43,-5.17) .. (-9.45,-5.17) .. controls (-9.46,-5.17) and (-9.48,-5.18) .. (-9.49,-5.18) .. controls (-9.50,-5.18) and (-9.52,-5.19) .. (-9.53,-5.20) .. controls (-9.54,-5.20) and (-9.56,-5.21) .. (-9.57,-5.22) .. controls (-9.58,-5.23) and (-9.59,-5.24) .. (-9.60,-5.25) .. controls (-9.60,-5.25) and (-9.61,-5.27) .. (-9.62,-5.28) .. controls (-9.62,-5.29) and (-9.63,-5.30) .. (-9.63,-5.31) .. controls (-9.64,-5.32) and (-9.64,-5.33) .. (-9.64,-5.34) .. controls (-9.64,-5.35) and (-9.64,-5.36) .. (-9.64,-5.37) .. controls (-9.64,-5.38) and (-9.64,-5.39) .. (-9.64,-5.40) .. controls (-9.64,-5.41) and (-9.64,-5.42) .. (-9.63,-5.42) .. controls (-9.63,-5.43) and (-9.62,-5.44) .. (-9.62,-5.45);""",
        r"""\draw[accent, line width=0.88pt, line cap=round, line join=round] (9.81,-5.96) .. controls (9.79,-5.97) and (9.74,-5.97) .. (9.71,-5.97) .. controls (9.68,-5.98) and (9.65,-5.97) .. (9.62,-5.97) .. controls (9.59,-5.97) and (9.56,-5.96) .. (9.53,-5.95) .. controls (9.51,-5.94) and (9.47,-5.93) .. (9.45,-5.92) .. controls (9.43,-5.91) and (9.40,-5.89) .. (9.38,-5.88) .. controls (9.36,-5.86) and (9.33,-5.84) .. (9.31,-5.82) .. controls (9.30,-5.81) and (9.28,-5.78) .. (9.26,-5.76) .. controls (9.25,-5.74) and (9.23,-5.72) .. (9.22,-5.70) .. controls (9.21,-5.68) and (9.20,-5.65) .. (9.19,-5.63) .. controls (9.19,-5.60) and (9.18,-5.58) .. (9.18,-5.55) .. controls (9.17,-5.53) and (9.17,-5.50) .. (9.17,-5.48) .. controls (9.17,-5.46) and (9.18,-5.43) .. (9.18,-5.41) .. controls (9.18,-5.39) and (9.19,-5.37) .. (9.20,-5.35) .. controls (9.20,-5.33) and (9.22,-5.31) .. (9.23,-5.29) .. controls (9.23,-5.28) and (9.25,-5.26) .. (9.26,-5.24) .. controls (9.27,-5.23) and (9.29,-5.21) .. (9.30,-5.20) .. controls (9.31,-5.19) and (9.33,-5.17) .. (9.35,-5.16) .. controls (9.36,-5.16) and (9.38,-5.15) .. (9.40,-5.14) .. controls (9.41,-5.13) and (9.43,-5.13) .. (9.45,-5.12) .. controls (9.46,-5.12) and (9.48,-5.12) .. (9.50,-5.12) .. controls (9.51,-5.12) and (9.53,-5.12) .. (9.55,-5.12) .. controls (9.56,-5.12) and (9.58,-5.13) .. (9.59,-5.13) .. controls (9.60,-5.13) and (9.62,-5.14) .. (9.63,-5.15) .. controls (9.64,-5.15) and (9.66,-5.16) .. (9.67,-5.17) .. controls (9.68,-5.18) and (9.69,-5.19) .. (9.70,-5.20) .. controls (9.70,-5.20) and (9.71,-5.22) .. (9.72,-5.23) .. controls (9.72,-5.24) and (9.73,-5.25) .. (9.73,-5.26) .. controls (9.74,-5.27) and (9.74,-5.28) .. (9.74,-5.29) .. controls (9.74,-5.30) and (9.74,-5.31) .. (9.74,-5.32) .. controls (9.74,-5.33) and (9.74,-5.34) .. (9.74,-5.35) .. controls (9.74,-5.36) and (9.74,-5.37) .. (9.73,-5.37) .. controls (9.73,-5.38) and (9.72,-5.39) .. (9.72,-5.40);""",
        r"""\draw[accent, line width=1.08pt, line cap=round, line join=round] (-5.60,7.50) .. controls (-5.40,7.70) and (-4.76,8.51) .. (-4.30,8.85) .. controls (-3.83,9.19) and (-3.10,9.55) .. (-2.50,9.75) .. controls (-1.90,9.95) and (-0.93,10.13) .. (-0.30,10.15) .. controls (0.33,10.17) and (1.15,10.03) .. (1.70,9.85) .. controls (2.25,9.67) and (2.83,9.31) .. (3.40,8.95) .. controls (3.97,8.59) and (5.18,7.67) .. (5.50,7.45);""",
        r"""\fill[accent] (-5.70,11.24) .. controls (-5.61,11.30) and (-5.01,10.64) .. (-4.76,10.47) .. controls (-4.51,10.29) and (-4.26,10.27) .. (-4.13,10.14) .. controls (-3.99,10.01) and (-3.93,9.81) .. (-3.92,9.62) .. controls (-3.92,9.43) and (-3.96,9.05) .. (-4.10,8.95) .. controls (-4.24,8.85) and (-4.61,8.94) .. (-4.79,9.01) .. controls (-4.96,9.08) and (-5.13,9.21) .. (-5.21,9.38) .. controls (-5.29,9.55) and (-5.22,9.79) .. (-5.30,10.09) .. controls (-5.38,10.38) and (-5.79,11.18) .. (-5.70,11.24) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-4.31,9.24) .. controls (-4.37,9.30) and (-4.66,9.50) .. (-4.76,9.63) .. controls (-4.85,9.77) and (-4.90,10.06) .. (-4.93,10.13);""",
        r"""\fill[accent] (-0.47,12.37) .. controls (-0.38,12.33) and (-0.62,11.54) .. (-0.64,11.26) .. controls (-0.66,10.99) and (-0.56,10.78) .. (-0.60,10.61) .. controls (-0.65,10.44) and (-0.78,10.30) .. (-0.93,10.21) .. controls (-1.08,10.12) and (-1.41,9.98) .. (-1.55,10.05) .. controls (-1.69,10.12) and (-1.80,10.46) .. (-1.83,10.63) .. controls (-1.86,10.80) and (-1.83,10.99) .. (-1.73,11.13) .. controls (-1.63,11.28) and (-1.40,11.33) .. (-1.20,11.53) .. controls (-1.00,11.72) and (-0.56,12.41) .. (-0.47,12.37) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-1.41,10.35) .. controls (-1.40,10.43) and (-1.37,10.75) .. (-1.31,10.89) .. controls (-1.25,11.02) and (-1.04,11.19) .. (-0.99,11.25);""",
        r"""\fill[accent] (-0.30,12.40) .. controls (-0.21,12.44) and (0.22,11.77) .. (0.41,11.58) .. controls (0.61,11.39) and (0.83,11.34) .. (0.92,11.20) .. controls (1.02,11.06) and (1.04,10.88) .. (1.02,10.71) .. controls (0.99,10.55) and (0.89,10.21) .. (0.75,10.15) .. controls (0.61,10.09) and (0.29,10.22) .. (0.15,10.31) .. controls (0.00,10.39) and (-0.12,10.53) .. (-0.17,10.69) .. controls (-0.21,10.86) and (-0.11,11.06) .. (-0.13,11.33) .. controls (-0.15,11.60) and (-0.38,12.36) .. (-0.30,12.40) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (0.61,10.44) .. controls (0.56,10.50) and (0.34,10.72) .. (0.28,10.85) .. controls (0.22,10.98) and (0.22,11.24) .. (0.21,11.31);""",
        r"""\fill[accent] (4.36,11.66) .. controls (4.44,11.60) and (4.06,10.85) .. (3.98,10.58) .. controls (3.91,10.30) and (3.97,10.07) .. (3.89,9.91) .. controls (3.82,9.75) and (3.66,9.63) .. (3.50,9.56) .. controls (3.33,9.50) and (2.98,9.41) .. (2.85,9.50) .. controls (2.72,9.59) and (2.68,9.95) .. (2.69,10.13) .. controls (2.69,10.31) and (2.75,10.49) .. (2.88,10.62) .. controls (3.00,10.75) and (3.24,10.77) .. (3.47,10.93) .. controls (3.71,11.10) and (4.28,11.71) .. (4.36,11.66) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (3.05,9.78) .. controls (3.08,9.86) and (3.16,10.18) .. (3.25,10.30) .. controls (3.33,10.43) and (3.57,10.57) .. (3.63,10.61);""",
        r"""\draw[accent, line width=0.84pt, line cap=round, line join=round] (-2.50,9.42) .. controls (-2.50,9.41) and (-2.49,9.37) .. (-2.48,9.34) .. controls (-2.47,9.32) and (-2.46,9.29) .. (-2.45,9.27) .. controls (-2.44,9.25) and (-2.43,9.23) .. (-2.41,9.21) .. controls (-2.40,9.19) and (-2.38,9.17) .. (-2.36,9.16) .. controls (-2.35,9.14) and (-2.33,9.12) .. (-2.31,9.11) .. controls (-2.29,9.10) and (-2.27,9.08) .. (-2.25,9.08) .. controls (-2.23,9.07) and (-2.21,9.06) .. (-2.19,9.05) .. controls (-2.17,9.05) and (-2.14,9.04) .. (-2.12,9.04) .. controls (-2.10,9.04) and (-2.08,9.04) .. (-2.06,9.04) .. controls (-2.04,9.04) and (-2.02,9.04) .. (-2.00,9.04) .. controls (-1.98,9.05) and (-1.96,9.06) .. (-1.94,9.06) .. controls (-1.93,9.07) and (-1.91,9.08) .. (-1.89,9.09) .. controls (-1.88,9.10) and (-1.86,9.11) .. (-1.85,9.12) .. controls (-1.83,9.13) and (-1.82,9.15) .. (-1.81,9.16) .. controls (-1.80,9.17) and (-1.79,9.19) .. (-1.78,9.20) .. controls (-1.77,9.21) and (-1.76,9.23) .. (-1.76,9.24) .. controls (-1.75,9.26) and (-1.75,9.28) .. (-1.74,9.29) .. controls (-1.74,9.30) and (-1.74,9.32) .. (-1.74,9.34) .. controls (-1.74,9.35) and (-1.74,9.37) .. (-1.74,9.38) .. controls (-1.74,9.39) and (-1.75,9.41) .. (-1.75,9.42) .. controls (-1.75,9.43) and (-1.76,9.45) .. (-1.77,9.46) .. controls (-1.77,9.47) and (-1.78,9.48) .. (-1.79,9.49) .. controls (-1.79,9.50) and (-1.80,9.51) .. (-1.81,9.52) .. controls (-1.82,9.52) and (-1.83,9.53) .. (-1.84,9.54) .. controls (-1.85,9.54) and (-1.86,9.55) .. (-1.87,9.55) .. controls (-1.88,9.56) and (-1.89,9.56) .. (-1.90,9.56) .. controls (-1.91,9.56) and (-1.92,9.56) .. (-1.93,9.56) .. controls (-1.93,9.56) and (-1.95,9.56) .. (-1.95,9.56) .. controls (-1.96,9.56) and (-1.97,9.56) .. (-1.98,9.56) .. controls (-1.99,9.55) and (-1.99,9.55) .. (-2.00,9.54) .. controls (-2.01,9.54) and (-2.01,9.54) .. (-2.02,9.53) .. controls (-2.02,9.53) and (-2.03,9.52) .. (-2.03,9.52);""",
        r"""\draw[accent, line width=0.84pt, line cap=round, line join=round] (1.64,9.44) .. controls (1.64,9.43) and (1.64,9.38) .. (1.64,9.36) .. controls (1.63,9.34) and (1.63,9.31) .. (1.62,9.28) .. controls (1.61,9.26) and (1.60,9.23) .. (1.59,9.21) .. controls (1.58,9.20) and (1.57,9.17) .. (1.55,9.15) .. controls (1.54,9.14) and (1.52,9.11) .. (1.51,9.10) .. controls (1.49,9.08) and (1.47,9.07) .. (1.46,9.05) .. controls (1.44,9.04) and (1.42,9.03) .. (1.40,9.02) .. controls (1.38,9.01) and (1.36,9.00) .. (1.34,9.00) .. controls (1.32,8.99) and (1.29,8.99) .. (1.28,8.98) .. controls (1.26,8.98) and (1.23,8.98) .. (1.22,8.98) .. controls (1.20,8.98) and (1.17,8.98) .. (1.16,8.99) .. controls (1.14,8.99) and (1.12,9.00) .. (1.10,9.00) .. controls (1.09,9.01) and (1.07,9.02) .. (1.05,9.03) .. controls (1.04,9.04) and (1.02,9.05) .. (1.01,9.06) .. controls (1.00,9.07) and (0.98,9.08) .. (0.97,9.09) .. controls (0.96,9.11) and (0.95,9.12) .. (0.94,9.13) .. controls (0.93,9.15) and (0.93,9.16) .. (0.92,9.18) .. controls (0.92,9.19) and (0.91,9.21) .. (0.91,9.22) .. controls (0.90,9.23) and (0.90,9.25) .. (0.90,9.26) .. controls (0.90,9.28) and (0.90,9.29) .. (0.90,9.31) .. controls (0.91,9.32) and (0.91,9.33) .. (0.91,9.35) .. controls (0.92,9.36) and (0.92,9.37) .. (0.93,9.38) .. controls (0.93,9.39) and (0.94,9.40) .. (0.95,9.41) .. controls (0.95,9.42) and (0.96,9.43) .. (0.97,9.44) .. controls (0.98,9.44) and (0.99,9.45) .. (1.00,9.46) .. controls (1.00,9.46) and (1.02,9.47) .. (1.02,9.47) .. controls (1.03,9.47) and (1.04,9.48) .. (1.05,9.48) .. controls (1.06,9.48) and (1.07,9.48) .. (1.08,9.48) .. controls (1.09,9.48) and (1.10,9.48) .. (1.11,9.48) .. controls (1.11,9.48) and (1.12,9.48) .. (1.13,9.47) .. controls (1.13,9.47) and (1.14,9.47) .. (1.15,9.46) .. controls (1.15,9.46) and (1.16,9.45) .. (1.16,9.45);""",
        r"""\fill[accent] (-6.14,6.13) circle (1.13);""",
        r"""\fill[accent] (-6.72,6.98) circle (1.13);""",
        r"""\fill[accent] (-7.73,7.16) circle (1.13);""",
        r"""\fill[accent] (-8.58,6.58) circle (1.13);""",
        r"""\fill[accent] (-8.76,5.57) circle (1.13);""",
        r"""\fill[accent] (-8.18,4.72) circle (1.13);""",
        r"""\fill[accent] (-7.17,4.54) circle (1.13);""",
        r"""\fill[accent] (-6.32,5.12) circle (1.13);""",
        r"""\fill[accent] (-7.45,5.85) circle (1.44);""",
        r"""\draw[paper, line width=0.72pt] (-7.45,5.85) circle (1.20);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-5.90,6.18) .. controls (-5.86,6.21) and (-5.75,6.38) .. (-5.65,6.40) .. controls (-5.56,6.42) and (-5.30,6.33) .. (-5.24,6.32);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-6.59,7.18) .. controls (-6.58,7.23) and (-6.63,7.43) .. (-6.57,7.51) .. controls (-6.52,7.60) and (-6.27,7.71) .. (-6.22,7.74);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-7.78,7.40) .. controls (-7.81,7.44) and (-7.98,7.55) .. (-8.00,7.65) .. controls (-8.02,7.74) and (-7.93,8.00) .. (-7.92,8.06);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-8.78,6.71) .. controls (-8.83,6.72) and (-9.03,6.67) .. (-9.11,6.73) .. controls (-9.20,6.78) and (-9.31,7.03) .. (-9.34,7.08);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-9.00,5.52) .. controls (-9.04,5.49) and (-9.15,5.32) .. (-9.25,5.30) .. controls (-9.34,5.28) and (-9.60,5.37) .. (-9.66,5.38);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-8.31,4.52) .. controls (-8.32,4.47) and (-8.27,4.27) .. (-8.33,4.19) .. controls (-8.38,4.10) and (-8.63,3.99) .. (-8.68,3.96);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-7.12,4.30) .. controls (-7.09,4.26) and (-6.92,4.15) .. (-6.90,4.05) .. controls (-6.88,3.96) and (-6.97,3.70) .. (-6.98,3.64);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-6.12,4.99) .. controls (-6.07,4.98) and (-5.87,5.03) .. (-5.79,4.97) .. controls (-5.70,4.92) and (-5.59,4.67) .. (-5.56,4.62);""",
        r"""\fill[paper] (-7.45,5.85) circle (0.65);""",
        r"""\fill[accent] (-7.45,5.85) circle (0.29);""",
        r"""\fill[accent] (-7.17,6.16) circle (0.11);""",
        r"""\fill[accent] (-7.66,6.21) circle (0.11);""",
        r"""\fill[accent] (-7.86,5.76) circle (0.11);""",
        r"""\fill[accent] (-7.49,5.43) circle (0.11);""",
        r"""\fill[accent] (-7.07,5.68) circle (0.11);""",
        r"""\fill[accent] (-9.49,9.89) .. controls (-9.38,9.93) and (-8.95,9.21) .. (-8.75,9.00) .. controls (-8.55,8.79) and (-8.30,8.73) .. (-8.20,8.58) .. controls (-8.10,8.43) and (-8.09,8.23) .. (-8.14,8.05) .. controls (-8.19,7.87) and (-8.34,7.52) .. (-8.50,7.45) .. controls (-8.66,7.38) and (-9.02,7.53) .. (-9.18,7.63) .. controls (-9.34,7.73) and (-9.46,7.88) .. (-9.50,8.05) .. controls (-9.53,8.23) and (-9.40,8.45) .. (-9.40,8.74) .. controls (-9.40,9.03) and (-9.59,9.85) .. (-9.49,9.89) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-8.63,7.77) .. controls (-8.68,7.83) and (-8.92,8.07) .. (-8.97,8.21) .. controls (-9.03,8.35) and (-9.00,8.64) .. (-9.01,8.71);""",
        r"""\fill[accent] (-12.38,5.61) .. controls (-12.36,5.72) and (-11.42,5.65) .. (-11.10,5.70) .. controls (-10.78,5.74) and (-10.58,5.91) .. (-10.38,5.90) .. controls (-10.18,5.89) and (-9.98,5.79) .. (-9.84,5.65) .. controls (-9.70,5.50) and (-9.46,5.17) .. (-9.50,5.00) .. controls (-9.54,4.83) and (-9.89,4.62) .. (-10.08,4.55) .. controls (-10.26,4.48) and (-10.48,4.46) .. (-10.67,4.53) .. controls (-10.85,4.61) and (-10.97,4.84) .. (-11.25,5.01) .. controls (-11.52,5.18) and (-12.40,5.50) .. (-12.38,5.61) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-9.87,5.08) .. controls (-9.97,5.08) and (-10.33,5.02) .. (-10.50,5.05) .. controls (-10.67,5.09) and (-10.91,5.28) .. (-10.99,5.32);""",
        r"""\fill[accent] (-4.62,10.55) .. controls (-4.52,10.50) and (-4.84,9.61) .. (-4.89,9.30) .. controls (-4.93,8.98) and (-4.83,8.73) .. (-4.89,8.54) .. controls (-4.95,8.36) and (-5.11,8.20) .. (-5.28,8.10) .. controls (-5.46,8.01) and (-5.84,7.87) .. (-6.00,7.95) .. controls (-6.16,8.03) and (-6.25,8.43) .. (-6.27,8.63) .. controls (-6.29,8.83) and (-6.25,9.04) .. (-6.13,9.20) .. controls (-6.01,9.36) and (-5.75,9.41) .. (-5.51,9.62) .. controls (-5.27,9.84) and (-4.72,10.60) .. (-4.62,10.55) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-5.82,8.29) .. controls (-5.80,8.38) and (-5.75,8.74) .. (-5.67,8.89) .. controls (-5.59,9.05) and (-5.34,9.23) .. (-5.29,9.29);""",
        r"""\fill[accent] (8.66,6.34) circle (1.06);""",
        r"""\fill[accent] (7.92,6.95) circle (1.06);""",
        r"""\fill[accent] (6.96,6.86) circle (1.06);""",
        r"""\fill[accent] (6.35,6.12) circle (1.06);""",
        r"""\fill[accent] (6.44,5.16) circle (1.06);""",
        r"""\fill[accent] (7.18,4.55) circle (1.06);""",
        r"""\fill[accent] (8.14,4.64) circle (1.06);""",
        r"""\fill[accent] (8.75,5.38) circle (1.06);""",
        r"""\fill[accent] (7.55,5.75) circle (1.35);""",
        r"""\draw[paper, line width=0.72pt] (7.55,5.75) circle (1.12);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (8.86,6.45) .. controls (8.89,6.49) and (8.94,6.67) .. (9.03,6.71) .. controls (9.11,6.76) and (9.36,6.74) .. (9.42,6.74);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (7.98,7.17) .. controls (7.97,7.22) and (7.88,7.38) .. (7.91,7.47) .. controls (7.94,7.56) and (8.13,7.73) .. (8.17,7.77);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (6.85,7.06) .. controls (6.81,7.09) and (6.63,7.14) .. (6.59,7.23) .. controls (6.54,7.31) and (6.56,7.56) .. (6.56,7.62);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (6.13,6.18) .. controls (6.08,6.17) and (5.92,6.08) .. (5.83,6.11) .. controls (5.74,6.14) and (5.57,6.33) .. (5.53,6.37);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (6.24,5.05) .. controls (6.21,5.01) and (6.16,4.83) .. (6.07,4.79) .. controls (5.99,4.74) and (5.74,4.76) .. (5.68,4.76);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (7.12,4.33) .. controls (7.13,4.28) and (7.22,4.12) .. (7.19,4.03) .. controls (7.16,3.94) and (6.97,3.77) .. (6.93,3.73);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (8.25,4.44) .. controls (8.29,4.41) and (8.47,4.36) .. (8.51,4.27) .. controls (8.56,4.19) and (8.54,3.94) .. (8.54,3.88);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (8.97,5.32) .. controls (9.02,5.33) and (9.18,5.42) .. (9.27,5.39) .. controls (9.36,5.36) and (9.53,5.17) .. (9.57,5.13);""",
        r"""\fill[paper] (7.55,5.75) circle (0.61);""",
        r"""\fill[accent] (7.55,5.75) circle (0.27);""",
        r"""\fill[accent] (7.72,6.10) circle (0.10);""",
        r"""\fill[accent] (7.27,6.02) circle (0.10);""",
        r"""\fill[accent] (7.20,5.57) circle (0.10);""",
        r"""\fill[accent] (7.62,5.36) circle (0.10);""",
        r"""\fill[accent] (7.94,5.70) circle (0.10);""",
        r"""\fill[accent] (9.57,10.06) .. controls (9.67,10.02) and (9.47,9.18) .. (9.46,8.88) .. controls (9.46,8.58) and (9.60,8.36) .. (9.56,8.18) .. controls (9.52,8.00) and (9.39,7.84) .. (9.23,7.74) .. controls (9.07,7.64) and (8.71,7.48) .. (8.55,7.55) .. controls (8.39,7.62) and (8.24,7.98) .. (8.19,8.16) .. controls (8.15,8.34) and (8.16,8.55) .. (8.26,8.70) .. controls (8.36,8.86) and (8.61,8.93) .. (8.82,9.14) .. controls (9.02,9.36) and (9.46,10.11) .. (9.57,10.06) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (8.68,7.87) .. controls (8.69,7.96) and (8.69,8.31) .. (8.75,8.45) .. controls (8.81,8.60) and (9.03,8.79) .. (9.07,8.85);""",
        r"""\fill[accent] (12.40,5.50) .. controls (12.43,5.39) and (11.56,5.08) .. (11.30,4.91) .. controls (11.04,4.75) and (10.92,4.52) .. (10.74,4.45) .. controls (10.56,4.38) and (10.34,4.39) .. (10.16,4.46) .. controls (9.98,4.53) and (9.64,4.73) .. (9.60,4.90) .. controls (9.56,5.07) and (9.80,5.39) .. (9.93,5.53) .. controls (10.07,5.67) and (10.26,5.77) .. (10.45,5.78) .. controls (10.65,5.78) and (10.85,5.62) .. (11.16,5.58) .. controls (11.47,5.53) and (12.38,5.60) .. (12.40,5.50) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (9.96,4.98) .. controls (10.04,5.02) and (10.35,5.21) .. (10.51,5.25) .. controls (10.67,5.28) and (10.97,5.21) .. (11.05,5.21);""",
        r"""\fill[accent] (4.60,10.43) .. controls (4.70,10.48) and (5.24,9.74) .. (5.47,9.53) .. controls (5.70,9.32) and (5.95,9.27) .. (6.07,9.12) .. controls (6.19,8.96) and (6.23,8.75) .. (6.22,8.56) .. controls (6.20,8.37) and (6.10,7.98) .. (5.95,7.90) .. controls (5.80,7.82) and (5.43,7.96) .. (5.25,8.05) .. controls (5.08,8.14) and (4.93,8.30) .. (4.87,8.48) .. controls (4.81,8.66) and (4.91,8.90) .. (4.87,9.21) .. controls (4.83,9.52) and (4.51,10.38) .. (4.60,10.43) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (5.78,8.23) .. controls (5.71,8.29) and (5.44,8.53) .. (5.37,8.68) .. controls (5.29,8.83) and (5.27,9.13) .. (5.26,9.21);""",
        r"""\fill[accent] (-6.39,-5.97) circle (0.70);""",
        r"""\fill[accent] (-6.74,-5.05) circle (0.70);""",
        r"""\fill[accent] (-7.73,-5.10) circle (0.70);""",
        r"""\fill[accent] (-7.98,-6.05) circle (0.70);""",
        r"""\fill[accent] (-7.16,-6.59) circle (0.70);""",
        r"""\fill[accent] (-7.20,-5.75) circle (0.90);""",
        r"""\draw[paper, line width=0.72pt] (-7.20,-5.75) circle (0.75);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-6.24,-6.01) .. controls (-6.21,-6.00) and (-6.10,-5.94) .. (-6.04,-5.95) .. controls (-5.98,-5.97) and (-5.87,-6.09) .. (-5.84,-6.11);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-6.66,-4.92) .. controls (-6.66,-4.89) and (-6.69,-4.76) .. (-6.65,-4.71) .. controls (-6.62,-4.66) and (-6.46,-4.59) .. (-6.43,-4.57);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-7.82,-4.98) .. controls (-7.85,-4.97) and (-7.98,-4.96) .. (-8.02,-4.91) .. controls (-8.06,-4.86) and (-8.08,-4.69) .. (-8.09,-4.65);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-8.12,-6.10) .. controls (-8.14,-6.13) and (-8.20,-6.24) .. (-8.25,-6.27) .. controls (-8.31,-6.29) and (-8.48,-6.26) .. (-8.52,-6.26);""",
        r"""\draw[paper, line width=0.65pt, line cap=round, line join=round] (-7.15,-6.74) .. controls (-7.13,-6.76) and (-7.04,-6.85) .. (-7.03,-6.91) .. controls (-7.03,-6.98) and (-7.11,-7.12) .. (-7.13,-7.16);""",
        r"""\fill[paper] (-7.20,-5.75) circle (0.41);""",
        r"""\fill[accent] (-7.20,-5.75) circle (0.18);""",
        r"""\fill[accent] (-6.95,-5.66) circle (0.07);""",
        r"""\fill[accent] (-7.21,-5.49) circle (0.07);""",
        r"""\fill[accent] (-7.45,-5.68) circle (0.07);""",
        r"""\fill[accent] (-7.34,-5.97) circle (0.07);""",
        r"""\fill[accent] (-7.03,-5.95) circle (0.07);""",
        r"""\fill[accent] (-10.96,-5.42) .. controls (-10.99,-5.34) and (-10.31,-4.97) .. (-10.11,-4.80) .. controls (-9.91,-4.63) and (-9.84,-4.43) .. (-9.70,-4.35) .. controls (-9.56,-4.27) and (-9.38,-4.26) .. (-9.22,-4.30) .. controls (-9.06,-4.34) and (-8.75,-4.46) .. (-8.70,-4.60) .. controls (-8.65,-4.74) and (-8.81,-5.03) .. (-8.90,-5.17) .. controls (-9.00,-5.30) and (-9.14,-5.41) .. (-9.30,-5.44) .. controls (-9.46,-5.47) and (-9.65,-5.35) .. (-9.91,-5.35) .. controls (-10.17,-5.35) and (-10.93,-5.51) .. (-10.96,-5.42) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-8.99,-4.71) .. controls (-9.05,-4.75) and (-9.28,-4.95) .. (-9.41,-5.00) .. controls (-9.54,-5.04) and (-9.80,-5.02) .. (-9.87,-5.02);""",
        r"""\fill[accent] (-3.73,-6.73) .. controls (-3.75,-6.81) and (-4.47,-6.73) .. (-4.71,-6.75) .. controls (-4.95,-6.77) and (-5.12,-6.89) .. (-5.27,-6.88) .. controls (-5.42,-6.86) and (-5.57,-6.78) .. (-5.67,-6.66) .. controls (-5.77,-6.54) and (-5.94,-6.28) .. (-5.90,-6.15) .. controls (-5.86,-6.02) and (-5.59,-5.88) .. (-5.44,-5.83) .. controls (-5.30,-5.78) and (-5.13,-5.77) .. (-4.99,-5.83) .. controls (-4.85,-5.90) and (-4.77,-6.08) .. (-4.57,-6.23) .. controls (-4.37,-6.37) and (-3.71,-6.65) .. (-3.73,-6.73) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-5.62,-6.23) .. controls (-5.55,-6.23) and (-5.27,-6.20) .. (-5.14,-6.23) .. controls (-5.01,-6.26) and (-4.83,-6.42) .. (-4.78,-6.45);""",
        r"""\fill[accent] (-7.00,-9.60) .. controls (-7.08,-9.62) and (-7.37,-8.93) .. (-7.52,-8.73) .. controls (-7.66,-8.52) and (-7.85,-8.43) .. (-7.92,-8.29) .. controls (-7.98,-8.15) and (-7.98,-7.97) .. (-7.93,-7.82) .. controls (-7.88,-7.67) and (-7.73,-7.39) .. (-7.60,-7.35) .. controls (-7.47,-7.31) and (-7.20,-7.49) .. (-7.08,-7.59) .. controls (-6.96,-7.70) and (-6.87,-7.85) .. (-6.86,-8.00) .. controls (-6.84,-8.16) and (-6.96,-8.33) .. (-6.98,-8.58) .. controls (-7.01,-8.83) and (-6.91,-9.57) .. (-7.00,-9.60) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-7.52,-7.64) .. controls (-7.49,-7.70) and (-7.32,-7.94) .. (-7.28,-8.07) .. controls (-7.25,-8.20) and (-7.29,-8.44) .. (-7.29,-8.51);""",
        r"""\fill[accent] (9.56,0.16) .. controls (9.65,0.11) and (9.34,-0.72) .. (9.30,-1.02) .. controls (9.26,-1.33) and (9.36,-1.56) .. (9.30,-1.74) .. controls (9.24,-1.91) and (9.09,-2.07) .. (8.93,-2.15) .. controls (8.76,-2.24) and (8.40,-2.38) .. (8.25,-2.30) .. controls (8.10,-2.22) and (8.01,-1.85) .. (7.99,-1.66) .. controls (7.97,-1.47) and (8.02,-1.27) .. (8.13,-1.12) .. controls (8.25,-0.97) and (8.49,-0.92) .. (8.72,-0.71) .. controls (8.95,-0.51) and (9.47,0.21) .. (9.56,0.16) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (8.42,-1.98) .. controls (8.44,-1.90) and (8.49,-1.55) .. (8.56,-1.41) .. controls (8.64,-1.26) and (8.87,-1.09) .. (8.93,-1.03);""",
        r"""\fill[accent] (11.26,-5.57) .. controls (11.22,-5.66) and (10.41,-5.43) .. (10.12,-5.41) .. controls (9.84,-5.39) and (9.62,-5.49) .. (9.45,-5.45) .. controls (9.28,-5.40) and (9.13,-5.27) .. (9.03,-5.12) .. controls (8.94,-4.97) and (8.79,-4.64) .. (8.85,-4.50) .. controls (8.91,-4.36) and (9.26,-4.25) .. (9.44,-4.22) .. controls (9.61,-4.19) and (9.81,-4.22) .. (9.96,-4.31) .. controls (10.10,-4.41) and (10.17,-4.64) .. (10.37,-4.84) .. controls (10.58,-5.04) and (11.30,-5.48) .. (11.26,-5.57) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (9.16,-4.64) .. controls (9.24,-4.65) and (9.57,-4.67) .. (9.71,-4.73) .. controls (9.85,-4.80) and (10.04,-5.01) .. (10.09,-5.05);""",
        r"""\fill[accent] (4.05,-3.46) .. controls (3.96,-3.69) and (4.35,-4.68) .. (4.45,-4.94) .. controls (4.55,-5.21) and (4.78,-5.33) .. (4.81,-5.43) .. controls (4.84,-5.53) and (4.54,-5.66) .. (4.66,-5.70) .. controls (4.79,-5.74) and (5.61,-5.77) .. (5.74,-5.70) .. controls (5.86,-5.63) and (5.64,-5.31) .. (5.59,-5.17) .. controls (5.54,-5.03) and (5.41,-4.92) .. (5.35,-4.67) .. controls (5.29,-4.41) and (5.32,-3.40) .. (5.15,-3.24) .. controls (4.98,-3.08) and (4.14,-3.24) .. (4.05,-3.46) -- cycle;""",
        r"""\fill[accent] (5.20,-5.70) circle (0.56);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (5.20,-5.75) .. controls (5.20,-5.61) and (5.20,-5.04) .. (5.20,-4.90);""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (4.86,-4.84) .. controls (4.91,-4.85) and (5.11,-4.94) .. (5.20,-4.94) .. controls (5.29,-4.94) and (5.49,-4.85) .. (5.54,-4.84);""",
        r"""\fill[accent] (-0.28,-3.69) .. controls (-0.43,-3.85) and (-0.32,-4.84) .. (-0.35,-5.08) .. controls (-0.37,-5.32) and (-0.42,-5.35) .. (-0.46,-5.47) .. controls (-0.49,-5.58) and (-0.71,-5.89) .. (-0.59,-5.95) .. controls (-0.46,-6.01) and (0.36,-5.99) .. (0.49,-5.95) .. controls (0.61,-5.91) and (0.34,-5.73) .. (0.36,-5.63) .. controls (0.37,-5.54) and (0.51,-5.49) .. (0.58,-5.25) .. controls (0.64,-5.00) and (0.95,-4.02) .. (0.84,-3.81) .. controls (0.72,-3.61) and (-0.12,-3.52) .. (-0.28,-3.69) -- cycle;""",
        r"""\fill[accent] (-0.05,-5.95) circle (0.56);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-0.05,-6.00) .. controls (-0.05,-5.86) and (-0.05,-5.29) .. (-0.05,-5.15);""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-0.39,-5.09) .. controls (-0.34,-5.10) and (-0.14,-5.19) .. (-0.05,-5.19) .. controls (0.04,-5.19) and (0.24,-5.10) .. (0.29,-5.09);""",
        r"""\fill[accent] (2.62,-3.76) .. controls (2.49,-4.04) and (2.93,-5.24) .. (3.04,-5.57) .. controls (3.14,-5.91) and (3.38,-6.15) .. (3.41,-6.28) .. controls (3.43,-6.41) and (3.08,-6.51) .. (3.24,-6.55) .. controls (3.39,-6.59) and (4.41,-6.62) .. (4.56,-6.55) .. controls (4.72,-6.48) and (4.45,-6.18) .. (4.39,-6.02) .. controls (4.34,-5.85) and (4.22,-5.63) .. (4.16,-5.30) .. controls (4.11,-4.97) and (4.19,-3.74) .. (3.98,-3.54) .. controls (3.77,-3.33) and (2.75,-3.49) .. (2.62,-3.76) -- cycle;""",
        r"""\fill[accent] (3.90,-6.55) circle (0.69);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (3.90,-6.60) .. controls (3.90,-6.46) and (3.90,-5.89) .. (3.90,-5.75);""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (3.49,-5.69) .. controls (3.54,-5.70) and (3.79,-5.79) .. (3.90,-5.79) .. controls (4.01,-5.79) and (4.26,-5.70) .. (4.31,-5.69);""",
        r"""\fill[accent] (-1.96,-3.45) .. controls (-2.17,-3.67) and (-2.07,-4.94) .. (-2.12,-5.29) .. controls (-2.17,-5.65) and (-2.27,-5.91) .. (-2.32,-6.09) .. controls (-2.37,-6.26) and (-2.64,-6.53) .. (-2.48,-6.60) .. controls (-2.33,-6.67) and (-1.31,-6.64) .. (-1.16,-6.60) .. controls (-1.00,-6.56) and (-1.35,-6.46) .. (-1.32,-6.31) .. controls (-1.30,-6.17) and (-1.08,-5.88) .. (-0.98,-5.53) .. controls (-0.89,-5.17) and (-0.47,-3.93) .. (-0.60,-3.65) .. controls (-0.73,-3.37) and (-1.76,-3.23) .. (-1.96,-3.45) -- cycle;""",
        r"""\fill[accent] (-1.82,-6.60) circle (0.69);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-1.82,-6.65) .. controls (-1.82,-6.51) and (-1.82,-5.94) .. (-1.82,-5.80);""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-2.23,-5.74) .. controls (-2.18,-5.75) and (-1.93,-5.84) .. (-1.82,-5.84) .. controls (-1.71,-5.84) and (-1.46,-5.75) .. (-1.41,-5.74);""",
        r"""\fill[accent] (7.56,-0.23) .. controls (7.50,-0.14) and (6.90,-0.43) .. (6.66,-0.48) .. controls (6.42,-0.52) and (6.24,-0.43) .. (6.09,-0.49) .. controls (5.95,-0.56) and (5.84,-0.70) .. (5.78,-0.86) .. controls (5.73,-1.03) and (5.66,-1.35) .. (5.75,-1.49) .. controls (5.85,-1.62) and (6.18,-1.67) .. (6.35,-1.67) .. controls (6.53,-1.68) and (6.70,-1.62) .. (6.81,-1.51) .. controls (6.92,-1.39) and (6.89,-1.20) .. (7.01,-0.98) .. controls (7.14,-0.77) and (7.62,-0.31) .. (7.56,-0.23) -- cycle;""",
        r"""\fill[paper] (7.09,-0.55) .. controls (7.07,-0.52) and (6.74,-0.71) .. (6.61,-0.75) .. controls (6.48,-0.80) and (6.40,-0.78) .. (6.32,-0.82) .. controls (6.25,-0.86) and (6.19,-0.92) .. (6.15,-1.00) .. controls (6.11,-1.07) and (6.05,-1.21) .. (6.08,-1.26) .. controls (6.12,-1.31) and (6.27,-1.30) .. (6.35,-1.29) .. controls (6.43,-1.27) and (6.51,-1.24) .. (6.58,-1.18) .. controls (6.64,-1.12) and (6.65,-1.04) .. (6.74,-0.93) .. controls (6.82,-0.83) and (7.11,-0.58) .. (7.09,-0.55) -- cycle;""",
        r"""\fill[accent] (-2.00,0.60) .. controls (-1.68,1.18) and (-1.08,1.61) .. (-0.50,1.90) .. controls (0.08,2.19) and (0.78,2.31) .. (1.50,2.35) .. controls (2.22,2.39) and (3.10,2.36) .. (3.80,2.15) .. controls (4.50,1.94) and (5.20,1.56) .. (5.70,1.10) .. controls (6.20,0.64) and (6.64,0.01) .. (6.80,-0.60) .. controls (6.96,-1.21) and (6.89,-1.98) .. (6.65,-2.55) .. controls (6.41,-3.12) and (5.89,-3.69) .. (5.35,-4.00) .. controls (4.81,-4.31) and (4.08,-4.38) .. (3.40,-4.40) .. controls (2.73,-4.42) and (1.97,-4.11) .. (1.30,-4.10) .. controls (0.63,-4.09) and (-0.04,-4.47) .. (-0.60,-4.35) .. controls (-1.16,-4.22) and (-1.74,-3.81) .. (-2.05,-3.35) .. controls (-2.36,-2.89) and (-2.46,-2.26) .. (-2.45,-1.60) .. controls (-2.44,-0.94) and (-2.33,0.02) .. (-2.00,0.60) -- cycle;""",
        r"""\fill[accent] (6.75,-1.20) circle (0.85);""",
        r"""\fill[accent] (6.75,-2.40) circle (0.85);""",
        r"""\fill[accent] (6.25,-3.50) circle (0.85);""",
        r"""\fill[accent] (5.10,-4.15) circle (0.85);""",
        r"""\fill[accent] (3.85,-4.65) circle (0.82);""",
        r"""\fill[accent] (2.55,-4.70) circle (0.82);""",
        r"""\fill[accent] (1.25,-4.65) circle (0.82);""",
        r"""\fill[accent] (0.05,-4.65) circle (0.80);""",
        r"""\fill[accent] (-1.05,-4.10) circle (0.80);""",
        r"""\fill[accent] (-1.95,-3.25) circle (0.78);""",
        r"""\fill[paper] (4.73,-0.75) circle (0.66);""",
        r"""\fill[paper] (4.02,-0.28) circle (0.66);""",
        r"""\fill[paper] (3.36,-0.80) circle (0.66);""",
        r"""\fill[paper] (3.65,-1.60) circle (0.66);""",
        r"""\fill[paper] (4.49,-1.57) circle (0.66);""",
        r"""\fill[paper] (4.05,-1.00) circle (0.50);""",
        r"""\fill[accent] (4.05,-1.00) circle (0.24);""",
        r"""\fill[accent] (4.25,-0.70) circle (0.06);""",
        r"""\fill[accent] (3.83,-0.72) circle (0.06);""",
        r"""\fill[accent] (3.71,-1.12) circle (0.06);""",
        r"""\fill[accent] (4.06,-1.36) circle (0.06);""",
        r"""\fill[accent] (4.40,-1.10) circle (0.06);""",
        r"""\fill[paper] (3.08,1.73) .. controls (3.01,1.71) and (3.02,1.34) .. (3.00,1.20) .. controls (2.99,1.06) and (2.98,0.95) .. (2.98,0.88) .. controls (2.97,0.81) and (2.96,0.84) .. (2.99,0.78) .. controls (3.02,0.73) and (3.09,0.60) .. (3.17,0.56) .. controls (3.25,0.51) and (3.38,0.51) .. (3.47,0.54) .. controls (3.55,0.57) and (3.65,0.64) .. (3.69,0.72) .. controls (3.74,0.80) and (3.72,0.95) .. (3.71,1.02) .. controls (3.71,1.08) and (3.71,1.05) .. (3.66,1.10) .. controls (3.62,1.16) and (3.55,1.24) .. (3.45,1.35) .. controls (3.36,1.45) and (3.15,1.76) .. (3.08,1.73) -- cycle;""",
        r"""\fill[paper] (2.27,1.98) .. controls (2.19,1.97) and (2.17,1.61) .. (2.14,1.47) .. controls (2.11,1.33) and (2.09,1.22) .. (2.08,1.15) .. controls (2.07,1.08) and (2.05,1.11) .. (2.08,1.05) .. controls (2.11,0.99) and (2.16,0.85) .. (2.24,0.81) .. controls (2.31,0.76) and (2.44,0.74) .. (2.53,0.76) .. controls (2.62,0.78) and (2.73,0.84) .. (2.77,0.92) .. controls (2.82,0.99) and (2.82,1.15) .. (2.82,1.21) .. controls (2.82,1.27) and (2.82,1.24) .. (2.78,1.30) .. controls (2.75,1.36) and (2.68,1.45) .. (2.60,1.56) .. controls (2.51,1.68) and (2.35,2.00) .. (2.27,1.98) -- cycle;""",
        r"""\fill[paper] (1.49,2.10) .. controls (1.41,2.10) and (1.34,1.74) .. (1.29,1.61) .. controls (1.24,1.47) and (1.20,1.37) .. (1.18,1.30) .. controls (1.16,1.23) and (1.15,1.26) .. (1.17,1.20) .. controls (1.19,1.14) and (1.23,1.00) .. (1.30,0.94) .. controls (1.36,0.88) and (1.49,0.84) .. (1.58,0.85) .. controls (1.67,0.86) and (1.78,0.91) .. (1.84,0.98) .. controls (1.90,1.04) and (1.92,1.19) .. (1.93,1.26) .. controls (1.94,1.32) and (1.93,1.29) .. (1.90,1.35) .. controls (1.87,1.41) and (1.83,1.51) .. (1.76,1.64) .. controls (1.69,1.76) and (1.57,2.11) .. (1.49,2.10) -- cycle;""",
        r"""\fill[paper] (0.74,1.97) .. controls (0.66,1.98) and (0.54,1.66) .. (0.47,1.54) .. controls (0.40,1.43) and (0.35,1.33) .. (0.32,1.28) .. controls (0.29,1.22) and (0.28,1.25) .. (0.29,1.19) .. controls (0.30,1.13) and (0.31,0.99) .. (0.37,0.92) .. controls (0.42,0.85) and (0.53,0.80) .. (0.61,0.79) .. controls (0.70,0.78) and (0.81,0.81) .. (0.88,0.87) .. controls (0.95,0.92) and (0.99,1.06) .. (1.01,1.11) .. controls (1.03,1.17) and (1.02,1.14) .. (1.00,1.20) .. controls (0.98,1.27) and (0.95,1.37) .. (0.91,1.50) .. controls (0.87,1.63) and (0.81,1.97) .. (0.74,1.97) -- cycle;""",
        r"""\fill[accent] (-2.83,2.49) .. controls (-2.49,2.54) and (-2.83,2.71) .. (-2.84,2.81) .. controls (-2.84,2.91) and (-2.85,3.00) .. (-2.86,3.10) .. controls (-2.86,3.20) and (-2.87,3.31) .. (-2.87,3.40) .. controls (-2.88,3.50) and (-2.89,3.57) .. (-2.88,3.69) .. controls (-2.88,3.80) and (-2.86,4.01) .. (-2.85,4.11) .. controls (-2.84,4.20) and (-2.84,4.21) .. (-2.83,4.27) .. controls (-2.82,4.32) and (-2.82,4.35) .. (-2.78,4.44) .. controls (-2.75,4.52) and (-2.68,4.69) .. (-2.64,4.78) .. controls (-2.60,4.86) and (-2.61,4.87) .. (-2.56,4.95) .. controls (-2.51,5.03) and (-2.40,5.17) .. (-2.36,5.24) .. controls (-2.31,5.31) and (-2.32,5.31) .. (-2.27,5.36) .. controls (-2.21,5.41) and (-2.09,5.51) .. (-2.03,5.56) .. controls (-1.97,5.61) and (-1.99,5.61) .. (-1.91,5.65) .. controls (-1.83,5.69) and (-1.65,5.76) .. (-1.55,5.79) .. controls (-1.45,5.83) and (-1.39,5.85) .. (-1.31,5.87) .. controls (-1.22,5.90) and (-1.13,5.92) .. (-1.04,5.94) .. controls (-0.94,5.96) and (-0.88,5.98) .. (-0.76,6.00) .. controls (-0.65,6.01) and (-0.46,6.03) .. (-0.34,6.04) .. controls (-0.22,6.05) and (-0.16,6.06) .. (-0.07,6.06) .. controls (0.03,6.07) and (0.13,6.07) .. (0.22,6.07) .. controls (0.32,6.06) and (0.39,6.07) .. (0.51,6.05) .. controls (0.64,6.04) and (0.84,6.01) .. (0.96,5.99) .. controls (1.08,5.97) and (1.15,5.96) .. (1.23,5.94) .. controls (1.32,5.92) and (1.38,5.92) .. (1.48,5.88) .. controls (1.59,5.85) and (1.75,5.79) .. (1.85,5.75) .. controls (1.95,5.71) and (1.98,5.70) .. (2.08,5.65) .. controls (2.17,5.60) and (2.30,5.53) .. (2.41,5.46) .. controls (2.52,5.39) and (2.63,5.31) .. (2.71,5.25) .. controls (2.79,5.19) and (2.81,5.18) .. (2.88,5.12) .. controls (2.95,5.06) and (3.04,4.97) .. (3.11,4.89) .. controls (3.17,4.81) and (3.23,4.74) .. (3.29,4.64) .. controls (3.36,4.53) and (3.44,4.36) .. (3.49,4.25) .. controls (3.54,4.14) and (3.56,4.09) .. (3.59,3.99) .. controls (3.62,3.89) and (3.64,3.78) .. (3.65,3.67) .. controls (3.66,3.57) and (3.64,3.47) .. (3.63,3.37) .. controls (3.61,3.27) and (3.58,3.18) .. (3.54,3.09) .. controls (3.50,2.99) and (3.45,2.88) .. (3.39,2.80) .. controls (3.33,2.71) and (3.25,2.64) .. (3.17,2.58) .. controls (3.09,2.53) and (3.00,2.47) .. (2.91,2.45) .. controls (2.81,2.42) and (2.69,2.41) .. (2.59,2.43) .. controls (2.48,2.45) and (2.38,2.49) .. (2.29,2.54) .. controls (2.19,2.60) and (2.07,2.66) .. (2.02,2.74) .. controls (1.96,2.82) and (1.95,2.92) .. (1.94,3.02) .. controls (1.93,3.12) and (1.96,3.31) .. (1.95,3.37) .. controls (1.94,3.43) and (1.87,3.43) .. (1.85,3.37) .. controls (1.83,3.32) and (1.80,3.13) .. (1.81,3.01) .. controls (1.81,2.89) and (1.82,2.76) .. (1.88,2.66) .. controls (1.95,2.55) and (2.08,2.46) .. (2.19,2.38) .. controls (2.30,2.31) and (2.42,2.25) .. (2.54,2.22) .. controls (2.67,2.19) and (2.83,2.19) .. (2.96,2.21) .. controls (3.08,2.23) and (3.20,2.29) .. (3.32,2.35) .. controls (3.43,2.41) and (3.54,2.50) .. (3.63,2.59) .. controls (3.72,2.69) and (3.80,2.82) .. (3.86,2.93) .. controls (3.92,3.05) and (3.97,3.15) .. (4.00,3.28) .. controls (4.04,3.40) and (4.07,3.54) .. (4.07,3.67) .. controls (4.08,3.81) and (4.06,3.96) .. (4.04,4.08) .. controls (4.02,4.21) and (4.00,4.30) .. (3.96,4.43) .. controls (3.92,4.57) and (3.85,4.76) .. (3.78,4.89) .. controls (3.72,5.03) and (3.66,5.13) .. (3.59,5.24) .. controls (3.52,5.35) and (3.43,5.47) .. (3.36,5.56) .. controls (3.29,5.65) and (3.25,5.69) .. (3.17,5.77) .. controls (3.08,5.86) and (2.96,5.97) .. (2.85,6.06) .. controls (2.74,6.15) and (2.60,6.26) .. (2.49,6.33) .. controls (2.39,6.40) and (2.34,6.44) .. (2.22,6.51) .. controls (2.11,6.57) and (1.94,6.66) .. (1.82,6.72) .. controls (1.70,6.77) and (1.62,6.81) .. (1.51,6.85) .. controls (1.41,6.89) and (1.33,6.92) .. (1.19,6.96) .. controls (1.05,7.00) and (0.84,7.06) .. (0.70,7.09) .. controls (0.56,7.13) and (0.46,7.15) .. (0.35,7.17) .. controls (0.23,7.19) and (0.12,7.21) .. (-0.00,7.22) .. controls (-0.12,7.24) and (-0.22,7.25) .. (-0.36,7.26) .. controls (-0.50,7.27) and (-0.71,7.27) .. (-0.85,7.27) .. controls (-0.99,7.27) and (-1.08,7.27) .. (-1.20,7.26) .. controls (-1.32,7.25) and (-1.44,7.25) .. (-1.56,7.23) .. controls (-1.68,7.22) and (-1.79,7.21) .. (-1.93,7.18) .. controls (-2.08,7.15) and (-2.29,7.09) .. (-2.44,7.04) .. controls (-2.59,6.99) and (-2.69,6.96) .. (-2.83,6.88) .. controls (-2.97,6.81) and (-3.14,6.70) .. (-3.27,6.61) .. controls (-3.40,6.51) and (-3.48,6.44) .. (-3.59,6.33) .. controls (-3.70,6.22) and (-3.83,6.06) .. (-3.93,5.95) .. controls (-4.02,5.83) and (-4.08,5.75) .. (-4.16,5.62) .. controls (-4.24,5.50) and (-4.34,5.32) .. (-4.41,5.19) .. controls (-4.48,5.06) and (-4.52,4.96) .. (-4.57,4.83) .. controls (-4.62,4.71) and (-4.66,4.59) .. (-4.70,4.42) .. controls (-4.74,4.26) and (-4.77,4.01) .. (-4.79,3.85) .. controls (-4.81,3.69) and (-4.81,3.57) .. (-4.82,3.45) .. controls (-4.83,3.32) and (-4.83,3.20) .. (-4.84,3.10) .. controls (-4.84,2.99) and (-4.85,2.91) .. (-4.85,2.81) .. controls (-4.86,2.72) and (-5.21,2.57) .. (-4.87,2.51) .. controls (-4.54,2.46) and (-3.16,2.44) .. (-2.83,2.49) -- cycle;""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-3.07,3.68) .. controls (-3.20,3.66) and (-3.61,3.52) .. (-3.86,3.55) .. controls (-4.11,3.58) and (-4.47,3.81) .. (-4.59,3.86);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-2.81,4.83) .. controls (-2.93,4.86) and (-3.32,4.89) .. (-3.52,5.01) .. controls (-3.71,5.14) and (-3.91,5.48) .. (-3.99,5.57);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-1.99,5.78) .. controls (-2.05,5.86) and (-2.32,6.09) .. (-2.38,6.28) .. controls (-2.44,6.47) and (-2.36,6.81) .. (-2.36,6.91);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-0.78,6.12) .. controls (-0.82,6.21) and (-1.02,6.45) .. (-1.03,6.62) .. controls (-1.03,6.79) and (-0.86,7.06) .. (-0.83,7.14);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (0.97,6.09) .. controls (0.95,6.16) and (0.83,6.41) .. (0.86,6.53) .. controls (0.90,6.66) and (1.13,6.81) .. (1.18,6.86);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (2.11,5.73) .. controls (2.11,5.79) and (2.04,6.02) .. (2.10,6.11) .. controls (2.16,6.20) and (2.40,6.23) .. (2.46,6.26);""",
        r"""\fill[accent] (-1.95,1.10) .. controls (-2.02,1.47) and (-2.38,2.10) .. (-2.75,2.40) .. controls (-3.12,2.70) and (-3.68,2.90) .. (-4.15,2.90) .. controls (-4.62,2.90) and (-5.12,2.68) .. (-5.55,2.40) .. controls (-5.98,2.12) and (-6.42,1.62) .. (-6.75,1.20) .. controls (-7.08,0.78) and (-7.39,0.28) .. (-7.50,-0.10) .. controls (-7.61,-0.48) and (-7.56,-0.83) .. (-7.40,-1.10) .. controls (-7.24,-1.37) and (-6.90,-1.60) .. (-6.55,-1.70) .. controls (-6.20,-1.80) and (-5.71,-1.80) .. (-5.30,-1.70) .. controls (-4.89,-1.60) and (-4.47,-1.32) .. (-4.10,-1.10) .. controls (-3.72,-0.88) and (-3.34,-0.62) .. (-3.05,-0.40) .. controls (-2.76,-0.18) and (-2.53,-0.05) .. (-2.35,0.20) .. controls (-2.17,0.45) and (-1.88,0.73) .. (-1.95,1.10) -- cycle;""",
        r"""\draw[accent, line width=0.85pt, line cap=round, line join=round] (-5.42,-1.57) .. controls (-5.40,-1.67) and (-5.33,-2.06) .. (-5.26,-2.27) .. controls (-5.19,-2.48) and (-5.00,-2.88) .. (-4.96,-2.99);""",
        r"""\draw[accent, line width=0.85pt, line cap=round, line join=round] (-5.69,-1.59) .. controls (-5.67,-1.69) and (-5.63,-2.07) .. (-5.56,-2.29) .. controls (-5.49,-2.51) and (-5.25,-2.95) .. (-5.20,-3.07);""",
        r"""\draw[accent, line width=0.85pt, line cap=round, line join=round] (-5.96,-1.61) .. controls (-5.95,-1.71) and (-5.94,-2.08) .. (-5.86,-2.31) .. controls (-5.78,-2.54) and (-5.50,-3.02) .. (-5.44,-3.15);""",
        r"""\draw[accent, line width=0.85pt, line cap=round, line join=round] (-6.23,-1.63) .. controls (-6.22,-1.73) and (-6.24,-2.09) .. (-6.16,-2.33) .. controls (-6.08,-2.57) and (-5.75,-3.09) .. (-5.68,-3.23);""",
        r"""\fill[paper] (-1.95,1.28) .. controls (-1.92,1.35) and (-2.52,1.68) .. (-2.71,1.84) .. controls (-2.89,2.00) and (-2.94,2.17) .. (-3.07,2.25) .. controls (-3.20,2.32) and (-3.32,2.33) .. (-3.46,2.30) .. controls (-3.60,2.27) and (-3.85,2.18) .. (-3.90,2.06) .. controls (-3.95,1.94) and (-3.83,1.71) .. (-3.75,1.59) .. controls (-3.67,1.47) and (-3.57,1.39) .. (-3.43,1.35) .. controls (-3.29,1.32) and (-3.13,1.41) .. (-2.89,1.39) .. controls (-2.64,1.38) and (-1.98,1.20) .. (-1.95,1.28) -- cycle;""",
        r"""\fill[accent] (-2.30,1.42) .. controls (-2.29,1.46) and (-2.73,1.69) .. (-2.87,1.80) .. controls (-3.01,1.90) and (-3.05,2.01) .. (-3.15,2.06) .. controls (-3.24,2.11) and (-3.33,2.12) .. (-3.42,2.11) .. controls (-3.52,2.10) and (-3.69,2.06) .. (-3.71,1.99) .. controls (-3.74,1.92) and (-3.65,1.77) .. (-3.59,1.70) .. controls (-3.53,1.62) and (-3.46,1.57) .. (-3.35,1.54) .. controls (-3.25,1.51) and (-3.15,1.56) .. (-2.97,1.54) .. controls (-2.80,1.52) and (-2.32,1.37) .. (-2.30,1.42) -- cycle;""",
        r"""\draw[paper, line width=0.55pt, line cap=round, line join=round] (-2.74,1.59) .. controls (-2.81,1.62) and (-3.14,1.76) .. (-3.25,1.80) .. controls (-3.36,1.84) and (-3.49,1.90) .. (-3.53,1.91);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-3.35,-1.20) .. controls (-3.30,-1.09) and (-3.11,-0.72) .. (-3.05,-0.50) .. controls (-2.99,-0.28) and (-2.97,0.18) .. (-2.95,0.30);""",
        r"""\draw[paper, line width=0.78pt, line cap=round, line join=round] (-3.95,-0.95) .. controls (-3.91,-0.85) and (-3.74,-0.50) .. (-3.68,-0.30) .. controls (-3.62,-0.10) and (-3.60,0.30) .. (-3.58,0.40);""",
        r"""\fill[paper] (-3.95,0.90) .. controls (-3.95,1.01) and (-4.43,1.20) .. (-4.57,1.28) .. controls (-4.71,1.35) and (-4.80,1.40) .. (-4.90,1.40) .. controls (-5.00,1.40) and (-5.15,1.38) .. (-5.24,1.30) .. controls (-5.33,1.23) and (-5.52,1.02) .. (-5.52,0.90) .. controls (-5.52,0.78) and (-5.33,0.58) .. (-5.24,0.50) .. controls (-5.15,0.43) and (-5.00,0.40) .. (-4.90,0.40) .. controls (-4.80,0.40) and (-4.71,0.45) .. (-4.57,0.53) .. controls (-4.43,0.60) and (-3.95,0.79) .. (-3.95,0.90) -- cycle;""",
        r"""\fill[accent] (-4.92,0.90) circle (0.38);""",
        r"""\fill[paper] (-4.78,1.05) circle (0.15);""",
        r"""\draw[paper, line width=0.80pt, line cap=round, line join=round] (-6.95,-0.20) .. controls (-6.98,-0.17) and (-7.06,-0.03) .. (-7.12,-0.03) .. controls (-7.17,-0.03) and (-7.25,-0.17) .. (-7.28,-0.20);""",
        r"""\draw[paper, line width=0.85pt, line cap=round, line join=round] (-7.28,-0.83) .. controls (-7.22,-0.87) and (-7.09,-1.03) .. (-6.95,-1.05) .. controls (-6.81,-1.07) and (-6.53,-0.95) .. (-6.45,-0.93);""",
        r"""\fill[accent] (-1.05,-10.86) .. controls (-1.10,-10.77) and (-1.22,-10.41) .. (-1.27,-10.23) .. controls (-1.32,-10.04) and (-1.39,-9.74) .. (-1.41,-9.57) .. controls (-1.43,-9.40) and (-1.40,-9.10) .. (-1.40,-9.02) .. controls (-1.39,-8.94) and (-1.42,-8.94) .. (-1.38,-9.01) .. controls (-1.34,-9.08) and (-1.20,-9.35) .. (-1.14,-9.51) .. controls (-1.08,-9.67) and (-0.98,-9.97) .. (-0.96,-10.16) .. controls (-0.93,-10.35) and (-0.93,-10.74) .. (-0.95,-10.84) .. controls (-0.96,-10.94) and (-1.01,-10.95) .. (-1.05,-10.86) -- cycle;""",
        r"""\fill[accent] (-1.06,-10.84) .. controls (-1.07,-10.73) and (-1.06,-10.29) .. (-1.04,-10.08) .. controls (-1.01,-9.87) and (-0.94,-9.53) .. (-0.88,-9.34) .. controls (-0.82,-9.16) and (-0.68,-8.85) .. (-0.64,-8.77) .. controls (-0.61,-8.69) and (-0.63,-8.69) .. (-0.63,-8.78) .. controls (-0.62,-8.86) and (-0.59,-9.20) .. (-0.60,-9.39) .. controls (-0.61,-9.59) and (-0.65,-9.93) .. (-0.70,-10.14) .. controls (-0.75,-10.35) and (-0.89,-10.76) .. (-0.94,-10.86) .. controls (-0.99,-10.96) and (-1.04,-10.95) .. (-1.06,-10.84) -- cycle;""",
        r"""\fill[accent] (-1.04,-10.83) .. controls (-1.02,-10.74) and (-0.92,-10.43) .. (-0.84,-10.29) .. controls (-0.76,-10.14) and (-0.59,-9.94) .. (-0.49,-9.83) .. controls (-0.39,-9.72) and (-0.20,-9.55) .. (-0.15,-9.51) .. controls (-0.10,-9.47) and (-0.12,-9.46) .. (-0.14,-9.52) .. controls (-0.16,-9.58) and (-0.23,-9.83) .. (-0.29,-9.96) .. controls (-0.36,-10.09) and (-0.50,-10.31) .. (-0.60,-10.44) .. controls (-0.69,-10.57) and (-0.90,-10.82) .. (-0.96,-10.87) .. controls (-1.02,-10.93) and (-1.06,-10.91) .. (-1.04,-10.83) -- cycle;""",
        r"""\fill[accent] (4.95,-9.86) .. controls (4.90,-9.78) and (4.77,-9.42) .. (4.72,-9.25) .. controls (4.67,-9.07) and (4.60,-8.78) .. (4.58,-8.61) .. controls (4.56,-8.44) and (4.58,-8.15) .. (4.58,-8.07) .. controls (4.58,-8.00) and (4.56,-8.00) .. (4.60,-8.07) .. controls (4.63,-8.14) and (4.78,-8.39) .. (4.84,-8.55) .. controls (4.90,-8.70) and (5.00,-8.99) .. (5.03,-9.18) .. controls (5.06,-9.36) and (5.07,-9.74) .. (5.05,-9.84) .. controls (5.04,-9.94) and (4.99,-9.94) .. (4.95,-9.86) -- cycle;""",
        r"""\fill[accent] (4.94,-9.84) .. controls (4.93,-9.74) and (4.93,-9.32) .. (4.95,-9.12) .. controls (4.97,-8.91) and (5.04,-8.59) .. (5.09,-8.41) .. controls (5.14,-8.23) and (5.27,-7.94) .. (5.31,-7.86) .. controls (5.34,-7.79) and (5.31,-7.78) .. (5.32,-7.87) .. controls (5.33,-7.95) and (5.37,-8.27) .. (5.36,-8.45) .. controls (5.36,-8.64) and (5.32,-8.97) .. (5.28,-9.17) .. controls (5.23,-9.37) and (5.10,-9.76) .. (5.06,-9.86) .. controls (5.01,-9.95) and (4.96,-9.95) .. (4.94,-9.84) -- cycle;""",
        r"""\fill[accent] (4.96,-9.83) .. controls (4.97,-9.75) and (5.07,-9.44) .. (5.14,-9.30) .. controls (5.22,-9.16) and (5.38,-8.96) .. (5.47,-8.85) .. controls (5.57,-8.74) and (5.75,-8.58) .. (5.80,-8.54) .. controls (5.85,-8.50) and (5.83,-8.48) .. (5.81,-8.55) .. controls (5.80,-8.61) and (5.73,-8.85) .. (5.67,-8.98) .. controls (5.61,-9.11) and (5.48,-9.32) .. (5.39,-9.45) .. controls (5.30,-9.57) and (5.10,-9.82) .. (5.04,-9.87) .. controls (4.98,-9.93) and (4.94,-9.91) .. (4.96,-9.83) -- cycle;""",
        r"""\fill[accent] (-4.35,-10.11) .. controls (-4.40,-10.03) and (-4.52,-9.70) .. (-4.57,-9.53) .. controls (-4.62,-9.36) and (-4.68,-9.09) .. (-4.70,-8.93) .. controls (-4.71,-8.77) and (-4.69,-8.49) .. (-4.69,-8.42) .. controls (-4.69,-8.35) and (-4.71,-8.35) .. (-4.67,-8.42) .. controls (-4.64,-8.48) and (-4.50,-8.72) .. (-4.45,-8.87) .. controls (-4.39,-9.02) and (-4.30,-9.29) .. (-4.27,-9.46) .. controls (-4.24,-9.64) and (-4.24,-10.00) .. (-4.25,-10.09) .. controls (-4.26,-10.18) and (-4.31,-10.19) .. (-4.35,-10.11) -- cycle;""",
        r"""\fill[accent] (-4.35,-10.09) .. controls (-4.37,-9.99) and (-4.39,-9.60) .. (-4.38,-9.40) .. controls (-4.37,-9.21) and (-4.31,-8.90) .. (-4.27,-8.73) .. controls (-4.23,-8.56) and (-4.11,-8.28) .. (-4.08,-8.20) .. controls (-4.05,-8.13) and (-4.07,-8.13) .. (-4.06,-8.20) .. controls (-4.05,-8.28) and (-4.00,-8.59) .. (-4.00,-8.76) .. controls (-4.00,-8.94) and (-4.02,-9.25) .. (-4.06,-9.44) .. controls (-4.09,-9.63) and (-4.20,-10.01) .. (-4.25,-10.11) .. controls (-4.29,-10.20) and (-4.34,-10.19) .. (-4.35,-10.09) -- cycle;""",
        r"""\fill[accent] (-4.34,-10.08) .. controls (-4.33,-10.00) and (-4.24,-9.70) .. (-4.18,-9.56) .. controls (-4.11,-9.43) and (-3.97,-9.22) .. (-3.88,-9.12) .. controls (-3.80,-9.01) and (-3.63,-8.84) .. (-3.58,-8.80) .. controls (-3.54,-8.76) and (-3.56,-8.75) .. (-3.57,-8.81) .. controls (-3.59,-8.87) and (-3.64,-9.10) .. (-3.69,-9.23) .. controls (-3.74,-9.35) and (-3.87,-9.57) .. (-3.95,-9.69) .. controls (-4.03,-9.82) and (-4.20,-10.07) .. (-4.26,-10.12) .. controls (-4.32,-10.17) and (-4.35,-10.16) .. (-4.34,-10.08) -- cycle;""",
        r"  \end{scope}",
    ]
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
    add(r"  \fill[paper] (0,0) rectangle (297,210);")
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
