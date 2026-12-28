"""refooter 自测：普通 A4 / /Rotate 90 / 已带页脚，全程只用临时目录。

用法（在项目根目录）：
    python engine/selftest_refooter.py
"""

from __future__ import annotations

import sys
import tempfile
from argparse import Namespace
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qual_engine as q  # noqa: E402


def make_normal(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for index in range(2):
        page = doc.new_page(width=q.A4_W, height=q.A4_H)
        page.insert_text((72, 72), f"普通 A4 第 {index + 1} 页", fontsize=12)
    doc.save(str(path))
    doc.close()


def make_rotated(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page(width=q.A4_W, height=q.A4_H)
    page.insert_text((72, 72), "旋转 90 度测试页", fontsize=12)
    page.set_rotation(90)
    doc.save(str(path))
    doc.close()


def make_already(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page(width=q.A4_W, height=q.A4_H)
    page.insert_text((72, 72), "已带页脚测试页", fontsize=12)
    doc.save(str(path))
    doc.close()
    q.add_footers(path, "测试件")


def page_count(path: Path) -> int:
    with fitz.open(path) as doc:
        return doc.page_count


def main() -> int:
    total = 0
    failures: list[str] = []

    def check(condition: bool, label: str, detail: str = "") -> None:
        nonlocal total
        total += 1
        if condition:
            print(f"PASS  {label}")
        else:
            text = f"{label}：{detail}" if detail else label
            failures.append(text)
            print(f"FAIL  {text}")

    with tempfile.TemporaryDirectory(prefix="refooter-selftest-") as td:
        work = Path(td)
        archive = work / "归档" / "已完成文件"
        normal = archive / "合并完成" / "批次A" / "测试件.pdf"
        rotated = archive / "合并完成" / "批次B" / "测试件.pdf"
        already = archive / "已盖章的" / "广供检测电子章" / "批次C" / "测试件.pdf"
        decoy = archive / "报告" / "测试件.pdf"

        make_normal(normal)
        make_rotated(rotated)
        make_already(already)
        make_normal(decoy)

        files = [normal, rotated, already]
        before_bytes = {path: path.read_bytes() for path in files}
        before_pages = {path: page_count(path) for path in files}
        decoy_bytes = decoy.read_bytes()

        dry = q.refooter(Namespace(workspace=str(work), apply=False, jobs=2, limit=0, filter=""))
        check(dry["apply"] is False, "dry-run 返回 apply=false")
        check(dry["scanned"] == 3, "dry-run 扫描数=3", str(dry))
        check(dry["already"] == 1, "dry-run 已带页脚=1", str(dry))
        check(dry["updated"] == 2, "dry-run 待更新=2", str(dry))
        check(not dry["failed"], "dry-run 无失败", str(dry["failed"]))
        for path in files:
            check(path.read_bytes() == before_bytes[path],
                  f"dry-run 文件字节不变 {path.relative_to(work)}")
        check(decoy.read_bytes() == decoy_bytes, "扫描范围外的文件不被碰")

        filt = q.refooter(Namespace(workspace=str(work), apply=False, jobs=2, limit=0, filter="批次B"))
        check(filt["scanned"] == 1, "--filter 只选中匹配文件", str(filt))
        lim = q.refooter(Namespace(workspace=str(work), apply=False, jobs=2, limit=1, filter=""))
        check(lim["scanned"] == 1, "--limit 只处理前 N 个", str(lim))

        applied = q.refooter(Namespace(workspace=str(work), apply=True, jobs=2, limit=0, filter=""))
        check(applied["scanned"] == 3, "apply 扫描数=3", str(applied))
        check(applied["already"] == 1, "apply 已带页脚=1", str(applied))
        check(applied["updated"] == 2, "apply 实际更新=2", str(applied))
        check(not applied["failed"], "apply 无失败", str(applied["failed"]))

        for path in files:
            check(page_count(path) == before_pages[path],
                  f"apply 后页数不变 {path.relative_to(work)}")
            with fitz.open(path) as doc:
                count = doc.page_count
                for index in range(count):
                    expected = q.footer_text(path.stem, index + 1, count)
                    text = doc[index].get_text()
                    check(expected in text, f"{path.relative_to(work)} 第 {index + 1} 页含页脚",
                          f"期望 {expected!r}，实际 {text!r}")

        check(already.read_bytes() == before_bytes[already], "已带页脚的那份字节不变")
        check(decoy.read_bytes() == decoy_bytes, "apply 后扫描范围外文件仍不变")

        with fitz.open(rotated) as doc:
            page = doc[0]
            rects = page.search_for(q.footer_text("测试件", 1, 1))
            seen = [r * page.rotation_matrix for r in rects]
            box = page.rect
            inside = bool(seen) and all(
                r.x0 >= box.x0 - 1 and r.x1 <= box.x1 + 1
                and r.y0 >= box.y0 - 1 and r.y1 <= box.y1 + 1
                for r in seen)
            check(inside, "/Rotate 90 页脚落在纸内",
                  f"page.rect={box}, rects={seen}")

        after_bytes = {path: path.read_bytes() for path in files}
        again = q.refooter(Namespace(workspace=str(work), apply=True, jobs=2, limit=0, filter=""))
        check(again["scanned"] == len(files), "复跑扫描数=文件数", str(again))
        check(again["already"] == len(files), "复跑全部 already", str(again))
        check(again["updated"] == 0, "复跑不再更新", str(again))
        check(not again["failed"], "复跑无失败", str(again["failed"]))
        for path in files:
            check(path.read_bytes() == after_bytes[path],
                  f"复跑文件字节不变 {path.relative_to(work)}")

    print(f"\n共 {total} 项，失败 {len(failures)} 项")
    for item in failures:
        print("FAIL ", item)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
