"""盖章自测：横竖底稿 × 0/90/180/270 度旋转页。

每种页面都画上「别人家的红章」和「二维码」：
- 程序挑的落点不能压到这两块；
- 章必须整枚落在纸内；
- 旧错法（旋转页不换算内部坐标）必须被自检拦住。

用法（在项目根目录）：
    python engine/selftest_rotate.py [印章图片路径]
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qual_engine as q  # noqa: E402


def build_page(path: Path, width: float, height: float, rotation: int) -> tuple[fitz.Rect, fitz.Rect]:
    """造一页像样的底稿：外框 + 几行字 + 别人家的红章 + 一块二维码。"""
    doc = fitz.open()
    page = doc.new_page(width=width, height=height)
    page.draw_rect(fitz.Rect(36, 36, width - 36, height - 36), color=(0.6, 0.6, 0.6), width=1)
    for index in range(9):
        page.insert_text((60, 80 + index * 24), "检测报告 TEST REPORT  JX-2026-0001", fontsize=9,
                         color=(0.1, 0.1, 0.1))
    red_block = fitz.Rect(width - 190, height - 170, width - 100, height - 80)
    page.draw_rect(red_block, color=(0.85, 0.1, 0.1), fill=(0.85, 0.1, 0.1), width=0)
    dark_block = fitz.Rect(60, height - 190, 132, height - 118)
    page.draw_rect(dark_block, color=(0, 0, 0), fill=(0, 0, 0), width=0)
    page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return red_block, dark_block


def main() -> int:
    default_ws = Path(r"D:\资质整理平台-0.1.22\工作区")
    seal_path = Path(sys.argv[1]) if len(sys.argv) > 1 else q.resolve_seal("广供检测电子章", default_ws)
    seal = q.load_seal(seal_path, 40.0)
    failures: list[str] = []
    total = 0
    with tempfile.TemporaryDirectory(prefix="stamp-selftest-") as td:
        work = Path(td)
        for base_name, width, height in (("竖版底稿", 595.3, 841.9), ("横版底稿", 841.9, 595.3)):
            for rotation in (0, 90, 180, 270):
                total += 1
                label = f"{base_name} /Rotate {rotation}"
                source = work / f"src_{width:.0f}_{rotation}.pdf"
                target = work / f"out_{width:.0f}_{rotation}.pdf"
                red_block, dark_block = build_page(source, width, height, rotation)
                probe = fitz.open(source)
                page = probe[0]
                matrix = page.rotation_matrix
                red_seen = red_block * matrix
                dark_seen = dark_block * matrix
                chosen, where = q.find_seal_rect(page, seal.width_pt, seal.height_pt)
                probe.close()
                if chosen is None:
                    failures.append(f"{label}: 找不到落点（{where}）")
                    continue
                if chosen.intersects(red_seen):
                    failures.append(f"{label}: 落点压到别人家的红章（{where}）")
                    continue
                if chosen.intersects(dark_seen):
                    failures.append(f"{label}: 落点压到二维码/条码（{where}）")
                    continue
                try:
                    result = q.stamp_product(source, target, seal)
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"{label}: 盖章失败 {exc}")
                    continue
                if result["pages"] != 1:
                    failures.append(f"{label}: 页数不对 {result['pages']}")
                    continue
                print(f"PASS  {label}: 落点 {where}，避开了红章和二维码，位置 {[round(v) for v in chosen]}")

        # 反例：按旧错法（旋转页不换算内部坐标）贴，自动自检必须拦住
        total += 1
        bad_src = work / "bad_src.pdf"
        build_page(bad_src, 841.9, 595.3, 270)
        doc = fitz.open(bad_src)
        page = doc[0]
        rect, _ = q.find_seal_rect(page, seal.width_pt, seal.height_pt)
        xref = page.insert_image(rect, stream=seal.data, overlay=True)  # 故意不乘 derotation_matrix
        expected = [(1, xref, fitz.Rect(rect), fitz.Rect(page.mediabox))]
        bad_out = work / "bad.pdf"
        doc.save(str(bad_out), garbage=1, deflate=True)
        doc.close()
        try:
            q._verify_stamped(bad_out, expected)
            failures.append("反例（旧错法）竟然通过了自检")
        except ValueError as exc:
            print(f"PASS  反例被拦住：{exc}")

    print(f"\n共 {total} 项，失败 {len(failures)} 项")
    for item in failures:
        print("FAIL ", item)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
