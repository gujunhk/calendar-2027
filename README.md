# calendar-2027

A printable 2027 monthly wall calendar generated with Python + LaTeX (XeLaTeX).

## Features

- 13 A4 landscape pages: a cover + 12 monthly pages (2027)
- Gregorian dates, lunar dates, 24 solar terms and traditional festivals
- Mainland China statutory holidays and adjusted working days (2027 State Council notice: 国办发明电〔2026〕10号)
- 13 photos randomly sampled from `input/` (cover reuses one of the 12 when fewer than 13 images are available) and center-cropped to a full-height 148mm × 210mm panel

## Build

Requirements: Python 3.10+, Pillow, sxtwl, and XeLaTeX with ctex/tikz/xcolor/graphicx and Noto CJK fonts.

```bash
python3 -m pip install pillow sxtwl
python3 generate_calendar.py              # random selection, writes main.tex, build/, main.pdf
python3 generate_calendar.py --seed 42    # reproducible image assignment
python3 generate_calendar.py --no-compile # only generate tex + cropped images
```

Outputs:

- `main.pdf` — final 13-page calendar (cover + 12 months), ready to print
- `main.tex` — generated LaTeX source
- `build/images/cover.jpg`, `build/images/month-XX.jpg` — cropped photos
- `build/selection.json` — cover and month mapping to source images in `input/`
