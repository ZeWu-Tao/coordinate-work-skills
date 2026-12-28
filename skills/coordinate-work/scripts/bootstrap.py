"""Find all three CLIs. Only 'install' downloads missing official binaries."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from http.client import HTTPException
from pathlib import Path

REPOS = {
    "multica": "multica-ai/multica",
    "lark-cli": "larksuite/cli",
    "dws": "DingTalk-Real-AI/dingtalk-workspace-cli",
}
WIN = os.name == "nt"
OS = platform.system().lower()
CPU = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(
    platform.machine().lower()
)
HOME = Path.home()
if WIN:
    DATA = Path(os.getenv("LOCALAPPDATA") or HOME / "AppData/Local")
elif OS == "darwin":
    DATA = HOME / "Library/Application Support"
else:
    DATA = HOME / ".local/share"
BIN = DATA / "coordinate-work/bin"


def filename(tool):
    return tool + (".exe" if WIN else "")


def locations(tool):
    binary = filename(tool)
    # Include GUI-launched shells whose PATH omits a package manager or desktop CLI.
    if tool == "multica":
        sub = Path("app.asar.unpacked/resources/bin") / binary
        if OS == "darwin":
            for p in [Path("/Applications"), HOME / "Applications"]:
                yield p / "Multica.app/Contents/Resources" / sub
        if WIN:
            for p in [DATA / "Programs", Path(os.environ.get("ProgramFiles", r"C:\Program Files"))]:
                yield p / "Multica/resources" / sub
        if OS == "linux":
            yield Path("/opt/Multica/resources") / sub
        yield HOME / ".multica/bin" / binary
    yield BIN / binary
    for d in os.get_exec_path():
        if d and Path(d).is_absolute() and Path(d).resolve() != Path.cwd().resolve():
            yield Path(d) / binary
    if not WIN:
        for p in (
            HOME / ".local/bin",
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
            HOME / ".npm-global/bin",
        ):
            yield p / binary
    elif tool != "multica":
        # Prefer the native executable inside global npm packages to cmd.exe shims.
        pkg = "@larksuite/cli" if tool == "lark-cli" else "dingtalk-workspace-cli"
        for directory in [
            Path(os.getenv("APPDATA") or HOME / "AppData/Roaming") / "npm",
            *(Path(d) for d in os.get_exec_path() if d and Path(d).is_absolute()),
        ]:
            yield directory / "node_modules" / pkg / "bin" / binary


def tool_env():
    env = os.environ.copy()
    if not WIN:
        env["PATH"] = os.pathsep.join(
            [
                *(p for p in os.get_exec_path() if os.path.isabs(p)),
                "/opt/homebrew/bin",
                "/usr/local/bin",
            ]
        )
    return env


def version(path, tool):
    try:
        p = subprocess.run(
            [str(path), "version" if tool == "multica" else "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=18,
            check=False,
            env=tool_env(),
        )
        s = (p.stdout + b"\n" + p.stderr).decode("utf8", "replace")
        m = re.search(
            r"(?im)^\s*" + re.escape(tool) + r"(?:\s+version)?\s+v?(\d+\.\d+\.\d+[\w.-]*)", s
        )
        if p.returncode == 0 and m:
            return m[1]
    except (OSError, subprocess.TimeoutExpired):
        pass


def inspect(tool):
    seen = set()
    for path in locations(tool):
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        v = version(path, tool)
        if v:
            return {"status": "ok", "path": str(path), "version": v}
    return {"status": "unusable" if seen else "missing"}


def find(tool):
    item = inspect(tool)
    if item["status"] != "ok":
        raise RuntimeError(f"{tool} 不可用，先检查 bootstrap.py check 的结果。")
    return item["path"]


def download(url, stream, cap):
    req = urllib.request.Request(url, headers={"User-Agent": "coordinate-work-bootstrap/1"})
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=55) as r:
        if not r.geturl().startswith("https://"):
            raise ValueError("下载跳转不安全")
        for chunk in iter(lambda: r.read(1024 * 512), b""):
            cap -= len(chunk)
            if cap < 0:
                raise ValueError("下载大小异常")
            digest.update(chunk)
            stream.write(chunk)
    return "sha256:" + digest.hexdigest()


def asset(tool, meta, os_name, arch):
    if os_name not in ("darwin", "windows", "linux") or arch not in ("arm64", "amd64"):
        raise ValueError("需核对该系统官方发行包")
    tag = meta["tag_name"]
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", tag) or meta.get("prerelease") or meta.get("draft"):
        raise ValueError("无法验证稳定版")
    v = tag.lstrip("v")
    prefix = {"multica": "multica-cli-" + v, "dws": "dws", "lark-cli": "lark-cli-" + v}[tool]
    suffix = ".zip" if os_name == "windows" else ".tar.gz"
    names = [f"{prefix}-{os_name}-{arch}{suffix}"]
    if tool == "multica":
        names.append(f"multica_{os_name}_{arch}{suffix}")
    for name in names:
        for a in meta["assets"]:
            url = f"https://github.com/{REPOS[tool]}/releases/download/{tag}/{name}"
            if (
                a["name"] == name
                and a["browser_download_url"] == url
                and re.fullmatch("sha256:[0-9a-f]{64}", a.get("digest") or "")
            ):
                return a
    raise ValueError("未找到匹配系统并带官方摘要的发行包")


def extract(package, target, binary, windows):
    # No extractall, paths, links, shell installer or unrelated bundled skills.
    with zipfile.ZipFile(package) if windows else tarfile.open(package, "r:gz") as archive:
        if windows:
            matches = [
                (m, m.file_size)
                for m in archive.infolist()
                if m.filename.split("/")[-1] == binary
                and not m.is_dir()
                and (m.external_attr >> 28) != 10
            ]
        else:
            matches = [
                (m, m.size) for m in archive if m.isfile() and m.name.split("/")[-1] == binary
            ]
        if len(matches) != 1 or not (0 < matches[0][1] < 300 * 1024 * 1024):
            raise ValueError("压缩包中的程序不唯一或尺寸异常")
        member = matches[0][0]
        with (
            archive.open(member) if windows else archive.extractfile(member) as src,
            target.open("xb") as out,
        ):
            shutil.copyfileobj(src, out)
        target.chmod(0o700)


def install(tool):
    info = inspect(tool)
    if info["status"] != "missing":
        return info
    try:
        BIN.mkdir(mode=0o700, parents=True, exist_ok=True)
        if BIN.is_symlink() or BIN.parent.is_symlink():
            raise ValueError("安装位置需核对")
        with tempfile.TemporaryDirectory(dir=BIN) as tmp:
            with tempfile.TemporaryFile() as buf:
                download(
                    f"https://api.github.com/repos/{REPOS[tool]}/releases/latest", buf, 4_000_000
                )
                buf.seek(0)
                item = asset(tool, json.load(buf), OS, CPU)
            package = Path(tmp) / "release"
            with package.open("xb") as out:
                actual = download(item["browser_download_url"], out, 160 * 1024 * 1024)
            if actual != item["digest"] or package.stat().st_size != item["size"]:
                raise ValueError("包大小或摘要不匹配")
            binary = filename(tool)
            staged = Path(tmp) / binary
            extract(package, staged, binary, WIN)
            if not version(staged, tool):
                raise ValueError("新程序版本检查失败")
            os.link(staged, BIN / binary)  # Atomic. Never replace an existing binary.
        return dict(inspect(tool), installed=True)
    except (
        OSError,
        HTTPException,
        ValueError,
        KeyError,
        TypeError,
        tarfile.TarError,
        zipfile.BadZipFile,
    ) as e:
        return {
            "status": "failed",
            "reason": (str(e) if type(e) is ValueError else type(e).__name__),
            "source": "https://github.com/" + REPOS[tool] + "/releases",
        }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["check", "install"])
    args = p.parse_args()
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        info = dict(zip(REPOS, pool.map(install if args.action == "install" else inspect, REPOS)))
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if any(r["status"] != "ok" for r in info.values()):
        sys.exit(2)


if __name__ == "__main__":
    main()
