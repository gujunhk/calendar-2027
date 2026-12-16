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

YEAR = 2027
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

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
\definecolor{linec}{HTML}{DED5C6}

\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}

\begin{document}
"""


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
        r"at (%.1f,26.2) {%s};" % (width, x0, tex_escape(note)))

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
    add(r"  \node[anchor=east, font=\sffamily\fontsize{6.2}{6.2}\selectfont, text=muted] "
        r"at (%.1f,11.8) {%d 年历 · %02d / 12};" % (x1, YEAR, month))

    add(r"\end{tikzpicture}")
    if not last:
        add(r"\newpage")
    return "\n".join(out)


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
        r"at (%.1f,199.5) {丁未 · 羊年};" % x1)
    add(r"  \node[anchor=base west, font=\bfseries\fontsize{68}{68}\selectfont, text=ink] "
        r"at (158.0,140.0) {2027};")
    add(r"  \draw[accent, line width=0.8pt] (%.1f,126.0) -- (%.1f,126.0);" % (x0, x0 + 26))
    add(r"  \node[anchor=base west, font=\bfseries\fontsize{22}{22}\selectfont, text=ink] "
        r"at (%.1f,111.0) {月历};" % x0)
    add(r"  \node[anchor=base east, font=\sffamily\fontsize{8.5}{8.5}\selectfont, text=muted] "
        r"at (%.1f,112.0) {CALENDAR};" % x1)
    add(r"  \node[anchor=base west, font=\sffamily\fontsize{8.5}{8.5}\selectfont, text=labeldark] "
        r"at (%.1f,97.0) {二〇二七 · 岁次丁未};" % x0)

    # 12-month index (4 columns x 3 rows)
    idx_top = 86.0
    idx_rowh = 17.5
    colw = (x1 - x0) / 4.0
    for i in range(4):
        y = idx_top - i * idx_rowh
        add(r"  \draw[linec, line width=0.35pt] (%.1f,%.2f) -- (%.1f,%.2f);" % (x0, y, x1, y))
    for m in range(1, 13):
        r, c = divmod(m - 1, 4)
        y_top = idx_top - r * idx_rowh
        cx = x0 + (c + 0.5) * colw
        add(r"  \node[anchor=center, font=\bfseries\fontsize{14}{14}\selectfont, text=ink] "
            r"at (%.2f,%.2f) {%02d};" % (cx, y_top - 6.3, m))
        add(r"  \node[anchor=center, font=\sffamily\fontsize{6.8}{6.8}\selectfont, text=muted] "
            r"at (%.2f,%.2f) {%s};" % (cx, y_top - 12.4, MONTHS_CN[m - 1]))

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
    tex_path = root / "main.tex"
    tex_path.write_text(build_tex(cover_image, images), encoding="utf-8")
    print(f"已生成 {tex_path} 与 13 张裁切图片 -> {build_dir / 'images'}")

    if not args.no_compile:
        compile_pdf(tex_path, root / "main.pdf", build_dir)
        print(f"已生成 {root / 'main.pdf'}")


if __name__ == "__main__":
    main()
