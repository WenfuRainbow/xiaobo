"""无损将现有 XBF1 帧包批量转换为 XBF2（逐帧 XOR 差分 + zlib 压缩）以大幅瘦身。

用法::
    python tools/convert_xbf2.py --assets assets
"""

from __future__ import annotations

import argparse
import struct
import zlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xiaobo.frames import MAGIC_V2, _HEADER, _LENGTH, encode_xor_frames, load_pack  # noqa: E402


def convert_file(path: Path) -> tuple[int, int]:
    old_size = path.stat().st_size
    pack = load_pack(path, path.stem)
    frame_bytes = pack.width * pack.height * 4
    raw = pack._data
    diff = encode_xor_frames(raw, pack.count, frame_bytes)
    payload = zlib.compress(diff, 7)
    header = _HEADER.pack(MAGIC_V2, pack.count, pack.width, pack.height, 0)
    header += struct.pack("<%dH" % pack.count, *pack.durations)
    header += _LENGTH.pack(len(payload))
    new_bytes = header + payload
    if len(new_bytes) < old_size:
        path.write_bytes(new_bytes)
        return old_size, len(new_bytes)
    return old_size, old_size


def main() -> int:
    parser = argparse.ArgumentParser(description="将 assets/frames/*.xbf 无损转换为 XBF2 瘦身")
    parser.add_argument("--assets", default=str(ROOT / "assets"))
    args = parser.parse_args()
    frames_dir = Path(args.assets) / "frames"
    total_old = total_new = 0
    for p in sorted(frames_dir.glob("*.xbf")):
        o, n = convert_file(p)
        total_old += o
        total_new += n
        print("%-16s %6.1f KB -> %6.1f KB (%.0f%%)" % (p.stem, o / 1024, n / 1024, n * 100.0 / o))
    print(
        "TOTAL: %.1f MB -> %.1f MB (saved %.1f MB, %.0f%%)"
        % (
            total_old / (1024 * 1024),
            total_new / (1024 * 1024),
            (total_old - total_new) / (1024 * 1024),
            total_new * 100.0 / max(1, total_old),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
