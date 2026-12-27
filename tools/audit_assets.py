"""只读检查动作、透明边界、脚底和接缝。--prepare 构建独立的逐帧压缩资源目录。"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from xiaobo.actions import load_catalog
from xiaobo.bubbles import load_bubbles
from xiaobo.frames import digest, MAGIC_V3, _HEADER, _LENGTH, _TILE, load_pack, validate_action
from xiaobo.menu import build_pet_menu, iter_items


def write_tiles(pack, path):
    """每帧都是独立关键帧，保留原始尺寸、偏移、时长和所有通道。"""
    import struct

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        stream.write(_HEADER.pack(MAGIC_V3, pack.count, pack.width, pack.height, 0))
        stream.write(struct.pack(f"<{pack.count}H", *pack.durations))
        pos = stream.tell()
        stream.write(_LENGTH.pack(0))
        for i in range(pack.count):
            tile = pack.tile(i)
            data = zlib.compress(tile.pixels, 3)
            stream.write(_TILE.pack(*tile[:4], len(data)))
            stream.write(data)
        size = stream.tell()-pos-4
        stream.seek(pos)
        stream.write(_LENGTH.pack(size))


def geometry(action, pack):
    spec = action.spec
    loop = spec.get("loop") or spec.get("quiet")
    feet, edges, deltas = [], [], []
    first = prev = None
    for i in range(pack.count):
        alpha = bytes(pack.frame(i)[3::4])
        rows = pack.height
        w = pack.width
        if max(alpha[:w]+alpha[-w:]+alpha[::w]+alpha[w-1::w]) >= 128:
            edges.append(i)
        while rows and max(alpha[(rows-1)*w:rows*w]) < 128:
            rows -= 1
        if not rows:
            raise ValueError(f"{action.key} 第 {i} 帧没有主体")
        feet.append(pack.height-rows)
        if loop and loop[0] <= i <= loop[1]:
            if first is None:
                first = alpha
            else:
                deltas.append(sum(abs(a-b) for a, b in zip(prev, alpha)))
            prev = alpha
    ratio = 0.0
    if deltas:
        gap = sum(abs(a-b) for a, b in zip(first, prev))
        ratio = gap / max(1, statistics.median(deltas))
    return {"edge_frames": edges, "foot_range": [min(feet), max(feet)], "seam_ratio": round(ratio, 2)}


def audit(assets, prepare=None, *, inspect=True):
    catalog = load_catalog(assets)
    records = json.loads((assets/"actions.json").read_text(encoding="utf-8"))
    meta = {r["key"]: r for r in records}
    bubbles = load_bubbles(assets)
    ids = [item.id for item in iter_items(build_pet_menu(catalog, True, False))]
    if len(set(ids)) != len(ids):
        raise ValueError("菜单命令 ID 重复")
    if prepare:
        if prepare.resolve() == assets.resolve() or assets.resolve() in prepare.resolve().parents:
            raise ValueError("输出不能覆盖原始资源")
        prepare.mkdir(parents=True, exist_ok=True)
        for name in ("actions.json", "bubbles.bin", "behaviors.json", "xiaobo.ico"):
            shutil.copyfile(assets/name, prepare/name)
    report = {}
    hashes = {}
    for action in catalog:
        pack = load_pack(assets/action.file, action.key, compact=True)
        validate_action(action, pack)
        item = meta[action.key]
        if (item["frames"], item["duration_ms"]) != (pack.count, pack.total_ms):
            raise ValueError(f"{action.key} 帧数或时长与清单不符")
        if action.successor and not catalog.has(action.successor):
            raise ValueError(f"{action.key} 缺少后继 {action.successor}")
        if action.bubble and action.bubble not in bubbles:
            raise ValueError(f"{action.key} 气泡缺失")
        info = geometry(action, pack) if inspect else {}
        info["MiB"] = round(pack.memory_bytes/1048576, 2)
        report[action.key] = info
        if prepare:
            path = prepare/action.file
            write_tiles(pack, path)
            check = load_pack(path, action.key, compact=True)
            if (check.durations != pack.durations or
                    any(pack.tile(i) != check.tile(i) for i in range(pack.count))):
                raise ValueError(f"{action.key} 转换校验失败")
            hashes[action.key] = [digest(assets/action.file), digest(path)]
    if prepare:
        (prepare/"sources.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="另存至 build/optimized/assets")
    args = parser.parse_args()
    output = ROOT/"build/optimized/assets" if args.prepare else None
    results = audit(ROOT/"assets", output)
    for key, info in results.items():
        print(key, json.dumps(info))
    print("validated", len(results))
