"""把归档从「按批次建文件夹」迁移成「按产品平铺」。

迁移后结构：
    归档\\已完成文件\\合并完成\\<产品>.pdf
    归档\\已完成文件\\已盖章的\\<章名>\\<产品>.pdf
    归档\\已完成文件\\_历史\\<产品>\\<批次>_合并.pdf / <批次>_<章名>.pdf   （同产品旧版本）
    归档\\已完成文件\\已盖章的\\_旧目录\\<原来是章名但其实是遗留的目录>
    归档\\已完成文件\\index.csv

用法：
    python engine/migrate_flat_archive.py --workspace D:\\资质整理平台-0.1.22\\工作区            # 只看计划
    python engine/migrate_flat_archive.py --workspace D:\\资质整理平台-0.1.22\\工作区 --apply    # 真动
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import fitz

fitz.TOOLS.mupdf_display_errors(False)

HISTORY = "_历史"
LEGACY = "_旧目录"
RESERVED = {HISTORY, LEGACY, "_superseded", "cache", "config", "data", "logs", "runtime"}


def log(msg: str) -> None:
    print(msg, flush=True)


def seal_names(workspace: Path) -> set[str]:
    seals = workspace / "系统数据" / "seals"
    names = set()
    if seals.is_dir():
        for p in seals.iterdir():
            if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                names.add(p.stem)
    return names or {"广供检测电子章", "吉海湾章"}


def _uniq(path: Path) -> Path:
    """目标已存在时加 _2 _3 后缀，绝不覆盖。"""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while True:
        cand = path.with_name(f"{stem}_{n}{suffix}")
        if not cand.exists():
            return cand
        n += 1


def build_plan(workspace: Path) -> dict:
    root = workspace / "归档" / "已完成文件"
    seals = seal_names(workspace)
    actions: list[dict] = []

    merged_root = root / "合并完成"
    stamped_root = root / "已盖章的"

    # 1) 已盖章的 下非章名目录 → _旧目录
    legacy_names: list[str] = []
    if stamped_root.is_dir():
        for child in sorted(stamped_root.iterdir()):
            if not child.is_dir():
                continue
            if child.name in seals or child.name in {HISTORY, LEGACY}:
                continue
            legacy_names.append(child.name)
            actions.append({"action": "legacy", "src": str(child),
                            "dst": str(stamped_root / LEGACY / child.name)})

    # 2) 合并完成 批次目录 → 平铺 + _历史
    merged_flat = root / "合并完成"
    merged_files: list[tuple[Path, str, float]] = []   # (pdf, 批次目录名, mtime)
    if merged_flat.is_dir():
        for p in merged_flat.rglob("*.pdf"):
            rel = p.relative_to(merged_flat)
            if rel.parts[0] in RESERVED:
                continue
            # 已是平铺的也一起比：同产品保留最新那份（可能是老的批次件，也可能是已迁过的平铺件）
            batch = rel.parts[0] if len(rel.parts) > 1 else "平铺"
            merged_files.append((p, batch, p.stat().st_mtime))

    by_name: dict[str, list[tuple[Path, str, float]]] = defaultdict(list)
    for p, batch, mt in merged_files:
        by_name[p.name].append((p, batch, mt))
    for name, items in sorted(by_name.items()):
        items.sort(key=lambda t: (t[2], t[1]), reverse=True)
        keeper, batch, _ = items[0]
        dst_flat = merged_flat / name
        if keeper != dst_flat:
            actions.append({"action": "flatten", "src": str(keeper),
                            "dst": str(dst_flat), "batch": batch, "kind": "合并", "seal": ""})
        else:
            actions.append({"action": "keep", "src": str(keeper), "dst": str(dst_flat),
                            "batch": batch, "kind": "合并", "seal": ""})
        for old, obatch, _ in items[1:]:
            dst = root / HISTORY / Path(name).stem / f"{obatch}_合并.pdf"
            actions.append({"action": "history", "src": str(old), "dst": str(_uniq(dst)),
                            "batch": obatch, "name": Path(name).stem, "kind": "合并", "seal": ""})

    # 3) 已盖章的/<章名>/批次目录 → 平铺 + _历史
    for seal in sorted(seals):
        seal_dir = stamped_root / seal
        if not seal_dir.is_dir():
            continue
        buckets: dict[str, list[tuple[Path, str, float]]] = defaultdict(list)
        for p in seal_dir.rglob("*.pdf"):
            rel = p.relative_to(seal_dir)
            if rel.parts[0] in RESERVED:
                continue
            batch = rel.parts[0] if len(rel.parts) > 1 else "平铺"
            buckets[p.name].append((p, batch, p.stat().st_mtime))
        for name, items in sorted(buckets.items()):
            items.sort(key=lambda t: (t[2], t[1]), reverse=True)
            keeper, batch, _ = items[0]
            dst_flat = seal_dir / name
            if keeper != dst_flat:
                actions.append({"action": "flatten", "src": str(keeper),
                                "dst": str(dst_flat), "batch": batch, "kind": "盖章", "seal": seal})
            else:
                actions.append({"action": "keep", "src": str(keeper), "dst": str(dst_flat),
                                "batch": batch, "kind": "盖章", "seal": seal})
            for old, obatch, _ in items[1:]:
                dst = root / HISTORY / Path(name).stem / f"{obatch}_{seal}.pdf"
                actions.append({"action": "history", "src": str(old), "dst": str(_uniq(dst)),
                                "batch": obatch, "name": Path(name).stem, "kind": "盖章", "seal": seal})

    return {"root": str(root), "seals": sorted(seals), "legacy": legacy_names, "actions": actions}


def apply_plan(workspace: Path, plan: dict) -> dict:
    root = Path(plan["root"])
    done, errors = [], []
    for act in plan["actions"]:
        src, dst = Path(act["src"]), Path(act["dst"])
        try:
            if act["action"] == "keep":
                continue
            if not src.exists():
                act["skipped"] = "源已不在"
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            done.append(act)
        except Exception as exc:  # noqa: BLE001
            act["error"] = f"{type(exc).__name__}: {exc}"
            errors.append(act)

    # 清掉空批次目录（只删空目录，非空留着）
    removed_dirs = []
    for base in [root / "合并完成", root / "已盖章的"] + [root / "已盖章的" / s for s in plan["seals"]]:
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, topdown=False):
            d = Path(dirpath)
            if d == base or d.name in RESERVED or d.name == LEGACY or d.name == HISTORY:
                continue
            try:
                if not any(d.iterdir()):
                    d.rmdir()
                    removed_dirs.append(str(d))
            except OSError:
                pass
    return {"done": done, "errors": errors, "removed_dirs": removed_dirs}


def write_index(workspace: Path, plan: dict) -> int:
    root = Path(plan["root"])
    batch_of: dict[str, tuple[str, str, str]] = {}
    for act in plan["actions"]:
        if act["action"] in ("flatten", "keep"):
            batch = act.get("batch", "")
            if batch and batch != "平铺":
                batch_of[act["dst"]] = (batch, act["kind"], act.get("seal", ""))
    # 以前写过的 index 里已有批次信息的，别被「平铺」冲掉
    prev: dict[str, str] = {}
    old_index = root / "index.csv"
    if old_index.exists():
        try:
            with old_index.open(encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    if row.get("批次") and row["批次"] != "平铺":
                        prev[str(row.get("归档文件", ""))] = str(row["批次"])
        except Exception:  # noqa: BLE001
            prev = {}
    rows = []
    for sub, kind in (("合并完成", "合并"), ("已盖章的", "盖章")):
        base = root / sub
        if not base.is_dir():
            continue
        if kind == "合并":
            files = [p for p in base.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"]
        else:
            files = []
            for seal_dir in base.iterdir():
                if not seal_dir.is_dir() or seal_dir.name in RESERVED:
                    continue
                files += [p for p in seal_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"]
        for p in sorted(files, key=lambda x: x.name):
            rel_key = str(p.relative_to(root))
            batch, _, seal = batch_of.get(str(p), ("", kind, p.parent.name if kind == "盖章" else ""))
            if not batch:
                batch = prev.get(rel_key, "")
            try:
                with fitz.open(p) as doc:
                    pages = doc.page_count
            except Exception:  # noqa: BLE001
                pages = ""
            rows.append({
                "产品": p.stem,
                "类型": kind,
                "章名": seal,
                "页数": pages,
                "批次": batch or "平铺",
                "归档文件": str(p.relative_to(root)),
                "日期": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d"),
            })
    index = root / "index.csv"
    with index.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["产品", "类型", "章名", "页数", "批次", "归档文件", "日期"])
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    workspace = Path(args.workspace).expanduser()
    root = workspace / "归档" / "已完成文件"
    if not root.is_dir():
        print("找不到归档目录：" + str(root))
        return 2

    plan = build_plan(workspace)
    counts = defaultdict(int)
    for act in plan["actions"]:
        counts[act["action"]] += 1
    log(f"计划：平铺 {counts['flatten']} 份，进 _历史 {counts['history']} 份，"
        f"遗留目录 {counts['legacy']} 个（{', '.join(plan['legacy']) or '无'}）")

    if not args.apply:
        for act in plan["actions"][:15]:
            log(f"  [{act['action']}] {act['src']} -> {act['dst']}")
        log("（没带 --apply，只出计划，没动文件）")
        print("RESULT " + json.dumps({
            "ok": True, "apply": False, "flatten": counts["flatten"],
            "history": counts["history"], "legacy": counts["legacy"],
        }, ensure_ascii=False))
        return 0

    res = apply_plan(workspace, plan)
    n_index = write_index(workspace, plan)
    report_path = workspace / "系统数据" / f"归档平铺迁移_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps({
        "migrated": [{"src": a["src"], "dst": a["dst"], "action": a["action"]} for a in res["done"]],
        "errors": res["errors"], "removed_dirs": res["removed_dirs"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"完成：移动 {len(res['done'])} 个，失败 {len(res['errors'])} 个，删空目录 {len(res['removed_dirs'])} 个，"
        f"index.csv {n_index} 行；回滚清单 {report_path}")
    print("RESULT " + json.dumps({
        "ok": not res["errors"], "apply": True, "moved": len(res["done"]),
        "errors": res["errors"][:5], "removed_dirs": len(res["removed_dirs"]),
        "index_rows": n_index, "report": str(report_path),
    }, ensure_ascii=False))
    return 0 if not res["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
