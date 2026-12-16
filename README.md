# calendar-2027

A printable 2027 monthly wall calendar generated with Python + LaTeX (XeLaTeX).

## Features

- 13 A4 landscape pages: a cover + 12 monthly pages (2027)
- Plain white page background for economical printing (the warm beige `paper` tone is kept in the generator as `PAGE_BACKGROUND = "paper"`)
- Cover lists all 24 solar terms in season rows (spring/summer/autumn/winter) with line-drawn season icons
- Cover includes a traditional red paper-cut zodiac sheep among blossoms (TikZ, `accent` silhouette with paper showing through the cut-outs) for 丁未 · 羊年
- Gregorian dates, lunar dates, 24 solar terms and traditional festivals
- Weeks start on Monday (一 二 三 四 五 六 日)
- Mainland China statutory holidays and adjusted working days (2027 State Council notice: 国办发明电〔2026〕10号)
- Personal anniversaries read from `input/anniversaries.json` (git-ignored) via a Python-generated LaTeX fragment, shown in the date cell and footer legend
- 13 photos randomly sampled from `input/` (cover reuses one of the 12 when fewer than 13 images are available) and center-cropped to a full-height 148mm × 210mm panel

## Build

Dependencies are managed with [uv](https://docs.astral.sh/uv/) (see `pyproject.toml` / `uv.lock`): Python 3.12+, Pillow, pillow-heif (HEIC/HEIF support), sxtwl. Also requires XeLaTeX with ctex/tikz/xcolor/graphicx and Noto CJK fonts.

```bash
uv sync                                    # create .venv and install locked dependencies
uv run python generate_calendar.py              # random selection, writes main.tex, build/, main.pdf
uv run python generate_calendar.py --seed 42    # reproducible image assignment
uv run python generate_calendar.py --no-compile # only generate tex + cropped images
```

Supported image formats: JPG, PNG, WebP, BMP, TIFF, HEIC/HEIF.

Outputs:

- `main.pdf` — final 13-page calendar (cover + 12 months), ready to print
- `main.tex` — generated LaTeX source; contains only placeholder macros (`\input` of the git-ignored anniversary fragment), so it is safe to commit
- `build/images/cover.jpg`, `build/images/month-XX.jpg` — cropped photos
- `build/selection.json` — cover and month mapping to source images in `input/`

## Anniversaries

Create `input/anniversaries.json` (ignored by git) to mark personal dates in the calendar grid. Example values below are fictitious placeholders — always replace them with your own dates:

```json
[
  {"name": "示例纪念日", "calendar": "solar", "month": 3, "day": 15, "since": 2020},
  {"name": "示例生日", "calendar": "solar", "month": 7, "day": 9, "since": 2018},
  {"name": "示例农历生日", "calendar": "lunar", "month": 8, "day": 12, "since": 1990},
  {"name": "示例农历纪念日", "calendar": "lunar", "month": 5, "day": 5, "since": 2016}
]
```

- `calendar`: `solar` (Gregorian) or `lunar`
- `leap` (optional, default `false`): set `true` for a leap lunar month
- Lunar entries are converted with `sxtwl`; the date whose lunar year equals the calendar year is preferred
- Anniversaries appear as a rose-colored tag in the day cell and are summarized in the month footer
- Real anniversary data never enters `main.tex`: the generator converts `input/anniversaries.json` into `input/anniversaries.tex` (also git-ignored), and `main.tex` loads it through `\InputIfFileExists`. Personal data therefore lives only under `input/` and in the generated `main.pdf` (both git-ignored)
