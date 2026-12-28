r"""资质流水线内核：合并 → A4 → 盖章 → 归档。

目录结构（2026-12 起归档改成按产品平铺，不再按批次建文件夹）：
    工作区\合并完成\<批次>\<产品>.pdf                （暂存，归档后这个批次目录会删掉）
    工作区\已盖章的\<印章名>\<批次>\<产品>.pdf        （暂存）
    工作区\归档\已完成文件\合并完成\<产品>.pdf
    工作区\归档\已完成文件\已盖章的\<印章名>\<产品>.pdf
    工作区\归档\已完成文件\_历史\<产品>\<批次>_合并.pdf / <批次>_<印章名>.pdf   （同产品旧版本）
    工作区\归档\已完成文件\index.csv                 （产品 / 类型 / 章名 / 页数 / 批次 / 归档文件 / 日期）

只用系统已有的 PyMuPDF / Pillow / numpy，不写台账，不碰平台数据库。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageOps

A4_W = 595.275590551
A4_H = 841.88976378
A4_TOL_PT = 1.0
MM = 72 / 25.4

SUPPORTED = {".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
IGNORED_PREFIX = ("~$", ".", "thumbs.db")
BLANK_THRESHOLD = 235  # 一个像素低于此值就算有内容

# 盖章落点照「资质整理平台」的挑法：先看这一页本身画出来的样子，再挑一个
# 不压别人家红章、不压二维码/条码这类深色内容、墨迹最少的位置；几处一样干净时
# 取更靠下、更靠中间的。整页都躲不开红章时这份不发布。
ANALYSIS_DPI = 72          # 分析用分辨率，和平台一致
ROTATE_BAKE_DPI = 200      # 带 /Rotate 的异形页重排成 A4 时的渲染精度
CONTENT_MARGIN_MM = 14.0   # 候选位置离正文墨迹边界至少留这么多
CONTENT_MAX = 245          # 低于这个灰度算「有墨迹」
DARK_MAX = 90              # 三通道都低于此值算深色（二维码、条码、黑字）
RED_R, RED_DG, RED_DB = 120, 25, 20


def _summed_area(mask: np.ndarray) -> np.ndarray:
    """积分图：任意矩形里的命中像素数 O(1) 就能算出来。"""
    table = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), dtype=np.int32)
    table[1:, 1:] = mask.astype(np.int32).cumsum(0).cumsum(1)
    return table


def _count(table: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> int:
    height, width = table.shape[0] - 1, table.shape[1] - 1
    x0, y0 = max(0, min(width, x0)), max(0, min(height, y0))
    x1, y1 = max(x0, min(width, x1)), max(y0, min(height, y1))
    return int(table[y1, x1] - table[y0, x1] - table[y1, x0] + table[y0, x0])


def log(message: str) -> None:
    print(message, flush=True)


def progress(phase: str, done: int, total: int, current: str = "") -> None:
    """给面板看的一行进度；工具路径读最后一行 RESULT，不受影响。"""
    print("PROGRESS " + json.dumps(
        {"phase": phase, "done": done, "total": total, "current": current},
        ensure_ascii=False), flush=True)


def natural_key(text: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def supported(path: Path) -> bool:
    name = path.name.lower()
    if name.startswith(IGNORED_PREFIX):
        return False
    return path.is_file() and path.suffix.lower() in SUPPORTED


# --------------------------------------------------------------------------- 导入


@dataclass
class Product:
    name: str
    files: list[Path]

    @property
    def key(self) -> list:
        return natural_key(self.name)


def discover(source: Path) -> list[Product]:
    """一级文件夹 = 一个产品；产品内的子文件夹照样往下收文件。"""
    products: list[Product] = []
    for folder in sorted(source.iterdir(), key=lambda p: natural_key(p.name)):
        if not folder.is_dir() or folder.name.startswith(IGNORED_PREFIX):
            continue
        files = [p for p in sorted(folder.rglob("*"), key=lambda q: natural_key(str(q.relative_to(folder))))
                 if supported(p)]
        if files:
            products.append(Product(folder.name, files))
    return products


# --------------------------------------------------------------------------- 合并


def _image_to_pdf_bytes(path: Path) -> bytes:
    image = Image.open(path)
    frames = []
    try:
        for frame in ImageSequenceIterator(image):
            frames.append(_flatten(frame))
    finally:
        image.close()
    if not frames:
        raise ValueError("图片没有可读画面")
    buffer = io.BytesIO()
    frames[0].save(buffer, format="PDF", resolution=200.0, save_all=len(frames) > 1,
                   append_images=frames[1:])
    return buffer.getvalue()


def ImageSequenceIterator(image: Image.Image) -> Iterable[Image.Image]:
    index = 0
    while True:
        try:
            image.seek(index)
        except EOFError:
            return
        yield image.copy()
        index += 1


def _flatten(frame: Image.Image) -> Image.Image:
    frame = ImageOps.exif_transpose(frame)
    if frame.mode in ("RGBA", "LA", "P", "PA"):
        frame = frame.convert("RGBA")
        canvas = Image.new("RGB", frame.size, (255, 255, 255))
        canvas.paste(frame, mask=frame.split()[-1])
        return canvas
    if frame.mode != "RGB":
        return frame.convert("RGB")
    return frame


def _page_is_blank(page: fitz.Page) -> bool:
    pixmap = page.get_pixmap(dpi=72, colorspace=fitz.csGRAY)
    data = np.frombuffer(pixmap.samples, dtype=np.uint8)
    return bool(data.size and data.min() >= BLANK_THRESHOLD)


def merge_product(product: Product, target: Path, drop_blank: bool = True) -> dict:
    doc = fitz.open()
    problems: list[str] = []
    for file in product.files:
        try:
            if file.suffix.lower() == ".pdf":
                with fitz.open(file) as part:
                    if part.needs_pass:
                        raise ValueError("PDF 加密，无法读取")
                    doc.insert_pdf(part)
            else:
                with fitz.open("pdf", _image_to_pdf_bytes(file)) as part:
                    doc.insert_pdf(part)
        except Exception as exc:  # 单个文件坏掉就跳过，但记下来
            problems.append(f"{file.name}: {type(exc).__name__} {exc}")

    blank_removed = 0
    if drop_blank and doc.page_count > 1:
        keep = []
        for index in range(doc.page_count):
            if _page_is_blank(doc[index]):
                blank_removed += 1
            else:
                keep.append(index)
        if len(keep) != doc.page_count and keep:
            doc.select(keep)

    if doc.page_count == 0:
        doc.close()
        raise ValueError("合并后没有任何页面")

    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(target), deflate=True)
    pages = doc.page_count
    doc.close()
    return {"pages": pages, "blank_removed": blank_removed, "problems": problems}


# --------------------------------------------------------------------------- A4


def _visual_size(page: fitz.Page) -> tuple[float, float]:
    """人眼看到的页面宽高。page.rect 已经按 /Rotate 转过，不要再交换一次，
    否则带 /Rotate 90/270 的横向 A3 证照（营业执照、生产许可证常见）会被当成
    竖版非 A4 去重排，结果歪 90°、缩一半、偏到左边。"""
    rect = page.rect
    return rect.width, rect.height


def _is_a4(page: fitz.Page) -> bool:
    width, height = _visual_size(page)
    portrait = abs(width - A4_W) <= A4_TOL_PT and abs(height - A4_H) <= A4_TOL_PT
    landscape = abs(width - A4_H) <= A4_TOL_PT and abs(height - A4_W) <= A4_TOL_PT
    return portrait or landscape


def _bake_page_to_a4(page: fitz.Page, new_page: fitz.Page) -> bool:
    """把非 A4 源页重排到竖版 A4：渲染成图（渲染时 /Rotate 已生效，方向正确），
    横向内容逆时针转 90° 变竖版（字头朝左，把纸顺时针转 90° 就正着读），再等比居中贴满。

    show_pdf_page 不认源页的 /Rotate，而且 rotate 参数落点不居中，所以一律走位图。
    """
    pixmap = page.get_pixmap(dpi=ROTATE_BAKE_DPI, alpha=False)
    raw = pixmap.tobytes("png")
    with Image.open(io.BytesIO(raw)) as img:
        img.load()
        rotated = img.width > img.height
        if rotated:
            img = img.rotate(90, expand=True)  # 逆时针 90°，PIL 正数是逆时针
        buffer = io.BytesIO()
        img.convert("RGB").save(buffer, format="JPEG", quality=88)
    new_page.insert_image(new_page.rect, stream=buffer.getvalue(), keep_proportion=True)
    return rotated


def normalize_a4(source: Path, target: Path) -> dict:
    src = fitz.open(source)
    out = fitz.open()
    adjusted = 0
    try:
        for index in range(src.page_count):
            page = src[index]
            if _is_a4(page) and page.rect.height >= page.rect.width:
                out.insert_pdf(src, from_page=index, to_page=index)
                continue
            new_page = out.new_page(width=A4_W, height=A4_H)
            _bake_page_to_a4(page, new_page)
            adjusted += 1
        tmp = target.with_suffix(".a4.tmp")
        out.save(str(tmp), deflate=True)
        out.close()
        src.close()
        os.replace(tmp, target)
        return {"adjusted": adjusted, "pages": fitz.open(target).page_count}
    except Exception:
        out.close()
        src.close()
        raise


# --------------------------------------------------------------------------- 页脚

FOOTER_SIZE = 8.5
FOOTER_X = 36.0
FOOTER_BOTTOM = 14.0            # 基线距页底下沿，留出打印机裁边
FOOTER_GRAY = 0.45
FOOTER_FONTS = (r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyh.ttc",
                r"C:\Windows\Fonts\simsun.ttc")
FOOTER_MARK_RE = re.compile(r"·\s*第\s*\d+\s*/\s*\d+\s*页")


def _footer_fontfile() -> str | None:
    for candidate in FOOTER_FONTS:
        if Path(candidate).is_file():
            return candidate
    return None


FOOTER_LABEL_MAX_CHARS = 26


def footer_label(label: str) -> str:
    """产品名太长（比如把整个规格表写进文件名）时截短：页脚一行画不下会超出纸右边，
    超出部分的字连文字提取都抓不到，refooter 复查就会当成「没有页脚」。"""
    text = " ".join(str(label).split())
    if len(text) <= FOOTER_LABEL_MAX_CHARS:
        return text
    return text[: FOOTER_LABEL_MAX_CHARS - 1] + "…"


def footer_text(label: str, number: int, total: int) -> str:
    return f"{footer_label(label)} · 第 {number}/{total} 页"


def add_footers(path: Path, label: str, total: int | None = None,
                pages: Iterable[int] | None = None,
                incremental: bool = False) -> dict:
    """每页左下角加一行浅灰页脚「<产品名> · 第 N/M 页」。

    打印出来一叠证照时，随便翻到哪页都知道是谁的、有没有缺页。
    页面带 /Rotate 时 insert_text 用的是未旋转坐标，点要倒回 derotation 空间、文字按
    page.rotation 转回去，否则会被画到纸外。
    incremental=True 时优先增量保存（历史大文件批量补页脚用），增量保存失败再退回
    写临时文件全量保存并原子替换。
    """
    doc = fitz.open(path)
    closed = False
    try:
        count = doc.page_count
        total = total or count
        wanted = list(pages) if pages is not None else list(range(1, count + 1))
        fontfile = _footer_fontfile()
        drawn = 0
        for number in wanted:
            if not 1 <= number <= count:
                continue
            page = doc[number - 1]
            point = fitz.Point(FOOTER_X, page.rect.height - FOOTER_BOTTOM)
            kwargs = {"fontsize": FOOTER_SIZE, "color": (FOOTER_GRAY, FOOTER_GRAY, FOOTER_GRAY)}
            if page.rotation:
                point = point * page.derotation_matrix
                kwargs["rotate"] = page.rotation
            if fontfile:
                page.insert_text(point, footer_text(label, number, total),
                                 fontname="qfoot", fontfile=fontfile, **kwargs)
            else:
                page.insert_text(point, footer_text(label, number, total),
                                 fontname="china-ss", **kwargs)
            drawn += 1
        if incremental:
            try:
                doc.save(str(path), incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
                return {"pages": drawn, "label": label, "font": fontfile or "china-ss"}
            except Exception:
                pass
        tmp = path.with_suffix(".foot.tmp")
        try:
            doc.save(str(tmp), garbage=1, deflate=True)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        doc.close()
        closed = True
        os.replace(tmp, path)
        return {"pages": drawn, "label": label, "font": fontfile or "china-ss"}
    finally:
        if not closed:
            doc.close()


# --------------------------------------------------------------------------- 盖章


@dataclass
class Seal:
    data: bytes
    width_pt: float
    height_pt: float


SEAL_EXTS = (".png", ".jpg", ".jpeg", ".webp")
SEAL_MIN_MM = 10.0
SEAL_MAX_MM = 100.0


def resolve_seal(spec: str, workspace: Path) -> Path:
    """印章参数既可以是图片路径，也可以是平台印章库（系统数据/seals）里的名字。"""
    raw = Path(spec).expanduser()
    if raw.is_file():
        return raw
    for base in (workspace / "系统数据" / "seals",):
        if not base.is_dir():
            continue
        for ext in SEAL_EXTS:
            candidate = base / f"{spec}{ext}"
            if candidate.is_file():
                return candidate
        for candidate in base.glob("*"):
            if candidate.is_file() and candidate.stem == spec:
                return candidate
    available = []
    base = workspace / "系统数据" / "seals"
    if base.is_dir():
        available = [p.stem for p in base.iterdir() if p.suffix.lower() in SEAL_EXTS]
    hint = f"；印章库里现有：{'、'.join(available)}" if available else ""
    raise SystemExit(f"找不到印章「{spec}」{hint}")


def load_seal(path: Path, width_mm: float) -> Seal:
    """按「可见章体宽度」算大小：先裁掉 PNG 透明边，再等比缩放，和平台一致。"""
    if not SEAL_MIN_MM <= width_mm <= SEAL_MAX_MM:
        raise SystemExit("电子章宽度必须在 10mm 到 100mm 之间。")
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        box = rgba.getbbox() or (0, 0, rgba.width, rgba.height)
        cropped = rgba.crop(box)
        ratio = cropped.height / cropped.width
        resized = cropped.resize((500, max(1, round(500 * ratio))), Image.LANCZOS)
    buffer = io.BytesIO()
    resized.save(buffer, format="PNG", optimize=True)
    width_pt = width_mm * MM
    return Seal(buffer.getvalue(), width_pt, width_pt * ratio)


def find_seal_rect(page: fitz.Page, width_pt: float, height_pt: float):
    """按平台口径挑落点：先避红章，再避二维码/条码这类深色内容，最后选墨迹最少、
    更靠下更靠中间的地方。返回的 rect 是「人眼看到的方向」下的坐标，贴之前由
    stamp_product 统一换算回 PDF 内部坐标。
    """
    rect = page.rect
    pixmap = page.get_pixmap(dpi=ANALYSIS_DPI)
    rgb = np.frombuffer(pixmap.samples, dtype=np.uint8)
    rgb = rgb.reshape(pixmap.height, pixmap.width, pixmap.n)[:, :, :3].astype(np.int16)
    red_ch, green_ch, blue_ch = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]

    ink = np.minimum(np.minimum(red_ch, green_ch), blue_ch) < CONTENT_MAX
    rows = np.where(ink.any(axis=1))[0]
    cols = np.where(ink.any(axis=0))[0]
    if not len(rows) or not len(cols):
        return None, "这页没有可识别的正文（整页空白）"
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    left, right = int(cols[0]), int(cols[-1]) + 1

    scale_x = pixmap.width / rect.width
    scale_y = pixmap.height / rect.height
    stamp_w = max(1, round(width_pt * scale_x))
    stamp_h = max(1, round(height_pt * scale_y))
    if right - left < stamp_w or bottom - top < stamp_h:
        return None, "可盖章的正文区域太小"

    red = (red_ch > RED_R) & ((red_ch - green_ch) > RED_DG) & ((red_ch - blue_ch) > RED_DB)
    dark = (red_ch < DARK_MAX) & (green_ch < DARK_MAX) & (blue_ch < DARK_MAX)
    red_table = _summed_area(red)
    dark_table = _summed_area(dark)
    ink_table = _summed_area(ink)
    pad = max(0, round(CONTENT_MARGIN_MM * MM * min(scale_x, scale_y) / 2))

    x_min, x_max = left + pad, right - stamp_w - pad
    y_min, y_max = top + pad, bottom - stamp_h - pad
    if x_max < x_min:
        x_min, x_max = left, max(left, right - stamp_w)
    if y_max < y_min:
        y_min, y_max = top, max(top, bottom - stamp_h)

    step = max(12, min(stamp_w, stamp_h) // 4)
    middle_x = (left + right - stamp_w) // 2
    fixed = [
        (x_min, y_min), (x_max, y_min), (x_min, y_max), (x_max, y_max),
        ((left + right - stamp_w) // 2, (top + bottom - stamp_h) // 2),
        (middle_x, y_min), (middle_x, y_max),
    ]
    grid = [(x, y) for y in range(y_min, y_max + 1, step) for x in range(x_min, x_max + 1, step)]
    seen: set[tuple[int, int]] = set()
    candidates: list[tuple[int, int]] = []
    for cx, cy in fixed + grid:
        cx = min(max(left, cx), max(left, right - stamp_w))
        cy = min(max(top, cy), max(top, bottom - stamp_h))
        if (cx, cy) not in seen:
            seen.add((cx, cy))
            candidates.append((cx, cy))

    centre_x = rect.width * scale_x / 2
    best: tuple[tuple, int, int] | None = None
    for cx, cy in candidates:
        red_hits = _count(red_table, cx - pad, cy - pad, cx + stamp_w + pad, cy + stamp_h + pad)
        dark_hits = _count(dark_table, cx - pad, cy - pad, cx + stamp_w + pad, cy + stamp_h + pad)
        ink_hits = _count(ink_table, cx, cy, cx + stamp_w, cy + stamp_h)
        # 红线：绝不压在别人的红章上（red_hits 必须为 0，排第一）。
        # 其次尽量留在页面下部（中下角）；下部实在被占，才往上找。
        # 同一带里先躲二维码/条码和深色字（dark_hits），再比靠不靠中间、墨迹多少。
        low_band = 0 if (cy + stamp_h / 2) >= rect.height * scale_y * 0.72 else 1
        score = (red_hits, low_band, dark_hits, abs(cx + stamp_w / 2 - centre_x), ink_hits)
        if best is None or score < best[0]:
            best = (score, cx, cy)

    assert best is not None
    score, cx, cy = best
    if score[0] > 0:
        return None, "整页都躲不开已有的红章"

    x0 = cx / scale_x
    y0 = cy / scale_y
    box = fitz.Rect(x0, y0, x0 + width_pt, y0 + height_pt)

    span_x, span_y = max(1, right - left), max(1, bottom - top)
    mid_x, mid_y = cx + stamp_w / 2, cy + stamp_h / 2
    vertical = "下" if mid_y > top + span_y * 2 / 3 else ("上" if mid_y < top + span_y / 3 else "中")
    horizontal = "左" if mid_x < left + span_x / 3 else ("右" if mid_x > right - span_x / 3 else "中")
    return box, vertical + horizontal


def _inside(inner: fitz.Rect, outer: fitz.Rect, tol: float = 0.6) -> bool:
    return (inner.x0 >= outer.x0 - tol and inner.y0 >= outer.y0 - tol
            and inner.x1 <= outer.x1 + tol and inner.y1 <= outer.y1 + tol)


def _verify_stamped(path: Path, expected: list[tuple[int, int, fitz.Rect, fitz.Rect]]) -> None:
    """盖完自检：每一页的章必须整枚落在纸内，并且就在引擎算好的那个位置。

    这一关专门防「程序说成功、人一看章却贴歪/出界」：写字楼扫描件常带
    /Rotate 90/180/270，PDF 内部坐标和看到的页面是转着的，只靠保存不报错
    说明不了章贴对了。
    """
    check = fitz.open(path)
    try:
        if check.page_count != len(expected):
            raise ValueError(f"盖章自检失败：页数 {check.page_count} 和原稿 {len(expected)} 不一致")
        for page_no, xref, wanted, media in expected:
            page = check[page_no - 1]
            rects = [r for r in page.get_image_rects(xref) if r.width > 0 and r.height > 0]
            if not rects:
                raise ValueError(f"第 {page_no} 页盖章自检失败：没有找到贴上去的印章")
            good = any(
                r.x0 >= wanted.x0 - 1.0 and r.y0 >= wanted.y0 - 1.0
                and r.x1 <= wanted.x1 + 1.0 and r.y1 <= wanted.y1 + 1.0
                and r.width >= wanted.width - 2.5 and r.height >= wanted.height - 3.0
                and _inside(r, media)
                for r in rects
            )
            if not good:
                raise ValueError(f"第 {page_no} 页盖章自检失败：印章位置不对或超出页面，整份不发布")
    finally:
        check.close()


def stamp_product(source: Path, target: Path, seal: Seal) -> dict:
    doc = fitz.open(source)
    placements: list[str] = []
    expected: list[tuple[int, int, fitz.Rect, fitz.Rect]] = []
    tmp = target.with_suffix(".stamp.tmp")
    try:
        for index in range(doc.page_count):
            page = doc[index]
            rect, where = find_seal_rect(page, seal.width_pt, seal.height_pt)
            if rect is None:
                raise ValueError(f"第 {index + 1} 页{where}")
            # rect 是「人眼看到的」页面坐标；写着 /Rotate 的页（扫描件常见 90/180/270）
            # 在 PDF 内部坐标里是横过来的，insert_image 要的是内部坐标，得倒回去。
            # 不倒回去章会歪着贴在纸外面（旋转过的检测报告页就是这样出错的）。
            target_rect = rect * page.derotation_matrix if page.rotation else rect
            media = fitz.Rect(page.mediabox)
            if not _inside(target_rect, media):
                raise ValueError(f"第 {index + 1} 页盖章位置超出页面范围")
            xref = page.insert_image(target_rect, stream=seal.data, overlay=True)
            placements.append(where)
            expected.append((index + 1, xref, fitz.Rect(target_rect), media))
        target.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(tmp), garbage=1, deflate=True)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    finally:
        doc.close()
    try:
        _verify_stamped(tmp, expected)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, target)
    return {"pages": len(expected), "placements": placements}


# --------------------------------------------------------------------------- 归档


ARCHIVE_HISTORY = "_历史"
INDEX_FIELDS = ["产品", "类型", "章名", "页数", "批次", "归档文件", "日期"]


def _index_path(workspace: Path) -> Path:
    return workspace / "归档" / "已完成文件" / "index.csv"


def _index_read(workspace: Path) -> list[dict]:
    path = _index_path(workspace)
    if not path.exists():
        return []
    try:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            return [row for row in csv.DictReader(fh)]
    except Exception:  # noqa: BLE001
        return []


def _index_update(workspace: Path, rows: list[dict]) -> None:
    """把新归档的行写进 index.csv（同「归档文件」的旧行替换掉）。"""
    if not rows:
        return
    path = _index_path(workspace)
    keep = {row["归档文件"] for row in rows}
    merged = [r for r in _index_read(workspace) if r.get("归档文件") not in keep] + rows
    merged.sort(key=lambda r: (str(r.get("产品", "")), str(r.get("类型", "")), str(r.get("章名", ""))))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=INDEX_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(merged)


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        cand = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def _old_batch_of(workspace: Path, relative: str) -> str:
    for row in _index_read(workspace):
        if str(row.get("归档文件", "")) == relative and row.get("批次"):
            return str(row["批次"])
    return ""


def _archive_flat(src_pdf: Path, dest_dir: Path, workspace: Path, batch: str, kind: str, seal: str) -> dict:
    """把一份 PDF 平铺进归档；同名旧件挪到 _历史\\<产品>\\<旧批次>_<类型>.pdf 再放新的。"""
    archive_root = workspace / "归档" / "已完成文件"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src_pdf.name
    if dest.exists():
        stem = src_pdf.stem
        tag = "合并" if kind == "合并" else seal
        old_batch = _old_batch_of(workspace, str(dest.relative_to(archive_root).as_posix())
                                  .replace("/", "\\"))
        if not old_batch or old_batch == "平铺":
            old_batch = datetime.fromtimestamp(dest.stat().st_mtime).strftime("%Y%m%d_%H%M%S")
        hist = archive_root / ARCHIVE_HISTORY / stem / f"{old_batch}_{tag}.pdf"
        hist = _unique_path(hist)
        hist.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dest), str(hist))
    shutil.move(str(src_pdf), str(dest))
    pages: int | str = ""
    try:
        with fitz.open(dest) as doc:
            pages = doc.page_count
    except Exception:  # noqa: BLE001
        pass
    return {
        "产品": dest.stem, "类型": kind, "章名": seal if kind == "盖章" else "",
        "页数": pages, "批次": batch,
        "归档文件": str(dest.relative_to(archive_root)), "日期": datetime.now().strftime("%Y-%m-%d"),
    }


def archive_batch(workspace: Path, batch: str, seal_name: str, include_merged: bool = True,
                  include_stamped: bool = True) -> list[str]:
    """归档：不再按批次建文件夹，直接平铺成 <产品>.pdf（见模块头注释）。"""
    archive_root = workspace / "归档" / "已完成文件"
    moved: list[str] = []
    rows: list[dict] = []

    if include_merged:
        src_dir = workspace / "合并完成" / batch
        if src_dir.is_dir():
            for pdf in sorted(src_dir.glob("*.pdf")):
                rows.append(_archive_flat(pdf, archive_root / "合并完成", workspace, batch, "合并", ""))
            moved.append(str((archive_root / "合并完成").relative_to(workspace)))
            try:
                src_dir.rmdir()
            except OSError:
                pass

    if include_stamped:
        src_dir = workspace / "已盖章的" / seal_name / batch
        if src_dir.is_dir():
            dest_dir = archive_root / "已盖章的" / seal_name
            for pdf in sorted(src_dir.glob("*.pdf")):
                rows.append(_archive_flat(pdf, dest_dir, workspace, batch, "盖章", seal_name))
            moved.append(str(dest_dir.relative_to(workspace)))
            try:
                src_dir.rmdir()
            except OSError:
                pass

    _index_update(workspace, rows)
    return moved


# --------------------------------------------------------------------------- 批次


@dataclass
class BatchReport:
    batch: str
    source: str
    workspace: str
    merged_ok: int = 0
    merged_failed: list = field(default_factory=list)
    stamped_ok: int = 0
    stamped_failed: list = field(default_factory=list)
    total_pages: int = 0
    archived: list = field(default_factory=list)
    elapsed: float = 0.0
    stages: list = field(default_factory=list)


def default_batch_name() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S") + "_资质整理"


def run(args) -> dict:
    started = time.time()
    source = Path(args.source).expanduser()
    workspace = Path(args.workspace).expanduser()
    if not source.is_dir():
        raise SystemExit(f"来源文件夹不存在：{source}")
    workspace.mkdir(parents=True, exist_ok=True)

    batch = args.batch or default_batch_name()
    stages = args.stage
    report = BatchReport(batch=batch, source=str(source), workspace=str(workspace), stages=stages.split(","))

    products = discover(source)
    if not products:
        raise SystemExit("来源文件夹里没有可合并的产品文件夹")

    merged_dir = workspace / "合并完成" / batch
    stamped_dir = workspace / "已盖章的" / args.seal_name / batch
    log(f"批次 {batch}：产品 {len(products)} 个，文件 {sum(len(p.files) for p in products)} 个")
    progress("discover", len(products), len(products), "")

    if "merge" in stages:
        progress("merge", 0, len(products), "")
        products = _merge_all(products, merged_dir, report, args.jobs)
    else:
        products = [p for p in products if (merged_dir / f"{p.name}.pdf").exists()]

    if "stamp" in stages:
        seal_path = resolve_seal(args.seal, workspace)
        seal = load_seal(seal_path, args.seal_width_mm)
        log(f"印章 {args.seal_name}（{seal_path.name}）可见章体宽度 {args.seal_width_mm}mm")
        progress("stamp", 0, len(products), "")
        _stamp_all(products, merged_dir, stamped_dir, seal, report, args.jobs)

    if "archive" in stages:
        report.archived = archive_batch(workspace, batch, args.seal_name,
                                       include_merged="merge" in stages or merged_dir.exists(),
                                       include_stamped="stamp" in stages or stamped_dir.exists())

    report.elapsed = round(time.time() - started, 1)
    payload = {
        "batch": report.batch,
        "source": report.source,
        "workspace": report.workspace,
        "stages": report.stages,
        "merged_ok": report.merged_ok,
        "merged_failed": report.merged_failed,
        "stamped_ok": report.stamped_ok,
        "stamped_failed": report.stamped_failed,
        "total_pages": report.total_pages,
        "archived": report.archived,
        "elapsed_seconds": report.elapsed,
        "paths": {
            "merged": str(merged_dir),
            "stamped": str(stamped_dir),
            "archived_merged": str(workspace / "归档" / "已完成文件" / "合并完成"),
            "archived_stamped": str(workspace / "归档" / "已完成文件" / "已盖章的" / args.seal_name),
        },
    }
    _write_log(workspace, batch, payload)
    return payload


def _merge_all(products: list[Product], merged_dir: Path, report: BatchReport, jobs: int) -> list[Product]:
    merged_dir.mkdir(parents=True, exist_ok=True)

    def work(product: Product):
        target = merged_dir / f"{product.name}.pdf"
        staging = merged_dir / f".{product.name}.raw.pdf"
        try:
            info = merge_product(product, staging)
            a4 = normalize_a4(staging, target)
            staging.unlink(missing_ok=True)
            add_footers(target, product.name)
            return product, target, info, a4, None
        except Exception as exc:
            staging.unlink(missing_ok=True)
            detail = f"{type(exc).__name__}: {exc}"
            return product, target, None, None, detail

    done = 0
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for product, target, info, a4, error in pool.map(work, products):
            done += 1
            progress("merge", done, len(products), product.name)
            if error:
                report.merged_failed.append({"product": product.name, "reason": error})
            else:
                report.merged_ok += 1
                report.total_pages += info["pages"]
            if done % 10 == 0 or done == len(products):
                log(f"合并 {done}/{len(products)}")
    ok = [p for p in products if (merged_dir / f"{p.name}.pdf").exists()]
    return ok


def _stamp_all(products: list[Product], merged_dir: Path, stamped_dir: Path, seal: Seal,
               report: BatchReport, jobs: int) -> None:
    stamped_dir.mkdir(parents=True, exist_ok=True)

    def work(product: Product):
        source = merged_dir / f"{product.name}.pdf"
        target = stamped_dir / f"{product.name}.pdf"
        try:
            info = stamp_product(source, target, seal)
            return product, info, None
        except Exception as exc:
            target.unlink(missing_ok=True)
            return product, None, f"{type(exc).__name__}: {exc}"

    done = 0
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for product, info, error in pool.map(work, products):
            done += 1
            progress("stamp", done, len(products), product.name)
            if error:
                report.stamped_failed.append({"product": product.name, "reason": error})
            else:
                report.stamped_ok += 1
            if done % 10 == 0 or done == len(products):
                log(f"盖章 {done}/{len(products)}")
    return None


def _write_log(workspace: Path, batch: str, payload: dict) -> None:
    log_dir = workspace / "系统数据" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "qual-pipeline.log").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- 预览 / 状态


def preview(args) -> dict:
    doc = fitz.open(Path(args.pdf).expanduser())
    index = max(0, min(doc.page_count - 1, args.page - 1))
    pixmap = doc[index].get_pixmap(dpi=args.dpi)
    target = Path(args.out).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(target))
    pages = doc.page_count
    size = (round(doc[index].rect.width, 1), round(doc[index].rect.height, 1))
    doc.close()
    return {"path": str(target), "page": index + 1, "pages": pages, "size_pt": size}


def status(args) -> dict:
    workspace = Path(args.workspace).expanduser()
    archive = workspace / "归档" / "已完成文件"
    rows: dict[str, dict] = {}
    merged_root = archive / "合并完成"
    if merged_root.is_dir():
        for pdf in merged_root.glob("*.pdf"):
            rows.setdefault(pdf.stem, {"product": pdf.stem, "merged": False, "seals": []})["merged"] = True
    stamped_root = archive / "已盖章的"
    if stamped_root.is_dir():
        for seal_dir in sorted(stamped_root.iterdir(), key=lambda p: p.name):
            if not seal_dir.is_dir() or seal_dir.name.startswith(("_", ".")):
                continue
            for pdf in seal_dir.glob("*.pdf"):
                row = rows.setdefault(pdf.stem, {"product": pdf.stem, "merged": False, "seals": []})
                if seal_dir.name not in row["seals"]:
                    row["seals"].append(seal_dir.name)
    products = sorted(rows.values(), key=lambda r: (not r["merged"], r["product"]))
    log_path = workspace / "系统数据" / "logs" / "qual-pipeline.log"
    runs = []
    if log_path.exists():
        lines = log_path.read_text(encoding="utf-8").splitlines()
        for line in lines[-20:]:
            try:
                runs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return {
        "workspace": str(workspace),
        "archive_products": products[:20],
        "archive_product_count": len(products),
        "recent_runs": runs[-5:],
    }


# --------------------------------------------------------------------------- 替换某几页

def parse_page_spec(spec: str, total: int) -> list[int]:
    """"4-7" / "4,6" / "4-7,9" → 升序、去重、1 起始的页码；越界就报错。"""
    wanted: set[int] = set()
    for chunk in str(spec or "").replace("，", ",").replace("、", ",").replace("－", "-").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            start, _, end = chunk.partition("-")
            a, b = int(start), int(end)
            if a > b:
                a, b = b, a
            wanted.update(range(a, b + 1))
        else:
            wanted.add(int(chunk))
    if not wanted:
        raise ValueError("没填要替换的页码")
    bad = [n for n in sorted(wanted) if n < 1 or n > total]
    if bad:
        raise ValueError(f"页码超出范围：这份 PDF 只有 {total} 页（填了 {bad}）")
    return sorted(wanted)


def same_name_copies(workspace: Path, name: str) -> list[dict]:
    """归档里所有同名 PDF；在「已盖章的/<章名>/」下面的记下用哪枚章。"""
    archive = workspace / "归档"
    found: list[dict] = []
    if not archive.is_dir():
        return found
    for dirpath, dirs, files in os.walk(archive):
        # 跳过 . 开头和 _开头的（_历史 / _旧目录 / _superseded 都别再当同步目标）
        dirs[:] = [d for d in dirs if not d.startswith((".", "_"))]
        if name not in files:
            continue
        path = Path(dirpath) / name
        try:
            parts = path.relative_to(archive).parts
        except ValueError:
            continue
        sealed, seal_name = False, ""
        if "已盖章的" in parts:
            idx = parts.index("已盖章的")
            seal_name = parts[idx + 1] if idx + 1 < len(parts) else ""
            sealed = bool(seal_name)
        found.append({"path": str(path), "relative": str(path.relative_to(archive)),
                      "sealed": sealed, "seal": seal_name})
    found.sort(key=lambda item: (item["sealed"], item["relative"]))
    return found


def build_replaced_merged(base: Path, old_pages: list[int], new_file: Path, out_path: Path) -> dict:
    """旧件去掉 old_pages（1 起始），在原位置插入新文件（先归一成 A4）。"""
    work = out_path.parent
    normalized_new = work / (out_path.stem + ".new.pdf")
    info = normalize_a4(new_file, normalized_new)

    src = fitz.open(base)
    new = fitz.open(normalized_new)
    out = fitz.open()
    dropped = set(old_pages)
    inserted = False
    try:
        for index in range(src.page_count):
            number = index + 1
            if number in dropped:
                if not inserted:
                    out.insert_pdf(new)
                    inserted = True
                continue
            out.insert_pdf(src, from_page=index, to_page=index)
        if not inserted:  # 页码全空不会到这里，稳妥起见
            out.insert_pdf(new)
        out.save(str(out_path), deflate=True)
        pages = out.page_count
    finally:
        out.close()
        src.close()
        new.close()
        normalized_new.unlink(missing_ok=True)
    return {"pages": pages, "new_pages": info["pages"], "new_adjusted": info["adjusted"]}


def replace_pages(args) -> dict:
    """替换一份 PDF 的若干页，并把归档里同名的合并件/各章盖章件一起同步。"""
    file = Path(args.file).expanduser()
    if not file.is_file():
        raise SystemExit(f"这份 PDF 不存在：{file}")
    new_file = Path(args.new_file).expanduser()
    if not new_file.is_file():
        raise SystemExit(f"新文件不存在：{new_file}")
    workspace = Path(args.workspace).expanduser()
    if not workspace.is_dir():
        raise SystemExit(f"工作区不存在：{workspace}")

    with fitz.open(file) as probe:
        total = probe.page_count
    old_pages = parse_page_spec(args.pages, total)
    with fitz.open(new_file) as probe_new:
        if probe_new.needs_pass:
            raise SystemExit("新文件加密，读不了")
        new_count = probe_new.page_count

    copies = same_name_copies(workspace, file.name)
    with fitz.open(file) as probe_file:
        file_texts = [probe_file[i].get_text().strip() for i in range(probe_file.page_count)]

    # 同名件不一定是同一份东西：页数不对、或「保留下来的页」文字对不上，就跳过；被换掉的
    # 那几页本来就是新旧报告不同，不参与比较
    dropped = set(old_pages)
    kept_file_texts = [t for i, t in enumerate(file_texts) if (i + 1) not in dropped]
    for target in copies:
        target["pages"] = 0
        target["match"] = True
        target["note"] = ""
        try:
            with fitz.open(target["path"]) as probe:
                target["pages"] = probe.page_count
                texts = [probe[i].get_text().strip() for i in range(probe.page_count)]
            if target["pages"] != total:
                target["match"] = False
                target["note"] = f"页数 {target['pages']} 和你给的这份（{total} 页）不一样"
            else:
                kept = [t for i, t in enumerate(texts) if (i + 1) not in dropped]
                if kept != kept_file_texts:
                    target["match"] = False
                    target["note"] = "保留的页文字和你给的这份不一致"
        except Exception as exc:
            target["match"] = False
            target["note"] = f"读不了：{type(exc).__name__} {exc}"

    # 拼新内容要干净的底稿：优先用「对得上、没盖章」的那份，否则拿你给的这份
    base = file
    for copy in copies:
        if not copy["sealed"] and copy.get("match"):
            base = Path(copy["path"])
            break

    payload = {
        "ok": True,
        "applied": False,
        "file": str(file),
        "page_count": total,
        "pages": old_pages,
        "new_file": str(new_file),
        "new_pages": new_count,
        "result_pages": total - len(old_pages) + new_count,
        "base": str(base),
        "workspace": str(workspace),
        "targets": copies or [{"path": str(file), "relative": file.name, "sealed": False, "seal": ""}],
        "backup": "",
        "done": [],
        "failed": [],
    }
    if not args.apply:
        return payload

    staging = workspace / "系统数据" / "temp" / f"replace-{time.strftime('%Y%m%d_%H%M%S')}"
    staging.mkdir(parents=True, exist_ok=True)
    merged = staging / f"{file.stem}.merged.pdf"
    built = build_replaced_merged(base, old_pages, new_file, merged)
    # 换进来的新页也要有页脚（保留的旧页本来就有；页码按新总页数写）
    insert_at = min(old_pages)
    add_footers(merged, file.stem, total=built["pages"],
                pages=range(insert_at, insert_at + built["new_pages"]))

    backup_root = workspace / "系统数据" / "替换备份" / f"{time.strftime('%Y%m%d_%H%M%S')}_{file.stem}"
    seals: dict[str, Seal] = {}
    for target in payload["targets"]:
        path = Path(target["path"])
        try:
            if target.get("match") is False:
                raise ValueError(target.get("note") or "内容不一致，跳过")
            if path.exists():
                saved = backup_root / str(target["relative"]).replace("\\", "__").replace("/", "__")
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, saved)
            path.parent.mkdir(parents=True, exist_ok=True)
            if target["sealed"]:
                seal_name = target["seal"]
                if seal_name not in seals:
                    seals[seal_name] = load_seal(resolve_seal(seal_name, workspace), args.seal_width)
                stamp_product(merged, path, seals[seal_name])
            else:
                shutil.copy2(merged, path)
            with fitz.open(path) as check:
                actual = check.page_count
            if actual != built["pages"]:
                raise ValueError(f"写完后页数不对：{actual}，应为 {built['pages']}")
            target["action"] = "重新盖章" if target["sealed"] else "直接替换"
            target["pages"] = actual
            payload["done"].append(target)
        except Exception as exc:
            target["error"] = f"{type(exc).__name__}: {exc}"
            payload["failed"].append(target)

    payload["applied"] = bool(payload["done"])
    payload["backup"] = str(backup_root)
    payload["result_pages"] = built["pages"]
    payload["new_adjusted"] = built["new_adjusted"]
    staging_cleanup = True
    if staging_cleanup:
        try:
            merged.unlink(missing_ok=True)
            staging.rmdir()
        except OSError:
            pass
    return payload


# --------------------------------------------------------------------------- 逐页出图（给面板预览 / 给模型认页）

def page_images(args) -> dict:
    doc = fitz.open(Path(args.pdf).expanduser())
    target = Path(args.out).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    try:
        for index in range(doc.page_count):
            page = doc[index]
            width_pt = max(1.0, page.rect.width)
            zoom = float(args.width) / width_pt
            pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            try:
                stream = pixmap.tobytes("jpeg", jpg_quality=72)
            except TypeError:
                stream = pixmap.tobytes("jpeg")
            name = target / f"p{index + 1:03d}.jpg"
            name.write_bytes(stream)
            files.append(str(name))
        return {"pages": doc.page_count, "files": files,
                "texts": [doc[i].get_text().strip()[:120].replace("\n", " ")
                          for i in range(doc.page_count)]}
    finally:
        doc.close()


# --------------------------------------------------------------------------- 批量补页脚


def _short_error(exc: Exception) -> str:
    text = " ".join(str(exc).split())
    if len(text) > 160:
        text = text[:157] + "..."
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def discover_refooter_files(workspace: Path, keyword: str = "", limit: int = 0) -> list[Path]:
    """只扫归档下「合并完成」「已盖章的」两个根里的 PDF。"""
    archive = workspace / "归档" / "已完成文件"
    roots = [archive / "合并完成", archive / "已盖章的"]
    files: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() == ".pdf":
                files.append(path)
    files.sort(key=lambda p: (str(p).lower(), str(p)))
    if keyword:
        needle = keyword.lower()
        files = [p for p in files if needle in str(p).lower()]
    if limit and limit > 0:
        files = files[:limit]
    return files


def _refooter_one(path: Path, apply: bool) -> tuple[str, str]:
    """返回 (状态, 错误)：状态为 already / updated / planned / failed。"""
    try:
        with fitz.open(path) as doc:
            if doc.needs_pass:
                raise ValueError("PDF 加密，无法读取")
            pages = doc.page_count
            if pages <= 0:
                raise ValueError("PDF 没有页面")
            for index in range(pages):
                if FOOTER_MARK_RE.search(doc[index].get_text()):
                    return "already", ""
        if not apply:
            return "planned", ""
        add_footers(path, path.stem, incremental=True)
        with fitz.open(path) as check:
            if check.needs_pass:
                raise ValueError("写完后无法读取（加密）")
            if check.page_count != pages:
                raise ValueError(f"写完后页数不对：{check.page_count}，应为 {pages}")
            for index in range(check.page_count):
                if not check[index].get_text().strip():
                    raise ValueError(f"写完后第 {index + 1} 页读不出文字")
        return "updated", ""
    except Exception as exc:
        return "failed", _short_error(exc)


def refooter(args) -> dict:
    started = time.time()
    workspace = Path(args.workspace).expanduser()
    if not workspace.is_dir():
        raise SystemExit(f"工作区不存在：{workspace}")
    apply = bool(args.apply)
    files = discover_refooter_files(workspace, getattr(args, "filter", ""),
                                    int(getattr(args, "limit", 0) or 0))
    total = len(files)
    already = 0
    updated = 0
    failed: list[dict] = []
    done = 0

    def work(path: Path):
        return path, _refooter_one(path, apply)

    jobs = max(1, int(getattr(args, "jobs", 4) or 4))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for path, (state, error) in pool.map(work, files):
            done += 1
            if state == "already":
                already += 1
            elif state in ("updated", "planned"):
                updated += 1
            else:
                failed.append({"path": str(path), "error": error})
            progress("refooter", done, total, path.name)
    return {
        "ok": True,
        "apply": apply,
        "workspace": str(workspace),
        "scanned": total,
        "already": already,
        "updated": updated,
        "failed": failed,
        "elapsed_seconds": round(time.time() - started, 3),
    }


# --------------------------------------------------------------------------- CLI


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="qual_engine")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="跑一个批次")
    run_parser.add_argument("--source", required=True)
    run_parser.add_argument("--workspace", required=True)
    run_parser.add_argument("--seal", required=True)
    run_parser.add_argument("--seal-name", required=True)
    run_parser.add_argument("--seal-width", dest="seal_width_mm", type=float, default=40.0)
    run_parser.add_argument("--batch", default="")
    run_parser.add_argument("--stage", default="merge,stamp,archive")
    run_parser.add_argument("--jobs", type=int, default=8)
    run_parser.add_argument("--out", default="")

    preview_parser = sub.add_parser("preview", help="渲染一页看效果")
    preview_parser.add_argument("--pdf", required=True)
    preview_parser.add_argument("--page", type=int, default=1)
    preview_parser.add_argument("--dpi", type=int, default=100)
    preview_parser.add_argument("--out", required=True)

    status_parser = sub.add_parser("status", help="看归档里有哪些批次")
    status_parser.add_argument("--workspace", required=True)

    replace_parser = sub.add_parser("replace", help="替换某份 PDF 的几页，并同步归档里的同名件")
    replace_parser.add_argument("--file", required=True, help="要改的那份 PDF（任意一份副本）")
    replace_parser.add_argument("--pages", required=True, help="要换掉的页码，如 4-7 或 4,6")
    replace_parser.add_argument("--new-file", dest="new_file", required=True, help="新文件")
    replace_parser.add_argument("--workspace", required=True)
    replace_parser.add_argument("--seal-width", dest="seal_width", type=float, default=40.0)
    replace_parser.add_argument("--apply", action="store_true", help="不加就只看计划，不动文件")

    pages_parser = sub.add_parser("pages", help="逐页导出小图（给面板预览 / 认页用）")
    pages_parser.add_argument("--pdf", required=True)
    pages_parser.add_argument("--out", required=True)
    pages_parser.add_argument("--width", type=int, default=460, help="输出图宽度（像素）")

    refooter_parser = sub.add_parser("refooter", help="批量给历史归档 PDF 补页脚")
    refooter_parser.add_argument("--workspace", required=True)
    refooter_parser.add_argument("--apply", action="store_true", help="不加就只看计划，不动文件")
    refooter_parser.add_argument("--jobs", type=int, default=4)
    refooter_parser.add_argument("--limit", type=int, default=0)
    refooter_parser.add_argument("--filter", default="")

    args = parser.parse_args(argv)
    if args.command == "run":
        payload = run(args)
    elif args.command == "preview":
        payload = preview(args)
    elif args.command == "replace":
        payload = replace_pages(args)
    elif args.command == "pages":
        payload = page_images(args)
    elif args.command == "refooter":
        payload = refooter(args)
    else:
        payload = status(args)

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.command not in ("preview", "pages") and getattr(args, "out", ""):
        # preview/pages 的 --out 是输出路径，别用结果 JSON 盖掉它
        Path(args.out).write_text(text, encoding="utf-8")
    print("RESULT " + json.dumps(payload, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        raise SystemExit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
