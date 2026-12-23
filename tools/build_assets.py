"""把抽出的 720×720 白底帧烘焙成运行时资源（帧包、气泡、图标）。

运行时只需要 Python 标准库：不解码视频、不依赖 Pillow/numpy，切换动作不会闪黑帧。

用法（项目根目录）::

    python tools/build_assets.py --frames-root build/frames --out assets --jobs 6

输入：``--frames-root`` 下 24 个素材目录（如 ``01-idle``、``19-scratch-ear``），每个目录 96 张
``frame_0000.png`` ～ ``frame_0095.png``（见 ``tools/extract_frames.mjs``）。
输出（写入 ``--out``）::

    frames/<key>.xbf   预乘 BGRA 帧包（zlib 压缩），格式见 xiaobo/frames.py
    bubbles.bin        文字 → 预乘 BGRA 气泡条（JSON + base64 + zlib）
    xiaobo.ico         托盘/窗口图标
    actions.json       动作目录（含 frames / duration_ms）

抠像做法：
1. 按最暗通道把白底变透明（阈值与旧版一致），保留白毛；
2. 只在地面区域（画面下 22%）用亮度梯度（模糊半径 2.0）+ 低暖度（R-B 小，区别于带暖调的白毛）
   + 非暗色（深阴影不算候选，避免把阴影里的白爪填穿）的候选，从底边/左右边界漫水填充出
   整片白地面与浅/中投影，把白底与投影一起去掉；
3. 紧贴地面的一圈浅色中性边（猫与地面投影的过渡）也划入阴影，避免留下白色描边；
4. 用猫的轮廓生成局部接触阴影（不再铺满整行，避免出现横贯窗口的灰条）；
5. 对半透明边缘做去白底（un-premultiply），深色桌面上不带白边。
"""

from __future__ import annotations

import argparse
import base64
import json
import struct
import sys
import time
import zlib
from multiprocessing import Pool
from pathlib import Path
from typing import List, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xiaobo import texts  # noqa: E402
from xiaobo.actions import load_catalog  # noqa: E402

FRAME_W = 236
FRAME_H = 236
SRC_SIZE = 720
BUBBLE_W = 236
BUBBLE_H = 32
FRAME_MS = 42  # 24fps

# (key, 素材目录名, 标签, 气泡, 别名)
ACTIONS: Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...] = (
    ("idle", "01-idle", "端坐", "", ("待机", "坐下", "idle")),
    ("meow", "02-meow", "喵喵叫", "喵~", ("喵", "叫", "meow")),
    ("paw-wave", "03-paw-wave", "招手", "你好呀！", ("挥手", "打招呼", "wave")),
    ("stretch", "04-stretch", "伸懒腰", "伸个懒腰~", ("懒腰", "stretch")),
    ("wash-face", "05-wash-face", "洗脸", "洗洗脸…", ("洗把脸", "wash")),
    ("head-tilt", "06-head-tilt", "歪头", "嗯？", ("歪脑袋", "tilt")),
    ("kneading", "07-kneading", "踩奶", "踩奶中~", ("踩踩", "knead")),
    ("roll-over", "08-roll-over", "打滚", "打个滚儿~", ("滚", "roll")),
    ("pounce-play", "09-pounce-play", "扑玩", "扑！", ("扑", "扑过去", "pounce")),
    ("yawn", "10-yawn", "打哈欠", "哈啊…困了", ("哈欠", "yawn")),
    ("sleep-wake", "11-sleep-wake", "打盹", "Zzz…", ("睡", "睡觉", "打瞌睡", "sleep")),
    ("shake-head", "12-shake-head", "摇头", "甩甩头~", ("甩头", "shake")),
    ("making", "13-making-something", "捣鼓东西", "捣鼓点东西…", ("做事", "捣鼓", "making")),
    ("milestone", "14-milestone", "小成就", "完成一件！", ("成就", "完成", "milestone")),
    ("waking", "15-waking", "醒来", "睡醒啦~", ("起床", "睡醒", "wake")),
    ("working", "16-working", "忙一会儿", "忙一会儿…", ("工作", "忙", "work")),
    ("connecting", "17-connecting", "在线", "在线中~", ("连接", "上线", "connect")),
    ("waiting", "18-waiting", "等你一下", "等你一下~", ("等待", "等", "wait")),
    ("scratch-ear", "19-scratch-ear", "抓耳朵", "抓抓耳朵~", ("抓耳", "挠耳朵", "scratch")),
    ("sniff-camera", "20-sniff-camera", "凑近闻镜头", "凑近闻闻…", ("闻闻", "嗅", "sniff")),
    ("reach-paw", "21-reach-paw", "伸爪够镜头", "伸爪够一下~", ("伸爪", "够", "reach")),
    ("chase-tail", "22-chase-tail", "追尾巴", "追尾巴！", ("追尾", "尾巴", "chase")),
    ("loaf-rest", "23-loaf-rest", "趴下休息", "趴一会儿…", ("趴下", "休息", "loaf")),
    ("airplane-ears", "24-airplane-ears", "飞机耳", "飞机耳！", ("飞机耳", "耳朵", "airplane")),
)

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)


def _find_font() -> str:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return path
    raise RuntimeError("找不到中文字体（需要 msyhbd.ttc / msyh.ttc / simhei.ttf）")


# ---------------------------------------------------------------------------
# 抠像与接触阴影
# ---------------------------------------------------------------------------


def _smoothstep(edge0: float, edge1: float, x):
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _resize_f(channel: np.ndarray) -> np.ndarray:
    image = Image.fromarray(channel.astype(np.float32), mode="F")
    return np.asarray(image.resize((FRAME_W, FRAME_H), Image.LANCZOS))


def _flood_from_seeds(candidate: np.ndarray, seeds: np.ndarray) -> np.ndarray:
    """在 candidate 内从 seeds 做 4 邻域漫水填充（numpy 迭代扩张，够用且无额外依赖）。"""
    reach = seeds & candidate
    while True:
        grown = reach.copy()
        grown[1:, :] |= reach[:-1, :]
        grown[:-1, :] |= reach[1:, :]
        grown[:, 1:] |= reach[:, :-1]
        grown[:, :-1] |= reach[:, 1:]
        grown &= candidate
        if grown.sum() == reach.sum():
            return grown
        reach = grown


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    image = Image.fromarray((mask * 255).astype(np.uint8), mode="L")
    size = radius * 2 + 1
    return np.asarray(image.filter(ImageFilter.MaxFilter(size))) > 127


def extract_frame(src_path: Path) -> Image.Image:
    """720×720 白底帧 → 236×236 透明 RGBA 帧（直通 alpha）。"""
    im = Image.open(src_path).convert("RGB")
    if im.size != (SRC_SIZE, SRC_SIZE):
        im = im.resize((SRC_SIZE, SRC_SIZE), Image.LANCZOS)
    c = np.asarray(im, dtype=np.float32) / 255.0
    mn = c.min(axis=2)
    gray = c.mean(axis=2)
    height, width = mn.shape

    # 1) 最暗通道抠白底：白毛最暗通道低于 0.94，背景约 0.98
    key = 1.0 - _smoothstep(0.928, 0.964, mn)

    # 2) 地面区域：亮度梯度（先略模糊压噪声）+ 中性色 + 非暗色作为候选，从边界漫水填充。
    #    中性色用暖度 warm = R - B 判断：白毛多少带暖调，地面/投影为 0 或偏冷（<= 0），
    #    这样白色脚爪落在候选地面里也不会被漫水填穿（曾出现脚爪被整块填成透明洞）。
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    zone = _smoothstep(0.78, 0.86, y)
    in_floor_zone = y >= 0.78
    gray_u8 = Image.fromarray(np.clip(gray * 255.0, 0, 255).astype(np.uint8), mode="L")
    # 模糊半径 2.0：压掉毛发纹理，同时保留脚爪/腿与地面之间较柔和的边界（脚的轮廓梯度约 0.02~0.05）
    smooth_gray = np.asarray(gray_u8.filter(ImageFilter.GaussianBlur(2.0)), dtype=np.float32) / 255.0
    grad_y, grad_x = np.gradient(smooth_gray)
    grad = np.sqrt(grad_x * grad_x + grad_y * grad_y)
    warm = c[..., 0] - c[..., 2]
    flat = 1.0 - _smoothstep(0.012, 0.035, grad)
    neutral = 1.0 - _smoothstep(0.030, 0.055, warm)
    # 深阴影（mn 约 0.35~0.62）不再当候选：阴影里的白爪常和投影同色同亮度，
    # 漫水一旦进去就会把脚爪整块填成透明洞；留给原图的深阴影反而像自然投影。
    not_dark = _smoothstep(0.62, 0.74, mn)
    floor_candidate = (flat * neutral * not_dark * in_floor_zone) > 0.5
    seeds = np.zeros_like(floor_candidate, dtype=bool)
    seeds[-1, :] = True
    seeds[:, 0] = True
    seeds[:, -1] = True
    seeds &= in_floor_zone
    floor_bg = _flood_from_seeds(floor_candidate, seeds)

    # 3) 紧贴地面的一圈浅色中性边（猫与地面投影的过渡）改判为阴影，避免白色描边
    rim = _dilate(floor_bg, 5) & (~floor_bg) & in_floor_zone
    rim &= (warm < 0.045) & (mn > 0.30)
    rim &= (1.0 - _smoothstep(0.012, 0.035, grad)) > 0.35

    matte = key.copy()
    matte[floor_bg] = 0.0
    matte[rim] = 0.0

    # 4) 半透明边缘去白底（fg = (c - (1-a)*bg) / a），深色背景上无白边
    alpha_safe = np.maximum(key, 1e-4)[..., None]
    fg = np.clip((c - (1.0 - key[..., None]) * 0.985) / alpha_safe, 0.0, 1.0)
    fg = np.where(key[..., None] > 0.985, c, fg)

    # 5) 由剪影生成局部接触阴影：只在画面下方且贴近猫，不铺满整行
    silhouette = Image.fromarray(np.clip(matte * 255, 0, 255).astype(np.uint8), mode="L")
    blurred = silhouette.filter(ImageFilter.MaxFilter(11)).filter(ImageFilter.GaussianBlur(10))
    soft = np.asarray(blurred, dtype=np.float32) / 255.0
    shift = 8
    shifted = np.zeros_like(soft)
    shifted[shift:] = soft[:-shift]
    rim_soft = np.asarray(
        Image.fromarray((rim * 255).astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(2.0)),
        dtype=np.float32,
    ) / 255.0
    shadow = np.clip(shifted * zone * 0.5 + rim_soft * 0.7, 0.0, 1.0) * (1.0 - matte)

    shadow_color = np.array([0.07, 0.06, 0.08], dtype=np.float32)
    alpha = np.clip(matte + shadow, 0.0, 1.0)
    premultiplied = fg * matte[..., None] + shadow_color * shadow[..., None]

    # 6) 预乘后缩小到 236，边缘不带白边
    pre_small = np.stack([_resize_f(premultiplied[:, :, i]) for i in range(3)], axis=2)
    a_small = np.clip(_resize_f(alpha), 0.0, 1.0)
    safe = np.maximum(a_small, 1e-4)[..., None]
    rgb_small = np.clip(pre_small / safe, 0.0, 1.0)
    rgba = np.concatenate([rgb_small, a_small[..., None]], axis=2)
    rgba8 = np.clip(np.rint(rgba * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(rgba8, mode="RGBA")


def premultiply_bgra(rgba: Image.Image) -> bytes:
    """PIL RGBA（直通 alpha）→ 预乘 BGRA 字节，供 UpdateLayeredWindow 使用。"""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint16)
    alpha = arr[..., 3]
    rgb = (arr[..., :3] * alpha[..., None] + 127) // 255
    out = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    out[..., 0] = rgb[..., 2]
    out[..., 1] = rgb[..., 1]
    out[..., 2] = rgb[..., 0]
    out[..., 3] = alpha
    return out.tobytes()


# ---------------------------------------------------------------------------
# 帧包
# ---------------------------------------------------------------------------


def _build_pack(task: Tuple[str, str, str]) -> Tuple[str, int, int, int]:
    key, src_dir, out_file = task
    files = sorted(Path(src_dir).glob("frame_*.png"))
    if not files:
        raise RuntimeError("没有找到帧：%s" % src_dir)
    chunks: List[bytes] = []
    for path in files:
        chunks.append(premultiply_bgra(extract_frame(path)))
    raw = b"".join(chunks)
    count = len(chunks)
    expected = count * FRAME_W * FRAME_H * 4
    if len(raw) != expected:
        raise RuntimeError("帧数据长度异常：%s" % src_dir)
    payload = zlib.compress(raw, 6)
    header = struct.pack("<4sHHHH", b"XBF1", count, FRAME_W, FRAME_H, 0)
    header += struct.pack("<%dH" % count, *([FRAME_MS] * count))
    header += struct.pack("<I", len(payload))
    out_path = Path(out_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + payload)
    return key, count, count * FRAME_MS, out_path.stat().st_size


# ---------------------------------------------------------------------------
# 气泡与图标
# ---------------------------------------------------------------------------


def build_bubbles(catalog, out_path: Path, font_path: str) -> Tuple[int, int]:
    data = {}
    for text in bubble_texts(catalog):
        pixels = render_bubble(text, font_path)
        if len(pixels) != BUBBLE_W * BUBBLE_H * 4:
            raise RuntimeError("气泡像素长度异常：%s" % text)
        data[text] = base64.b64encode(zlib.compress(pixels, 9)).decode("ascii")
    raw = json.dumps(data, ensure_ascii=False, indent=1)
    out_path.write_text(raw, encoding="utf-8")
    return len(data), out_path.stat().st_size


def _draw_paw(draw: ImageDraw.ImageDraw, x: float, y: float, size: float, color) -> None:
    """在 (x, y) 处画一个 size×size 的爪印（坐标按 12 格设计）。"""

    def ell(u0: float, v0: float, u1: float, v1: float) -> None:
        draw.ellipse(
            [x + u0 * size / 12.0, y + v0 * size / 12.0, x + u1 * size / 12.0, y + v1 * size / 12.0],
            fill=color,
        )

    ell(2.4, 5.4, 9.6, 11.2)  # 掌垫
    ell(0.4, 3.0, 3.5, 6.5)  # 四个脚趾
    ell(3.0, 1.0, 6.2, 4.6)
    ell(6.0, 1.0, 9.2, 4.6)
    ell(8.7, 3.0, 11.8, 6.5)


def render_bubble(text: str, font_path: str) -> bytes:
    """把一句气泡文字绘制成 236×32 的预乘 BGRA 像素。"""
    scale = 4
    canvas_w, canvas_h = BUBBLE_W * scale, BUBBLE_H * scale
    font = ImageFont.truetype(font_path, 12 * scale)
    probe = ImageDraw.Draw(Image.new("RGBA", (16, 16), (0, 0, 0, 0)))
    text_w = probe.textlength(text, font=font)
    icon = 12 * scale
    gap = 5 * scale
    padx = 10 * scale
    pill_h = 26 * scale
    pill_w = min(int(padx * 2 + icon + gap + text_w), (BUBBLE_W - 4) * scale)
    x0 = (canvas_w - pill_w) // 2
    y0 = (canvas_h - pill_h) // 2
    radius = pill_h // 2

    fill_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d_fill = ImageDraw.Draw(fill_layer)
    d_fill.rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h], radius=radius, fill=(255, 251, 242, 242)
    )

    stroke_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d_stroke = ImageDraw.Draw(stroke_layer)
    d_stroke.rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h],
        radius=radius,
        outline=(226, 210, 192, 110),
        width=scale,
    )

    image = Image.alpha_composite(fill_layer, stroke_layer)
    draw = ImageDraw.Draw(image)
    ix = x0 + padx
    iy = y0 + (pill_h - icon) // 2
    _draw_paw(draw, ix, iy, icon, (217, 130, 84, 255))
    tx = ix + icon + gap
    draw.text((tx, canvas_h // 2), text, font=font, fill=(74, 59, 51, 255), anchor="lm")
    final = image.resize((BUBBLE_W, BUBBLE_H), Image.LANCZOS)
    return premultiply_bgra(final)


def bubble_texts(catalog) -> List[str]:
    """所有需要预渲染的气泡文字：动作气泡 + 临时提示。"""
    seen: List[str] = []
    for action in catalog:
        if action.bubble and action.bubble not in seen:
            seen.append(action.bubble)
    for name in sorted(dir(texts)):
        if name.startswith("FLASH_"):
            value = getattr(texts, name)
            if value not in seen:
                seen.append(value)
    return seen


def build_icon(out_path: Path) -> None:
    """托盘图标：透明背景上的橙色爪印，多尺寸 ico。"""
    size = 256
    ss = 4
    big = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    pad = 30 * ss
    _draw_paw(draw, pad, pad * 0.92, size * ss - pad * 2, (217, 130, 84, 255))
    icon = big.resize((size, size), Image.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    icon.save(
        out_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


def write_actions_json(out_dir: Path, counts: dict) -> None:
    meta = []
    for index, (key, _src, label, bubble, aliases) in enumerate(ACTIONS):
        frames, duration_ms = counts.get(key, (0, 0))
        meta.append(
            {
                "key": key,
                "num": index + 1,
                "file": "frames/%s.xbf" % key,
                "label": label,
                "bubble": bubble,
                "aliases": list(aliases),
                "frames": frames,
                "duration_ms": duration_ms,
            }
        )
    (out_dir / "actions.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    catalog = load_catalog(out_dir)  # 立即校验数量/分组/键
    return catalog


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="烘焙小波桌宠运行时资源")
    parser.add_argument("--frames-root", default=str(ROOT / "build" / "frames"))
    parser.add_argument("--out", default=str(ROOT / "assets"))
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--only", nargs="*", default=None, help="只重建指定动作 key（调试用）")
    args = parser.parse_args()

    frames_root = Path(args.frames_root)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    font_path = _find_font()

    selected = [a for a in ACTIONS if not args.only or a[0] in args.only]
    tasks = []
    for key, src_name, _label, _bubble, _aliases in selected:
        src_dir = frames_root / src_name
        if not src_dir.is_dir():
            raise FileNotFoundError("缺少素材目录：%s" % src_dir)
        tasks.append((key, str(src_dir), str(out_dir / "frames" / ("%s.xbf" % key))))

    # --only 重建时保留未重建动作的帧数/时长信息
    counts = {}
    existing = out_dir / "actions.json"
    if args.only and existing.exists():
        for item in json.loads(existing.read_text(encoding="utf-8")):
            counts[item["key"]] = (int(item.get("frames", 0)), int(item.get("duration_ms", 0)))

    def _report(result) -> Tuple[str, int, int, int]:
        key, count, total_ms, size = result
        counts[key] = (count, total_ms)
        print(
            "%-12s %3d 帧 %5.2fs %6.0f KB  %.1fs"
            % (key, count, total_ms / 1000.0, size / 1024.0, time.time() - t0),
            flush=True,
        )
        return result

    if args.jobs <= 1 or len(tasks) <= 1:
        for task in tasks:
            _report(_build_pack(task))
    else:
        with Pool(min(args.jobs, len(tasks))) as pool:
            for result in pool.imap_unordered(_build_pack, tasks):
                _report(result)

    catalog = write_actions_json(out_dir, counts)
    bubble_count, bubble_size = build_bubbles(catalog, out_dir / "bubbles.bin", font_path)
    print("bubbles: %d 条，%.1f KB" % (bubble_count, bubble_size / 1024.0))
    build_icon(out_dir / "xiaobo.ico")
    print("icon: xiaobo.ico")
    print("done in %.1fs -> %s" % (time.time() - t0, out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
