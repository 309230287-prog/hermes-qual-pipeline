"""资质流水线后端 —— Hermes 桌面插件的本地 API。

路由挂在 /api/plugins/qual-pipeline/ 下。真正的活由 engine/qual_engine.py 干
（纯 Python + PyMuPDF，与 DSH 版共用同一个内核文件，一行没改），这里只做四件事：
读状态、跑批次、看进度、管印章库。

约定：任何路由都不抛异常，失败一律折叠成 {"ok": false, "error": "..."}。
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

router = APIRouter()

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine" / "qual_engine.py"
DATA = ROOT / "data"
DATA.mkdir(parents=True, exist_ok=True)
JOBS_FILE = DATA / "jobs.json"
PY_CACHE_FILE = DATA / "engine_python.json"

DEFAULT_WORKSPACE = r"D:\资质整理平台-0.1.22\工作区"
DEFAULT_SEAL = "吉海湾章"
DEFAULT_WIDTH = 40.0
SEAL_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
PDF_EXTS = {".pdf"}
MAX_JOBS_KEPT = 20

# ---------------------------------------------------------------------------
# 子进程环境：必须把 Hermes 自己的 PYTHONPATH 摘掉，否则 3.14 的编译扩展
# 会被塞进另一个解释器的 sys.path，import 直接崩。
# ---------------------------------------------------------------------------


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _hidden_flags():
    """给子进程一个隐藏的 console：既不让黑窗口闪出来，也不让孙进程各开一窗。"""
    if os.name != "nt":
        return {}
    create_new_console = 0x00000010
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {"creationflags": create_new_console, "startupinfo": si}


# ---------------------------------------------------------------------------
# 引擎解释器：先探哪个 python 真能 import fitz/numpy/PIL，探到就缓存。
# ---------------------------------------------------------------------------


_PY_LOCK = threading.Lock()


def engine_python(force: bool = False) -> str:
    with _PY_LOCK:
        if not force:
            try:
                cached = json.loads(PY_CACHE_FILE.read_text("utf-8"))
                path = cached.get("python") or ""
                if path and Path(path).exists():
                    return path
            except Exception:
                pass

        candidates = [
            os.environ.get("HERMES_QUAL_PYTHON", ""),
            r"C:\Users\weis\AppData\Local\Programs\Python\Python314\python.exe",
            shutil.which("python3") or "",
            shutil.which("python") or "",
            sys.executable,
        ]
        tried = []
        for py in candidates:
            if not py or not Path(py).exists():
                continue
            try:
                probe = subprocess.run(
                    [py, "-c", "import fitz, numpy, PIL"],
                    capture_output=True, timeout=90, env=child_env(),
                    **_hidden_flags(),
                )
                tried.append((py, probe.returncode))
                if probe.returncode == 0:
                    PY_CACHE_FILE.write_text(
                        json.dumps({"python": py, "checked_at": time.time()},
                                   ensure_ascii=False), "utf-8")
                    return py
            except Exception as exc:  # 解释器坏了也继续试下一个
                tried.append((py, str(exc)))
        raise RuntimeError(
            "没有一个 Python 能 import fitz（PyMuPDF）。试过：" +
            "；".join(f"{p} -> {rc}" for p, rc in tried)
        )


# ---------------------------------------------------------------------------
# 工作区里的设置与印章库
# ---------------------------------------------------------------------------


def settings_path(workspace: Path) -> Path:
    return workspace / "系统数据" / "qual-pipeline.json"


def read_settings(workspace: Path) -> dict:
    try:
        raw = settings_path(workspace).read_text("utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_settings(workspace: Path, patch: dict) -> dict:
    target = settings_path(workspace)
    target.parent.mkdir(parents=True, exist_ok=True)
    next_value = {**read_settings(workspace), **patch}
    target.write_text(json.dumps(next_value, ensure_ascii=False, indent=2), "utf-8")
    return next_value


def seal_dir(workspace: Path) -> Path:
    return workspace / "系统数据" / "seals"


def list_seals(workspace: Path) -> list[dict]:
    folder = seal_dir(workspace)
    try:
        names = sorted(os.listdir(folder))
    except Exception:
        return []
    rows = []
    for name in names:
        file = folder / name
        if not file.is_file():
            continue
        if file.suffix.lower() not in SEAL_EXTS:
            continue
        rows.append({"name": file.stem, "file": name})
    return rows


def seal_file_by_name(workspace: Path, wanted: str) -> Path:
    wanted = (wanted or "").strip()
    if not wanted:
        raise FileNotFoundError("没给印章名")
    direct = Path(wanted)
    if direct.is_absolute() and direct.exists():
        return direct
    folder = seal_dir(workspace)
    for item in list_seals(workspace):
        if item["name"] == wanted:
            return folder / item["file"]
    raise FileNotFoundError(f"印章库里没有「{wanted}」")


def derive_seal_name(seal: str) -> str:
    raw = (seal or "").strip()
    if not raw:
        return "资质检测电子章"
    stem = Path(raw).stem if (Path(raw).suffix or os.sep in raw or "/" in raw) else raw
    return stem.strip() or "资质检测电子章"


# ---------------------------------------------------------------------------
# 归档批次列表（和平台同款目录结构）
# ---------------------------------------------------------------------------


def _count_pdfs(folder: Path) -> int:
    try:
        return sum(1 for n in os.listdir(folder)
                   if (folder / n).is_file() and (folder / n).suffix.lower() in PDF_EXTS)
    except Exception:
        return 0


def _subdirs(folder: Path) -> list[str]:
    try:
        return [n for n in os.listdir(folder) if (folder / n).is_dir()]
    except Exception:
        return []


def list_products(workspace: Path, limit: int = 15) -> list[dict]:
    """归档已改成按产品平铺：合并完成\\<产品>.pdf、已盖章的\\<章名>\\<产品>.pdf。"""
    root = workspace / "归档" / "已完成文件"
    rows: dict[str, dict] = {}

    merged = root / "合并完成"
    if merged.is_dir():
        for pdf in merged.glob("*.pdf"):
            row = rows.setdefault(pdf.stem, {"product": pdf.stem, "merged": False, "stamped": 0,
                                              "seals": [], "path": str(pdf), "mtime": 0.0})
            row["merged"] = True
            try:
                row["mtime"] = max(row["mtime"], pdf.stat().st_mtime)
            except OSError:
                pass

    stamped = root / "已盖章的"
    if stamped.is_dir():
        for seal in _subdirs(stamped):
            if seal.startswith(("_", ".")):
                continue
            folder = stamped / seal
            for pdf in folder.glob("*.pdf"):
                row = rows.setdefault(pdf.stem, {"product": pdf.stem, "merged": False, "stamped": 0,
                                                  "seals": [], "path": str(pdf), "mtime": 0.0})
                if seal not in row["seals"]:
                    row["seals"].append(seal)
                row["stamped"] = len(row["seals"])
                try:
                    row["mtime"] = max(row["mtime"], pdf.stat().st_mtime)
                except OSError:
                    pass

    out = sorted(rows.values(), key=lambda r: r["mtime"], reverse=True)[:limit]
    for row in out:
        row.pop("mtime", None)
    return out


# ---------------------------------------------------------------------------
# 目录扫描 / 位置 / 盘符
# ---------------------------------------------------------------------------


def count_products(folder: Path) -> dict:
    try:
        entries = list(os.scandir(folder))
    except Exception:
        return {"products": 0, "files": 0, "topPdfs": 0, "readable": False}
    products = 0
    files = 0
    top_pdfs = 0
    for entry in entries:
        if entry.is_file():
            if Path(entry.name).suffix.lower() in PDF_EXTS:
                top_pdfs += 1
            continue
        if not entry.is_dir():
            continue
        try:
            inner = os.listdir(entry.path)
            pdfs = sum(1 for n in inner if Path(n).suffix.lower() in PDF_EXTS)
            if pdfs:
                products += 1
            files += pdfs
        except Exception:
            continue
    return {"products": products, "files": files, "topPdfs": top_pdfs, "readable": True}


def _expand(value: str) -> str:
    if not value:
        return ""
    for key, val in os.environ.items():
        value = value.replace(f"%{key}%", val)
    return value


def registry_folders() -> dict:
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
        found = {}
        index = 0
        while True:
            try:
                name, value, _ = winreg.EnumValue(key, index)
            except OSError:
                break
            found[name.upper()] = value
            index += 1
        return found
    except Exception:
        return {}


def places() -> list[dict]:
    home = os.environ.get("USERPROFILE") or str(Path.home())
    reg = registry_folders()
    cands = [
        ("桌面", _expand(reg.get("DESKTOP", "")) or os.path.join(home, "Desktop")),
        ("下载", _expand(reg.get("{374DE290-123F-4565-9164-39C4925E467B}", ""))
         or os.path.join(home, "Downloads")),
        ("文档", _expand(reg.get("PERSONAL", "")) or os.path.join(home, "Documents")),
    ]
    out = []
    seen = set()
    for name, path in cands:
        if not path:
            continue
        full = os.path.normpath(path)
        low = full.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append({"name": name, "path": full})
    return out


_DRIVE_CACHE = {"at": 0.0, "list": []}


def drives() -> list[str]:
    if _DRIVE_CACHE["list"] and time.time() - _DRIVE_CACHE["at"] < 60:
        return _DRIVE_CACHE["list"]
    try:
        proc = subprocess.run(["fsutil", "fsinfo", "drives"], capture_output=True,
                              timeout=5, **_hidden_flags())
        text = (proc.stdout or b"").decode("gbk", "replace")
        found = sorted({piece.upper() for piece in
                        [w for w in text.replace("\r", " ").replace("\n", " ").split()
                         if len(w) == 2 and w[1] == ":"]})
        found = [f"{d}\\" for d in found]
    except Exception:
        found = []
    if not found:
        found = ["C:\\", "D:\\"]
    _DRIVE_CACHE.update({"at": time.time(), "list": found})
    return found


# ---------------------------------------------------------------------------
# 批次任务（后台跑引擎，逐行解析 PROGRESS / RESULT）
# ---------------------------------------------------------------------------


_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def _load_jobs() -> None:
    if _JOBS:
        return
    try:
        rows = json.loads(JOBS_FILE.read_text("utf-8"))
    except Exception:
        return
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("id"):
            if row.get("status") == "running":
                # 网关重启后残留的 running：进程早没了，标成中断
                row["status"] = "error"
                row["error"] = row.get("error") or "服务重启，这一批没跑完"
            _JOBS[row["id"]] = row


def _save_jobs() -> None:
    with _JOBS_LOCK:
        rows = sorted(_JOBS.values(), key=lambda j: j.get("started_at", 0), reverse=True)
        rows = rows[:MAX_JOBS_KEPT]
    try:
        JOBS_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass


def job_view(job: dict) -> dict:
    if not job:
        return {}
    keys = ("id", "status", "phase", "done", "total", "current", "started_at",
            "finished_at", "notes", "result", "error", "batch")
    return {k: job.get(k) for k in keys}


def _latest_job() -> dict | None:
    with _JOBS_LOCK:
        rows = sorted(_JOBS.values(), key=lambda j: j.get("started_at", 0), reverse=True)
    return rows[0] if rows else None


def _running_job() -> dict | None:
    with _JOBS_LOCK:
        for job in _JOBS.values():
            if job.get("status") == "running":
                return job
    return None


def _reader(job: dict, proc: subprocess.Popen) -> None:
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            if line.startswith("PROGRESS "):
                try:
                    step = json.loads(line[9:])
                    job["phase"] = step.get("phase") or job.get("phase")
                    job["done"] = step.get("done", job.get("done"))
                    job["total"] = step.get("total", job.get("total"))
                    job["current"] = step.get("current") or ""
                except Exception:
                    pass
            elif line.startswith("RESULT "):
                try:
                    job["result"] = json.loads(line[7:])
                except Exception:
                    pass
            else:
                job.setdefault("notes", []).append(line.strip())
                if len(job["notes"]) > 200:
                    job["notes"].pop(0)
    except Exception as exc:
        job.setdefault("notes", []).append(f"读输出失败：{exc}")
    finally:
        code = proc.wait()
        job["finished_at"] = time.time()
        if job.get("result"):
            job["status"] = "done"
            job["phase"] = "done"
        else:
            job["status"] = "error"
            tail = " / ".join((job.get("notes") or [])[-4:])
            job["error"] = job.get("error") or f"流水线没有返回结果（退出码 {code}）{tail}"
        _save_jobs()


def start_job(opts: dict) -> dict:
    if not ENGINE.exists():
        raise RuntimeError(f"流水线内核缺失：{ENGINE}")
    py = engine_python()

    job_id = f"q{int(time.time() * 1000):x}"
    job = {
        "id": job_id,
        "status": "running",
        "phase": "start",
        "done": 0,
        "total": 0,
        "current": "",
        "started_at": time.time(),
        "finished_at": 0,
        "notes": [],
        "result": None,
        "error": None,
        "batch": opts.get("batch") or "",
    }
    argv = [
        py, str(ENGINE), "run",
        "--source", opts["source_dir"],
        "--workspace", opts["workspace"],
        "--seal", opts["seal"],
        "--seal-name", opts["seal_name"],
        "--seal-width", str(opts["seal_width_mm"]),
        "--stage", opts["stage"],
        "--jobs", str(opts.get("jobs", 8)),
    ]
    if opts.get("batch"):
        argv += ["--batch", opts["batch"]]

    with _JOBS_LOCK:
        _JOBS[job_id] = job
    proc = subprocess.Popen(
        argv, cwd=str(ROOT), env=child_env(),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        **_hidden_flags(),
    )
    job["pid"] = proc.pid
    threading.Thread(target=_reader, args=(job, proc), daemon=True).start()
    _save_jobs()
    return job


# ---------------------------------------------------------------------------
# 原生目录选择框（后端弹 WinForms，前端拿绝对路径）
# ---------------------------------------------------------------------------

_PS_HEAD = (
    "$ErrorActionPreference='Stop';\n"
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;\n"
    "Add-Type -AssemblyName System.Windows.Forms | Out-Null;\n"
    "Add-Type -AssemblyName System.Drawing | Out-Null;\n"
    "Add-Type -TypeDefinition @'\n"
    "using System;\n"
    "using System.Windows.Forms;\n"
    "public class QualOwner : IWin32Window {\n"
    "  private IntPtr h;\n"
    "  public QualOwner(IntPtr handle) { h = handle; }\n"
    "  public IntPtr Handle { get { return h; } }\n"
    "}\n"
    "'@ -ReferencedAssemblies System.Windows.Forms;\n"
    "$ownHwnd = [IntPtr]::Zero;\n"
    "if ($env:QUAL_HWND) { try { $ownHwnd = [IntPtr][int64]$env:QUAL_HWND } catch { } };\n"
    "if ($ownHwnd -eq [IntPtr]::Zero) { foreach ($p in (Get-Process -Name Hermes -ErrorAction SilentlyContinue)) { if ($p.MainWindowHandle -ne 0) { $ownHwnd = $p.MainWindowHandle; break } } };\n"
    "if ($ownHwnd -ne [IntPtr]::Zero) { $owner = New-Object QualOwner($ownHwnd) } else { $owner = New-Object System.Windows.Forms.Form; $owner.TopMost = $true; $owner.ShowInTaskbar = $false; $owner.Show() };\n"
)

_PS_PICK_DIR = _PS_HEAD + (
    "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog;\n"
    "$dlg.Description = '选择待合并资料的文件夹';\n"
    "$dlg.ShowNewFolderButton = $true;\n"
    "if ($env:QUAL_INITIAL -and (Test-Path -LiteralPath $env:QUAL_INITIAL)) "
    "{ $dlg.SelectedPath = $env:QUAL_INITIAL };\n"
    "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) "
    "{ Write-Output $dlg.SelectedPath }\n"
)


def _foreground_hwnd() -> int:
    try:
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _run_powershell(script: str, initial: str, hwnd: int | None = None):
    env = dict(os.environ)
    if initial:
        env["QUAL_INITIAL"] = initial
    env["QUAL_HWND"] = str(hwnd if hwnd is not None else _foreground_hwnd())
    proc = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                          capture_output=True, encoding="utf-8", errors="replace",
                          env=env, timeout=900, **_hidden_flags())
    return (proc.stdout or "").strip(), (proc.stderr or "").strip()


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class PickIn(BaseModel):
    initial: str | None = None


class RunIn(BaseModel):
    sourceDir: str
    workspace: str | None = None
    seal: str | None = None
    sealName: str | None = None
    sealWidthMm: float | None = None
    stage: str | None = None
    batch: str | None = None


class RevealIn(BaseModel):
    path: str
    workspace: str | None = None


class SealAddIn(BaseModel):
    name: str | None = None
    data: str
    workspace: str | None = None


class SealNameIn(BaseModel):
    name: str
    sealWidthMm: float | None = None
    workspace: str | None = None


def _workspace_of(raw: str | None) -> Path:
    return Path((raw or "").strip() or DEFAULT_WORKSPACE)


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/health")
def health():
    info = {"ok": True, "engine": str(ENGINE), "engine_exists": ENGINE.exists()}
    try:
        info["python"] = engine_python()
        info["engine_ready"] = True
    except Exception as exc:
        info["engine_ready"] = False
        info["python_error"] = str(exc)
    return info


@router.get("/state")
def state(workspace: str | None = None):
    try:
        ws = _workspace_of(workspace)
        saved = read_settings(ws)
        defaults = {
            "workspace": str(ws),
            "seal": saved.get("seal") or DEFAULT_SEAL,
            "sealName": saved.get("sealName") or "",
            "sealWidthMm": saved.get("sealWidthMm") or DEFAULT_WIDTH,
        }
        running = _running_job()
        latest = _latest_job()
        return {
            "ok": True,
            "workspace": str(ws),
            "sealDir": str(seal_dir(ws)),
            "seals": list_seals(ws),
            "batches": list_products(ws),
            "defaults": defaults,
            "running": job_view(running) if running else None,
            "latest": job_view(latest) if latest and latest.get("status") != "running" else None,
            "places": places(),
            "drives": drives(),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.get("/browse")
def browse(path: str | None = None):
    try:
        requested = (path or "").strip()
        if not requested:
            return {"ok": True, "path": "", "parent": "", "dirs": [], "products": 0,
                    "files": 0, "topPdfs": 0, "places": places(), "drives": drives()}
        folder = Path(requested).expanduser().resolve()
        if not folder.is_dir():
            return {"ok": False, "error": f"打不开这个文件夹：{folder}"}
        dirs = []
        try:
            for entry in os.scandir(folder):
                if entry.is_dir():
                    dirs.append({"name": entry.name, "path": entry.path})
        except Exception as exc:
            return {"ok": False, "error": f"打不开这个文件夹：{folder}（{exc}）"}
        dirs.sort(key=lambda d: d["name"].lower())
        parent = folder.parent
        counts = count_products(folder)
        return {"ok": True, "path": str(folder),
                "parent": "" if str(parent) == str(folder) else str(parent),
                "dirs": dirs, **counts}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/pick-dir")
def pick_dir(body: PickIn):
    try:
        out, err = _run_powershell(_PS_PICK_DIR, (body.initial or "").strip())
        if out:
            return {"ok": True, "path": out.splitlines()[0].strip()}
        return {"ok": False, "cancelled": True, "error": err[:300]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/run")
def run(body: RunIn):
    try:
        source = Path((body.sourceDir or "").strip())
        if not source.is_dir():
            return {"ok": False, "error": f"来源文件夹不存在：{source}"}
        running = _running_job()
        if running:
            return {"ok": False, "error": f"上一批还在跑（{running.get('id')}），等它跑完再开。"}
        ws = _workspace_of(body.workspace)
        seal = (body.seal or "").strip() or DEFAULT_SEAL
        width = float(body.sealWidthMm or DEFAULT_WIDTH)
        if not 10 <= width <= 100:
            return {"ok": False, "error": "章体宽度只能填 10–100 毫米"}
        seal_name = (body.sealName or "").strip() or derive_seal_name(seal)
        stage = body.stage or "merge,stamp,archive"
        job = start_job({
            "source_dir": str(source),
            "workspace": str(ws),
            "seal": seal,
            "seal_name": seal_name,
            "seal_width_mm": width,
            "stage": stage,
            "batch": (body.batch or "").strip(),
        })
        return {"ok": True, "job": job_view(job)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.get("/progress")
def progress(job: str | None = None):
    try:
        with _JOBS_LOCK:
            found = _JOBS.get(job or "")
        if not found:
            latest = _latest_job()
            return {"ok": True, "job": job_view(latest) if latest else None}
        return {"ok": True, "job": job_view(found)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/reveal")
def reveal(body: RevealIn):
    try:
        raw = (body.path or "").strip()
        if not raw:
            return {"ok": False, "error": "没给路径"}
        target = Path(raw)
        if not target.is_absolute():
            target = _workspace_of(body.workspace) / raw
        if not target.exists():
            return {"ok": False, "error": f"路径不存在：{target}"}
        if target.is_dir():
            os.startfile(str(target))  # noqa: S606 - 打开资源管理器就是这个用途
        else:
            subprocess.Popen(["explorer", "/select,", str(target)])
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.get("/seal-image")
def seal_image(name: str = "", workspace: str | None = None):
    try:
        ws = _workspace_of(workspace)
        file = seal_file_by_name(ws, name)
        ext = file.suffix.lower()
        media = {".png": "image/png", ".webp": "image/webp", ".bmp": "image/bmp"}.get(
            ext, "image/jpeg")
        return Response(content=file.read_bytes(), media_type=media,
                        headers={"cache-control": "no-store"})
    except Exception as exc:
        return Response(content=json.dumps({"ok": False, "error": str(exc)},
                                           ensure_ascii=False).encode("utf-8"),
                        media_type="application/json", status_code=404)


@router.get("/seal-data")
def seal_data(name: str = "", workspace: str | None = None):
    """前端 <img> 用不了带鉴权的接口，这里直接把印章图折成 data URL。"""
    try:
        ws = _workspace_of(workspace)
        file = seal_file_by_name(ws, name)
        ext = file.suffix.lower()
        media = {".png": "image/png", ".webp": "image/webp", ".bmp": "image/bmp"}.get(
            ext, "image/jpeg")
        import base64
        payload = base64.b64encode(file.read_bytes()).decode("ascii")
        return {"ok": True, "name": file.stem, "dataUrl": f"data:{media};base64,{payload}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/seal-add")
def seal_add(body: SealAddIn):
    try:
        ws = _workspace_of(body.workspace)
        folder = seal_dir(ws)
        folder.mkdir(parents=True, exist_ok=True)
        data = (body.data or "").strip()
        if not data.startswith("data:image/"):
            return {"ok": False, "error": "印章必须是图片（png/jpg/webp/bmp）"}
        head, _, payload = data.partition(",")
        ext = "." + head.split("/")[1].split(";")[0].lower()
        if ext == ".jpeg":
            ext = ".jpg"
        if ext not in SEAL_EXTS:
            return {"ok": False, "error": f"不支持的图片格式：{ext}"}
        import base64
        raw = base64.b64decode(payload)
        name = (body.name or "").strip()
        stem = Path(name).stem if name else time.strftime("%Y%m%d_%H%M%S_印章")
        safe = "".join(ch for ch in stem if ch not in '\\/:*?"<>|').strip() or "印章"
        target = folder / f"{safe}{ext}"
        target.write_bytes(raw)
        saved = read_settings(ws)
        if not saved.get("seal"):
            write_settings(ws, {"seal": safe, "sealName": safe})
        return {"ok": True, "added": {"name": safe, "file": target.name},
                "seals": list_seals(ws)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/seal-delete")
def seal_delete(body: SealNameIn):
    try:
        ws = _workspace_of(body.workspace)
        file = seal_file_by_name(ws, body.name)
        trash = file.parent / "_已移除"
        trash.mkdir(parents=True, exist_ok=True)
        moved = trash / f"{time.strftime('%Y%m%d_%H%M%S')}_{file.name}"
        shutil.move(str(file), str(moved))
        saved = read_settings(ws)
        if saved.get("seal") == body.name:
            write_settings(ws, {"seal": "", "sealName": ""})
        return {"ok": True, "removed": file.stem, "seals": list_seals(ws)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/seal-default")
def seal_default(body: SealNameIn):
    try:
        ws = _workspace_of(body.workspace)
        name = (body.name or "").strip()
        if not name:
            return {"ok": False, "error": "缺少印章名"}
        seal_file_by_name(ws, name)
        patch = {"seal": name, "sealName": name}
        width = body.sealWidthMm
        if width is not None and 10 <= float(width) <= 100:
            patch["sealWidthMm"] = float(width)
        return {"ok": True, "defaults": write_settings(ws, patch)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 替换：认页（Hermes 视觉模型）/ 选文件 / 计划 / 执行
# ---------------------------------------------------------------------------

VISION_TAGS = ("4v", "vl", "vision")
VISION_HINT = ("营业执照", "食品生产许可证", "检测报告", "其他")


def _hermes_config() -> dict:
    try:
        import yaml
    except Exception:
        return {}
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "config.yaml"
    for path in (Path(os.environ.get("HERMES_CONFIG") or "x"), local,
                 Path.home() / ".hermes" / "config.yaml"):
        try:
            if path.is_file():
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data:
                    return data
        except Exception:
            continue
    return {}


def _resolve_secret(raw) -> str:
    text = str(raw or "").strip()
    if text.startswith("${") and text.endswith("}"):
        return os.environ.get(text[2:-1], "").strip()
    if text.startswith("env:"):
        return os.environ.get(text[4:], "").strip()
    return text


def _iter_providers(cfg: dict):
    for key in ("custom_providers", "providers"):
        obj = cfg.get(key)
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    yield item
        elif isinstance(obj, dict):
            for name, item in obj.items():
                if isinstance(item, dict):
                    merged = dict(item)
                    merged.setdefault("name", name)
                    yield merged


def vision_target() -> tuple[str, str, str]:
    """在 Hermes 自己的配置里找视觉模型（有 4v/vl/vision 字样的型号）。"""
    cfg = _hermes_config()
    found = []
    for prov in _iter_providers(cfg):
        base = str(prov.get("base_url") or prov.get("url") or "").strip().rstrip("/")
        key = _resolve_secret(prov.get("api_key"))
        if not base or not key:
            continue
        names = []
        models = prov.get("models")
        if isinstance(models, dict):
            names += [str(k) for k in models.keys()]
        elif isinstance(models, list):
            names += [str(item) for item in models]
        if prov.get("model"):
            names.append(str(prov["model"]))
        for name in names:
            low = name.lower()
            if any(tag in low for tag in VISION_TAGS):
                found.append((0 if "4v" in low else 1, base, key, name))
    if not found:
        raise RuntimeError("Hermes 配置里没找到视觉模型（需要一个型号带 4v / vl / vision）")
    found.sort(key=lambda item: item[0])
    _, base, key, name = found[0]
    return base, key, name


def _chat_vision(url: str, key: str, model: str, prompt: str, image_b64: str, timeout: int = 90) -> str:
    import urllib.request
    import urllib.error
    body = {
        "model": model,
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image_b64}},
            ],
        }],
    }
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST")
    # 国内接口直连更稳：绕开环境里的代理变量（WSL 那边留下的代理经常指向不通的端口）
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as resp:
            data = json.loads(resp.read(2_000_000).decode("utf-8", "replace"))
        return str(data["choices"][0]["message"]["content"])
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"视觉模型返回 HTTP {exc.code}：{detail[:200]}")
    except Exception as exc:
        raise RuntimeError(f"调视觉模型失败：{exc}")


def _classify_page(url: str, key: str, model: str, index: int, total: int,
                   image_b64: str, text_hint: str) -> str:
    prompt = (f"这是同一个 PDF 的第 {index}/{total} 页截图。请只回答这一页属于下面哪一类："
              "营业执照、食品生产许可证、检测报告、其他。"
              "（生产许可明细表、副本都算食品生产许可证；食品经营许可证也算食品生产许可证）"
              "只输出类别名，不要解释。")
    if text_hint:
        prompt += f" 该页能提取到的文字开头：{text_hint[:80]}"
    answer = _chat_vision(url, key, model, prompt, image_b64).strip().strip("。.!！")
    for kind in ("营业执照", "食品生产许可证", "检测报告"):
        if kind in answer:
            return kind
    if "食品" in answer and ("许可" in answer or "证" in answer):
        return "食品生产许可证"
    if "检测" in answer or "报告" in answer:
        return "检测报告"
    return "其他"


def _segments_of(kinds: list[str]) -> list[dict]:
    """把逐页结果合并成连续段：[{name, pages:[..]}]。"""
    segments: list[dict] = []
    for index, kind in enumerate(kinds, start=1):
        if kind == "其他":
            continue
        if segments and segments[-1]["name"] == kind and segments[-1]["pages"][-1] == index - 1:
            segments[-1]["pages"].append(index)
        else:
            segments.append({"name": kind, "pages": [index]})
    return segments


class ReplaceInspectIn(BaseModel):
    path: str
    workspace: str | None = None


class ReplacePlanIn(BaseModel):
    path: str
    pages: str
    newFile: str
    workspace: str | None = None


def _clean_path(raw: str) -> Path:
    text = (raw or "").strip().strip('"').strip("'").strip()
    if text.startswith("& "):
        text = text[2:].strip().strip('"')
    return Path(text).expanduser()


@router.post("/replace/inspect")
def replace_inspect(body: ReplaceInspectIn):
    try:
        file = _clean_path(body.path)
        if not file.is_file():
            return {"ok": False, "error": f"文件不存在：{file}"}
        if file.suffix.lower() != ".pdf":
            return {"ok": False, "error": "只支持 PDF"}
        py = engine_python()
        outdir = DATA / "tmp" / f"inspect-{time.strftime('%Y%m%d_%H%M%S')}"
        outdir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [py, str(ENGINE), "pages", "--pdf", str(file), "--out", str(outdir), "--width", "420"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=child_env(), timeout=300, **_hidden_flags(),
        )
        info = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("RESULT "):
                info = json.loads(line[len("RESULT "):])
                break
        if not info:
            return {"ok": False, "error": "引擎没能读取这份 PDF：" + ((proc.stderr or proc.stdout or "")[-300:])}
        import base64
        images = [Path(item).read_bytes() for item in info["files"]]
        thumbs = ["data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii") for raw in images]
        texts = info.get("texts") or [""] * info["pages"]
        kinds: list[str] = []
        model = ""
        vision_error = ""
        try:
            base, key, model = vision_target()
            url = base + "/chat/completions"
            from concurrent.futures import ThreadPoolExecutor

            def work(pair):
                idx, raw = pair
                return _classify_page(url, key, model, idx + 1, info["pages"],
                                      base64.b64encode(raw).decode("ascii"), texts[idx])

            with ThreadPoolExecutor(max_workers=4) as pool:
                kinds = list(pool.map(work, list(enumerate(images))))
        except Exception as exc:
            vision_error = str(exc)
            kinds = ["其他"] * info["pages"]
        return {
            "ok": True, "path": str(file), "name": file.name, "pages": info["pages"],
            "thumbs": thumbs, "kinds": kinds, "segments": _segments_of(kinds),
            "texts": texts, "model": model, "visionError": vision_error,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _run_replace_engine(body: ReplacePlanIn, apply: bool) -> dict:
    py = engine_python()
    file = _clean_path(body.path)
    new_file = _clean_path(body.newFile)
    if not file.is_file():
        return {"ok": False, "error": f"要改的 PDF 不存在：{file}"}
    if not new_file.is_file():
        return {"ok": False, "error": f"新文件不存在：{new_file}"}
    ws = _workspace_of(body.workspace)
    argv = [py, str(ENGINE), "replace", "--file", str(file), "--pages", str(body.pages or "").strip(),
            "--new-file", str(new_file), "--workspace", str(ws)]
    if apply:
        argv.append("--apply")
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=child_env(), timeout=900, **_hidden_flags())
    for line in (proc.stdout or "").splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[len("RESULT "):])
    tail = ((proc.stderr or "") + (proc.stdout or "")).strip()[-400:]
    return {"ok": False, "error": tail or "引擎没有返回结果"}


@router.post("/replace/plan")
def replace_plan(body: ReplacePlanIn):
    try:
        return _run_replace_engine(body, apply=False)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/replace/apply")
def replace_apply(body: ReplacePlanIn):
    try:
        running = _running_job()
        if running:
            return {"ok": False, "error": f"流水线正在跑（{running.get('id')}），等它跑完再替换。"}
        return _run_replace_engine(body, apply=True)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


_PS_PICK_FILE = _PS_HEAD + (
    "$dlg = New-Object System.Windows.Forms.OpenFileDialog;\n"
    "$dlg.Title = '选择 PDF 或图片';\n"
    "$dlg.Filter = 'PDF / 图片|*.pdf;*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff|所有文件|*.*';\n"
    "$dlg.Multiselect = $false;\n"
    "if ($env:QUAL_INITIAL -and (Test-Path -LiteralPath $env:QUAL_INITIAL)) "
    "{ $dlg.InitialDirectory = $env:QUAL_INITIAL };\n"
    "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) "
    "{ Write-Output $dlg.FileName }\n"
)


@router.post("/pick-file")
def pick_file(body: PickIn):
    try:
        initial = (body.initial or "").strip()
        if initial and Path(initial).exists():
            initial = str(Path(initial).parent if Path(initial).is_file() else Path(initial))
        out, err = _run_powershell(_PS_PICK_FILE, initial)
        if out:
            return {"ok": True, "path": out.splitlines()[0].strip()}
        return {"ok": False, "cancelled": True, "error": err[:300]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# 桌面壳的 IPC 调后端有 30 秒硬超时，弹框等人选文件肯定超时 —— 所以拆成
# 「先开框（马上返回 token）」+「前端轮询结果」，不让接口横在那里等。
_PICK_FILE_RESULTS: dict[str, dict] = {}
_PICK_FILE_LOCK = threading.Lock()


def _pick_file_worker(token: str, initial: str) -> None:
    try:
        out, err = _run_powershell(_PS_PICK_FILE, initial)
        picked = out.splitlines()[0].strip() if out else ""
        result = {"done": True, "path": picked, "error": "" if picked else (err[:200] or "没选文件")}
    except Exception as exc:
        result = {"done": True, "path": "", "error": f"{type(exc).__name__} {exc}"}
    with _PICK_FILE_LOCK:
        _PICK_FILE_RESULTS[token] = result


@router.post("/pick-file/start")
def pick_file_start(body: PickIn):
    try:
        initial = (body.initial or "").strip()
        if initial and Path(initial).exists():
            initial = str(Path(initial).parent if Path(initial).is_file() else Path(initial))
        token = f"{time.strftime('%H%M%S')}{secrets.token_hex(4)}"
        with _PICK_FILE_LOCK:
            _PICK_FILE_RESULTS[token] = {"done": False, "path": "", "error": ""}
        threading.Thread(target=_pick_file_worker, args=(token, initial), daemon=True, name="qp-pick-file").start()
        return {"ok": True, "token": token}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.get("/pick-file/result")
def pick_file_result(token: str = ""):
    with _PICK_FILE_LOCK:
        item = _PICK_FILE_RESULTS.get(token)
    if item is None:
        return {"ok": False, "error": "没有这个选文件任务（可能已过期）"}
    return {"ok": True, "done": bool(item.get("done")), "path": item.get("path") or "",
            "error": item.get("error") or ""}


# 剪贴板里是「复制的文件」（资源管理器 Ctrl+C / 右键复制）时，普通 <input> 粘不出路径，
# 这里直接问 Windows 要 FileDropList；没有文件就退回剪贴板文字。
_PS_CLIPBOARD_FILE = (
    "$ErrorActionPreference='Stop';\n"
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;\n"
    "Add-Type -AssemblyName System.Windows.Forms | Out-Null;\n"
    "$list = [System.Windows.Forms.Clipboard]::GetFileDropList();\n"
    "if ($list -and $list.Count -gt 0) { Write-Output ('FILE:' + $list[0]) }\n"
    "else { $t = [System.Windows.Forms.Clipboard]::GetText(); if ($t) { Write-Output ('TEXT:' + $t.Trim()) } }\n"
)


@router.post("/clipboard-file")
def clipboard_file():
    try:
        out, err = _run_powershell(_PS_CLIPBOARD_FILE, "")
        for line in (out or "").splitlines():
            text = line.strip()
            if text.startswith("FILE:"):
                return {"ok": True, "path": text[len("FILE:"):].strip(), "kind": "file"}
            if text.startswith("TEXT:"):
                value = text[len("TEXT:"):].strip()
                if value:
                    return {"ok": True, "path": value, "kind": "text"}
        return {"ok": False, "error": err[:300] or "剪贴板里没有文件"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
