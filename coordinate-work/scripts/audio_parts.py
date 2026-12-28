#!/usr/bin/env python3
"""Inspect or split a local recording. No recognition, network or upload."""

import argparse
import json
import math
import subprocess
from pathlib import Path

from local import output, run


def command(args):
    p = subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=300
    )
    if p.returncode:
        raise RuntimeError("音频读取失败，请检查音轨、容器和文件完整性。原件未改动。")
    return p.stdout


def inspect(path):
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name,sample_rate,channels:format=duration",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    if not info["streams"]:
        raise ValueError("没有可用音轨。")
    sec = float(info["format"]["duration"])
    if not math.isfinite(sec) or sec <= 0:
        raise ValueError("无法确定音频时长。")
    return {"seconds": sec, "audio": info["streams"][0]}


def split(source, dest, step, overlap):
    info = inspect(source)
    if not 0 <= overlap < step or step < 1:
        raise ValueError("分段秒数需大于重叠秒数。")
    if not dest:
        return info
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    pos, total = 0, info["seconds"]
    items = []
    while pos < total:
        end = min(pos + step, total)
        file = dest / f"part-{len(items) + 1:04d}.wav"
        command(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-n",
                "-protocol_whitelist",
                "file,pipe",
                "-ss",
                str(pos),
                "-i",
                str(source),
                "-t",
                str(end - pos),
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(file),
            ]
        )
        actual = inspect(file)["seconds"]
        if abs(actual - (end - pos)) > 0.75:
            raise RuntimeError("分段时长有偏差，核对原文件后再转写。")
        items.append({"file": file.name, "start_s": pos, "end_s": end, "actual_s": actual})
        if end >= total:
            break
        pos = end - overlap
    info.update(parts=items, overlap_s=overlap)
    (dest / "index.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return info


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("audio", type=Path)
    p.add_argument("--out", type=Path, help="新目录。省略则只查看音轨")
    p.add_argument("--seconds", type=int, default=600)
    p.add_argument("--overlap", type=int, default=3)
    a = p.parse_args()
    source = a.audio.resolve(strict=True)
    if not source.is_file():
        raise ValueError("需要本地音频文件。")
    output(split(source, a.out, a.seconds, a.overlap))


if __name__ == "__main__":
    run(main)
