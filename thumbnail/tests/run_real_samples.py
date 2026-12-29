"""Run the thumbnail pipeline against the real-world sample URLs in docs/测试.txt.

Usage:
    .venv/Scripts/python.exe tests/run_real_samples.py [size] [timeout]

Outputs (under tests/out/real/):
    <nn>_<name>.<ext>   one thumbnail per URL
    report.json         machine-readable per-URL result
    report.md           Chinese summary grouped by format/status
    contact_sheet.png   numbered grid for visual inspection
"""
from __future__ import annotations

import io
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from thumbtool import thumbnail  # noqa: E402

LIST = ROOT / "docs" / "测试.txt"
OUT = ROOT / "tests" / "out" / "real"
_POS = [a for a in sys.argv[1:] if not a.startswith("--")]
SIZE = int(_POS[0]) if _POS else 256
TIMEOUT = float(_POS[1]) if len(_POS) > 1 else 20.0


def _font(sz: int):
    for p in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            pass
    return ImageFont.load_default()


def _ext(url: str) -> str:
    name = url.split("?")[0].rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def build_sheet(results: list[dict]) -> None:
    thumbs = []
    for rec in results:
        if rec["file"] and (OUT / rec["file"]).exists():
            try:
                im = Image.open(OUT / rec["file"]).convert("RGBA")
                im.load()
                thumbs.append((rec["n"], im))
            except Exception:
                pass
    if not thumbs:
        return
    cell, label, cols = 132, 22, 6
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * (cell + label)), (250, 250, 252))
    d = ImageDraw.Draw(sheet)
    font = _font(13)
    for idx, (n, im) in enumerate(thumbs):
        im.thumbnail((cell - 8, cell - 8), Image.Resampling.LANCZOS)
        x = (idx % cols) * cell + (cell - im.width) // 2
        y = (idx // cols) * (cell + label) + (cell - im.height) // 2
        # Composite onto white so transparent canvases stay readable.
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        sheet.paste(bg.convert("RGB"), (x, y))
        d.text(((idx % cols) * cell + 6, (idx // cols) * (cell + label) + cell + 3),
               f"#{n:02d}", fill=(40, 40, 50), font=font)
    sheet.save(OUT / "contact_sheet.png")


def main() -> int:
    if "--sheet-only" in sys.argv:
        results = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
        build_sheet(results)
        print("[real-samples] contact sheet rebuilt", flush=True)
        return 0

    urls = [
        ln.strip() for ln in LIST.read_text(encoding="utf-8-sig").splitlines()
        if ln.strip().lower().startswith(("http://", "https://"))
    ]
    OUT.mkdir(parents=True, exist_ok=True)
    # Files are named by index+stem and overwritten in place (no bulk deletion).
    print(f"[real-samples] {len(urls)} urls, size={SIZE}, timeout={TIMEOUT}", flush=True)
    results = []
    for i, url in enumerate(urls, 1):
        ext = _ext(url)
        name = url.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        t0 = time.monotonic()
        try:
            res = thumbnail(url, size=SIZE, timeout=TIMEOUT)
            rec = {
                "n": i, "url": url, "ext": ext,
                "status": res.status, "decoder": res.decoder,
                "mime": res.mime, "width": res.width, "height": res.height,
                "bytes": len(res.data), "elapsed": round(time.monotonic() - t0, 2),
                "error": res.error,
            }
            suffix = {"image/jpeg": "jpg", "image/webp": "webp"}.get(res.mime, "png")
            fpath = OUT / f"{i:02d}_{name[:40]}.{suffix}"
            fpath.write_bytes(res.data)
            rec["file"] = fpath.name
        except Exception as exc:
            rec = {
                "n": i, "url": url, "ext": ext, "status": "exception",
                "decoder": None, "mime": None, "width": 0, "height": 0,
                "bytes": 0, "elapsed": round(time.monotonic() - t0, 2),
                "error": f"{type(exc).__name__}: {exc}", "file": None,
            }
        results.append(rec)
        print(
            f"[{i:02d}/{len(urls)}] {rec['status']:<11} {rec['decoder'] or '-':<11} "
            f".{ext:<4} {rec['elapsed']:>5.2f}s  {rec['error'] or ''}",
            flush=True,
        )

    (OUT / "report.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # ---------- contact sheet ----------
    build_sheet(results)

    # ---------- report.md ----------
    by_ext = defaultdict(list)
    for r in results:
        by_ext[r["ext"]].append(r)
    lines = [
        "# 真实样本逐项测试结果", "",
        f"- 来源：`docs/测试.txt`；共 {len(urls)} 个 URL",
        f"- 参数：`size={SIZE}`，`timeout={TIMEOUT}s`，`fmt=png`",
        f"- 状态统计：{dict(Counter(r['status'] for r in results))}",
        f"- 平均耗时：{sum(r['elapsed'] for r in results)/len(results):.2f}s，"
        f"最慢：{max(results, key=lambda r: r['elapsed'])['elapsed']:.2f}s",
        "", "## 按格式汇总", "",
        "| 格式 | 数量 | ok | placeholder | 平均耗时 | 失败原因 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for ext in sorted(by_ext):
        rs = by_ext[ext]
        ok = sum(r["status"] == "ok" for r in rs)
        errs = sorted({(r["error"] or "")[:70] for r in rs if r["error"]})
        lines.append(
            f"| .{ext} | {len(rs)} | {ok} | {len(rs)-ok} | "
            f"{sum(r['elapsed'] for r in rs)/len(rs):.2f}s | {' / '.join(errs) or '-'} |"
        )
    lines += ["", "## 逐项明细", "", "| # | 格式 | 状态 | 解码器 | 输出 | 耗时 | 错误 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        lines.append(
            f"| {r['n']} | .{r['ext']} | {r['status']} | {r['decoder'] or '-'} | "
            f"{r['width']}x{r['height']} / {r['bytes']}B | {r['elapsed']}s | {(r['error'] or '-').replace('|', '/')} |"
        )
    (OUT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[real-samples] done ->", OUT, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
