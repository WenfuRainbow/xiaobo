"""把抽出的 720×720 白底帧烘焙成运行时资源（帧包、气泡、图标）。

运行时只需要 Python 标准库：不解码视频、不依赖 Pillow/numpy，切换动作不会闪黑帧。

用法（项目根目录）::

    # 常规构建（使用内置启发式抠像）
    python tools/build_assets.py --frames-root build/frames --out assets --jobs 6

    # 高精度离线抠像（需 pip install rembg onnxruntime）+ 脚底基线对齐 + 循环平滑
    python tools/build_assets.py --frames-root build/frames --out assets --matte rembg --align-baseline --smooth-loop

    # 单独重建或增量添加某几个动作（例如新生成的 picked-up / drink-water）
    python tools/build_assets.py --frames-root build/frames --out assets --only picked-up drink-water --jobs 2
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
from typing import Dict, List, Optional, Tuple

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
TARGET_BASELINE_Y = 226  # 对齐脚底的参考纵坐标（236 画布内留 10px 底边距）

# (key, 素材目录名, 标签, 气泡, 别名)
# 1~24 为基础动作；25~34 为预留扩展动作（目录存在即自动烘焙进 actions.json，缺失则跳过）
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
    # ---- 预留扩展动作（25~34）----
    ("picked-up", "25-picked-up", "被拎起来", "别拎我呀~", ("拎起", "拖拽", "picked")),
    ("landed", "26-landed", "稳稳落地", "稳稳落地！", ("落地", "landed")),
    ("petted", "27-petted", "摸头呼噜", "呼噜呼噜~", ("摸头", "抚摸", "pet")),
    ("startled", "28-startled", "吓一跳", "吓我一跳！", ("炸毛", "受惊", "startled")),
    ("drink-water", "29-drink-water", "低头喝水", "记得喝口水~", ("喝水", "water")),
    ("eat-snack", "30-eat-snack", "啃小鱼干", "真香！", ("小鱼干", "投喂", "snack")),
    ("peek", "31-peek", "探头偷看", "在忙什么呢？", ("偷看", "张望", "peek")),
    ("cool-shades", "32-cool-shades", "戴墨镜装酷", "小菜一碟~", ("墨镜", "装酷", "cool")),
    ("slow-blink", "33-slow-blink", "慢眨眼", "", ("眨眼", "blink")),
    ("curl-sleep", "34-curl-sleep", "蜷成一团睡", "夜深了，早点睡…", ("熟睡", "蜷睡", "curl")),
    ("walk", "35-walk", "散步", "溜达一下~", ("走路", "散步", "walk")),
)

SMOOTH_LOOP_KEYS = {"idle", "working", "curl-sleep", "slow-blink"}
NO_BASELINE_ALIGN_KEYS = {"picked-up", "sniff-camera", "reach-paw", "milestone"}

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)

_REMBG_SESSION = None


def _find_font() -> str:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return path
    raise RuntimeError("找不到中文字体（需要 msyhbd.ttc / msyh.ttc / simhei.ttf）")


def _smoothstep(edge0: float, edge1: float, x):
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _resize_f(channel: np.ndarray, out_w: int = FRAME_W, out_h: int = FRAME_H) -> np.ndarray:
    image = Image.fromarray(channel.astype(np.float32), mode="F")
    return np.asarray(image.resize((out_w, out_h), Image.LANCZOS))


def _flood_from_seeds(candidate: np.ndarray, seeds: np.ndarray) -> np.ndarray:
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


def _fill_small_interior_holes(
    matte: np.ndarray,
    mn: np.ndarray,
    max_hole_area: int = 4500,
) -> np.ndarray:
    """封闭猫身体内部的高光白毛破洞，只保留面积大且纯白的真实镂空（如腿间/尾巴圈）。"""
    h, w = matte.shape
    trans = matte < 0.98
    seeds = np.zeros((h, w), dtype=bool)
    seeds[0, :] = trans[0, :]
    seeds[-1, :] = trans[-1, :]
    seeds[:, 0] |= trans[:, 0]
    seeds[:, -1] |= trans[:, -1]
    outer_bg = _flood_from_seeds(trans, seeds)
    interior = trans & (~outer_bg)
    if not interior.any():
        return matte

    # 快速找内部每个连通域（仅扫描内部破洞像素，开销极低）
    ys, xs = np.where(interior)
    visited = np.zeros((h, w), dtype=bool)
    keep_hole = np.zeros((h, w), dtype=bool)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visited[sy, sx]:
            continue
        stack = [(sy, sx)]
        visited[sy, sx] = True
        comp = []
        while stack:
            cy, cx = stack.pop()
            comp.append((cy, cx))
            if cy > 0 and interior[cy - 1, cx] and not visited[cy - 1, cx]:
                visited[cy - 1, cx] = True
                stack.append((cy - 1, cx))
            if cy + 1 < h and interior[cy + 1, cx] and not visited[cy + 1, cx]:
                visited[cy + 1, cx] = True
                stack.append((cy + 1, cx))
            if cx > 0 and interior[cy, cx - 1] and not visited[cy, cx - 1]:
                visited[cy, cx - 1] = True
                stack.append((cy, cx - 1))
            if cx + 1 < w and interior[cy, cx + 1] and not visited[cy, cx + 1]:
                visited[cy, cx + 1] = True
                stack.append((cy, cx + 1))
        # 只有大面积且纯白的真实影棚镂空才保留透明，其余全部判定为白毛高光破洞并填实
        if len(comp) >= max_hole_area:
            cys = [p[0] for p in comp]
            cxs = [p[1] for p in comp]
            if float(mn[cys, cxs].mean()) > 0.945:
                keep_hole[cys, cxs] = True

    fill_mask = interior & (~keep_hole)
    if fill_mask.any():
        matte = matte.copy()
        matte[fill_mask] = 1.0
    return matte


def _extract_frame_heuristic(src_path: Path, out_w: int = FRAME_W, out_h: int = FRAME_H) -> Image.Image:
    """内置启发式白底抠像（去白滩投影、去纯黑背景白描边、防白毛内部破洞）。"""
    im = Image.open(src_path).convert("RGB")
    c = np.asarray(im, dtype=np.float32) / 255.0
    mn = c.min(axis=2)
    mx = c.max(axis=2)
    chroma = mx - mn
    warm = c[..., 0] - c[..., 2]
    gray = c.mean(axis=2)
    height, width = mn.shape

    # 1) 基础白底抠像
    key = 1.0 - _smoothstep(0.920, 0.958, mn)

    # 2) 外围中性浅灰/白底与地面投影滩状物清理（仅从画布四边漫水可达，保护带暖调的白毛）
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    in_floor = y >= 0.70
    gray_u8 = Image.fromarray(np.clip(gray * 255.0, 0, 255).astype(np.uint8), mode="L")
    smooth_gray = np.asarray(gray_u8.filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32) / 255.0
    gy, gx = np.gradient(smooth_gray)
    grad = np.sqrt(gx * gx + gy * gy)

    # 角落微灰影棚底自适应（针对背景略暗于纯白的视频）
    corners = np.concatenate(
        [
            c[:16, :16].reshape(-1, 3),
            c[:16, -16:].reshape(-1, 3),
            c[height // 3 : height // 3 + 32, :16].reshape(-1, 3),
            c[height // 3 : height // 3 + 32, -16:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_rgb = np.median(corners, axis=0)
    gray_studio = np.zeros((height, width), dtype=bool)
    if float(bg_rgb.min()) > 0.84 and float(bg_rgb.max() - bg_rgb.min()) < 0.04:
        bg_diff = np.abs(c - bg_rgb[None, None, :]).max(axis=2)
        gray_studio = (bg_diff < 0.045) & (mn > 0.82)

    floor_cand = (
        in_floor
        & (chroma < 0.046)
        & (warm < 0.028)
        & (mn > 0.52)
        & (grad < 0.058)
    )
    outer_light = (chroma < 0.032) & (warm < 0.022) & (mn > 0.85)
    bg_cand = (key < 0.5) | floor_cand | outer_light | gray_studio

    seeds = np.zeros((height, width), dtype=bool)
    seeds[0, :] = bg_cand[0, :]
    seeds[-1, :] = bg_cand[-1, :]
    seeds[:, 0] |= bg_cand[:, 0]
    seeds[:, -1] |= bg_cand[:, -1]
    outer_bg = _flood_from_seeds(bg_cand, seeds)

    # 紧贴外围背景的浅灰过渡晕圈剥离
    rim = _dilate(outer_bg, 3) & (~outer_bg) & (chroma < 0.045) & (warm < 0.028) & (mn > 0.60)
    floor_rim = (
        _dilate(outer_bg, 5)
        & (~outer_bg)
        & in_floor
        & (chroma < 0.048)
        & (warm < 0.030)
        & (mn > 0.46)
        & (grad < 0.055)
    )

    matte = key.copy()
    matte[outer_bg] = 0.0
    matte[rim] = 0.0
    matte[floor_rim] = 0.0

    # 3) 封实猫身内部高光白毛破洞（穿模）
    matte = _fill_small_interior_holes(matte, mn, max_hole_area=4500)

    # 4) 外轮廓微柔化并收缩 1px，消除纯黑背景下的白描边
    matte_u8 = Image.fromarray(np.clip(matte * 255.0, 0, 255).astype(np.uint8), mode="L")
    matte_soft = np.asarray(matte_u8.filter(ImageFilter.GaussianBlur(0.8)), dtype=np.float32) / 255.0
    matte = np.clip((matte_soft - 0.18) / 0.82, 0.0, 1.0)

    # 5) 强去白底（defringe）
    alpha_safe = np.maximum(matte, 1e-4)[..., None]
    fg = np.clip((c - (1.0 - matte[..., None]) * 0.96) / alpha_safe, 0.0, 1.0)
    fg = np.where(matte[..., None] > 0.96, c, fg)

    alpha = np.clip(matte, 0.0, 1.0)
    premultiplied = fg * alpha[..., None]
    pre_small = np.stack([_resize_f(premultiplied[:, :, i], out_w, out_h) for i in range(3)], axis=2)
    a_small = np.clip(_resize_f(alpha, out_w, out_h), 0.0, 1.0)
    safe = np.maximum(a_small, 1e-4)[..., None]
    rgb_small = np.clip(pre_small / safe, 0.0, 1.0)
    rgba = np.concatenate([rgb_small, a_small[..., None]], axis=2)
    rgba8 = np.clip(np.rint(rgba * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(rgba8, mode="RGBA")


def _extract_frame_rembg(
    src_path: Path, model_name: str = "isnet-general-use", out_w: int = FRAME_W, out_h: int = FRAME_H
) -> Image.Image:
    """使用本地 isnet-general-use.onnx（onnxruntime）做高精度语义前景分割 + 去白边。"""
    global _REMBG_SESSION
    import os
    import onnxruntime as ort

    if _REMBG_SESSION is None:
        env_path = os.environ.get("REMBG_MODEL_PATH")
        candidates = [
            Path(env_path) if env_path else None,
            Path.home() / ".rembg" / "models" / model_name / ("%s.onnx" % model_name),
            Path.home() / ".u2net" / ("%s.onnx" % model_name),
        ]
        model_path = next((p for p in candidates if p is not None and p.exists()), None)
        if model_path is None:
            raise FileNotFoundError("找不到本地分割模型 %s.onnx" % model_name)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("REMBG_THREADS", "4"))
        _REMBG_SESSION = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])

    sess = _REMBG_SESSION
    inp_name = sess.get_inputs()[0].name
    im = Image.open(src_path).convert("RGB")
    w, h = im.size
    resized = im.resize((1024, 1024), Image.BILINEAR)
    x = ((np.asarray(resized, dtype=np.float32) / 255.0) - 0.5).transpose(2, 0, 1)[None, ...]
    out = sess.run(None, {inp_name: x})[0][0, 0]
    mi, ma = float(out.min()), float(out.max())
    norm = (out - mi) / max(ma - mi, 1e-6)
    mask_im = Image.fromarray(np.clip(norm * 255.0, 0, 255).astype(np.uint8), mode="L").resize((w, h), Image.BILINEAR)
    raw_alpha = np.asarray(mask_im, dtype=np.float32) / 255.0
    c = np.asarray(im, dtype=np.float32) / 255.0
    mn = c.min(axis=2)
    # S 曲线陡化 + 内部封实：彻底消除猫体/道具内部半透明发虚，仅保留最外圈 1~2px 柔和毛发边
    alpha = _smoothstep(0.18, 0.48, raw_alpha)
    alpha = _fill_small_interior_holes(alpha, mn, max_hole_area=4500)

    safe = np.maximum(alpha, 1e-4)[..., None]
    fg = np.clip((c - (1.0 - alpha[..., None]) * 0.98) / safe, 0.0, 1.0)
    fg = np.where(alpha[..., None] > 0.92, c, fg)
    premultiplied = fg * alpha[..., None]
    pre_small = np.stack([_resize_f(premultiplied[:, :, i], out_w, out_h) for i in range(3)], axis=2)
    a_small = np.clip(_resize_f(alpha, out_w, out_h), 0.0, 1.0)
    safe_s = np.maximum(a_small, 1e-4)[..., None]
    rgb_small = np.clip(pre_small / safe_s, 0.0, 1.0)
    rgba = np.concatenate([rgb_small, a_small[..., None]], axis=2)
    rgba8 = np.clip(np.rint(rgba * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(rgba8, mode="RGBA")


def extract_frame(
    src_path: Path,
    matte_mode: str = "heuristic",
    rembg_model: str = "isnet-general-use",
    out_w: int = FRAME_W,
    out_h: int = FRAME_H,
) -> Image.Image:
    if matte_mode == "rembg":
        return _extract_frame_rembg(src_path, rembg_model, out_w=out_w, out_h=out_h)
    return _extract_frame_heuristic(src_path, out_w=out_w, out_h=out_h)


def _align_frames_baseline(
    frames: List[Image.Image], target_y: int = TARGET_BASELINE_Y, out_w: int = FRAME_W, out_h: int = FRAME_H
) -> List[Image.Image]:
    if not frames:
        return frames
    first_alpha = np.asarray(frames[0], dtype=np.uint8)[..., 3]
    rows = np.where(first_alpha.max(axis=1) > 40)[0]
    if len(rows) == 0:
        return frames
    bottom_y = int(rows[-1])
    dy = max(-14, min(14, target_y - bottom_y))
    if dy == 0:
        return frames
    aligned: List[Image.Image] = []
    for im in frames:
        canvas = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        canvas.paste(im, (0, dy))
        aligned.append(canvas)
    return aligned


def _smooth_loop_seam(frames: List[Image.Image], blend_count: int = 4) -> List[Image.Image]:
    """对持续循环动作的首尾数帧做线性交叉淡化，减轻循环接缝跳变。"""
    n = len(frames)
    if n < blend_count * 3:
        return frames
    out = list(frames)
    for i in range(blend_count):
        t = (i + 1) / float(blend_count + 1)
        a = np.asarray(frames[n - blend_count + i], dtype=np.float32)
        b = np.asarray(frames[i], dtype=np.float32)
        mixed = np.clip(np.rint(a * (1.0 - t) + b * t), 0, 255).astype(np.uint8)
        out[n - blend_count + i] = Image.fromarray(mixed, mode="RGBA")
    return out


def premultiply_bgra(rgba: Image.Image) -> bytes:
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint16)
    alpha = arr[..., 3]
    rgb = (arr[..., :3] * alpha[..., None] + 127) // 255
    out = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    out[..., 0] = rgb[..., 2]
    out[..., 1] = rgb[..., 1]
    out[..., 2] = rgb[..., 0]
    out[..., 3] = alpha
    return out.tobytes()


def _build_pack(task: Tuple[str, str, str, str, str, bool, bool, int, int]) -> Tuple[str, int, int, int]:
    key, src_dir, out_file, matte_mode, rembg_model, align_baseline, smooth_loop, out_w, out_h = task
    files = sorted(Path(src_dir).glob("frame_*.png"))
    if not files:
        raise RuntimeError("没有找到帧：%s" % src_dir)
    pil_frames = [
        extract_frame(path, matte_mode=matte_mode, rembg_model=rembg_model, out_w=out_w, out_h=out_h)
        for path in files
    ]
    if align_baseline and key not in NO_BASELINE_ALIGN_KEYS:
        pil_frames = _align_frames_baseline(pil_frames, out_w=out_w, out_h=out_h)
    if smooth_loop and key in SMOOTH_LOOP_KEYS:
        pil_frames = _smooth_loop_seam(pil_frames)
    chunks = [premultiply_bgra(im) for im in pil_frames]
    raw = b"".join(chunks)
    count = len(chunks)
    expected = count * out_w * out_h * 4
    if len(raw) != expected:
        raise RuntimeError("帧数据长度异常：%s" % src_dir)
    payload = zlib.compress(raw, 6)
    header = struct.pack("<4sHHHH", b"XBF1", count, out_w, out_h, 0)
    header += struct.pack("<%dH" % count, *([FRAME_MS] * count))
    header += struct.pack("<I", len(payload))
    out_path = Path(out_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + payload)
    return key, count, count * FRAME_MS, out_path.stat().st_size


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
    def ell(u0: float, v0: float, u1: float, v1: float) -> None:
        draw.ellipse(
            [x + u0 * size / 12.0, y + v0 * size / 12.0, x + u1 * size / 12.0, y + v1 * size / 12.0],
            fill=color,
        )

    ell(2.4, 5.4, 9.6, 11.2)
    ell(0.4, 3.0, 3.5, 6.5)
    ell(3.0, 1.0, 6.2, 4.6)
    ell(6.0, 1.0, 9.2, 4.6)
    ell(8.7, 3.0, 11.8, 6.5)


def render_bubble(text: str, font_path: str) -> bytes:
    """把一句气泡文字绘制成 236×32 的预乘 BGRA 像素（带轻微外阴影增强白底可读性）。"""
    scale = 4
    canvas_w, canvas_h = BUBBLE_W * scale, BUBBLE_H * scale
    font = ImageFont.truetype(font_path, 12 * scale)
    probe = ImageDraw.Draw(Image.new("RGBA", (16, 16), (0, 0, 0, 0)))
    text_w = probe.textlength(text, font=font)
    icon = 12 * scale
    gap = 5 * scale
    padx = 10 * scale
    pill_h = 26 * scale
    pill_w = min(int(padx * 2 + icon + gap + text_w), (BUBBLE_W - 6) * scale)
    x0 = (canvas_w - pill_w) // 2
    y0 = (canvas_h - pill_h) // 2
    radius = pill_h // 2

    shadow_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d_shadow = ImageDraw.Draw(shadow_layer)
    d_shadow.rounded_rectangle(
        [x0, y0 + scale, x0 + pill_w, y0 + pill_h + scale],
        radius=radius,
        fill=(60, 45, 35, 36),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(scale * 1.2))

    fill_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d_fill = ImageDraw.Draw(fill_layer)
    d_fill.rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h], radius=radius, fill=(255, 251, 242, 244)
    )

    stroke_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d_stroke = ImageDraw.Draw(stroke_layer)
    d_stroke.rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h],
        radius=radius,
        outline=(214, 194, 174, 150),
        width=scale,
    )

    image = Image.alpha_composite(Image.alpha_composite(shadow_layer, fill_layer), stroke_layer)
    draw = ImageDraw.Draw(image)
    ix = x0 + padx
    iy = y0 + (pill_h - icon) // 2
    _draw_paw(draw, ix, iy, icon, (217, 130, 84, 255))
    tx = ix + icon + gap
    draw.text((tx, canvas_h // 2), text, font=font, fill=(74, 59, 51, 255), anchor="lm")
    final = image.resize((BUBBLE_W, BUBBLE_H), Image.LANCZOS)
    return premultiply_bgra(final)


def bubble_texts(catalog) -> List[str]:
    seen: List[str] = []
    for action in catalog:
        if action.bubble and action.bubble not in seen:
            seen.append(action.bubble)
    for variants in texts.ACTION_BUBBLE_VARIANTS.values():
        for v in variants:
            if v and v not in seen:
                seen.append(v)
    for name in sorted(dir(texts)):
        if name.startswith("FLASH_"):
            value = getattr(texts, name)
            if value not in seen:
                seen.append(value)
    return seen


def build_icon(out_path: Path) -> None:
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


def write_actions_json(out_dir: Path, counts: Dict[str, Tuple[int, int]]):
    meta = []
    num = 0
    for key, _src, label, bubble, aliases in ACTIONS:
        xbf = out_dir / "frames" / ("%s.xbf" % key)
        if not xbf.exists():
            continue
        num += 1
        frames, duration_ms = counts.get(key, (96, 96 * FRAME_MS))
        meta.append(
            {
                "key": key,
                "num": num,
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
    return load_catalog(out_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description="烘焙小波桌宠运行时资源")
    parser.add_argument("--frames-root", default=str(ROOT / "build" / "frames"))
    parser.add_argument("--out", default=str(ROOT / "assets"))
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--only", nargs="*", default=None, help="只构建指定动作 key（支持增量添加新动作）")
    parser.add_argument(
        "--matte",
        choices=("heuristic", "rembg"),
        default="heuristic",
        help="抠像方式：heuristic（内置）或 rembg（离线高精度模型，需 pip install rembg onnxruntime）",
    )
    parser.add_argument("--rembg-model", default="isnet-general-use", help="rembg 模型名称")
    parser.add_argument("--align-baseline", action="store_true", help="自动对齐各动作的脚底基线")
    parser.add_argument("--smooth-loop", action="store_true", help="对循环动作做首尾交叉淡化")
    parser.add_argument("--frame-width", type=int, default=FRAME_W, help="输出帧宽（默认 236，宽画幅可设 320）")
    parser.add_argument("--frame-height", type=int, default=FRAME_H, help="输出帧高（默认 236）")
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
            if args.only:
                raise FileNotFoundError("缺少指定素材目录：%s" % src_dir)
            continue
        tasks.append(
            (
                key,
                str(src_dir),
                str(out_dir / "frames" / ("%s.xbf" % key)),
                args.matte,
                args.rembg_model,
                args.align_baseline,
                args.smooth_loop,
                args.frame_width,
                args.frame_height,
            )
        )

    if not tasks:
        raise FileNotFoundError("在 %s 下没有找到任何可构建的动作目录" % frames_root)

    counts: Dict[str, Tuple[int, int]] = {}
    existing = out_dir / "actions.json"
    if existing.exists():
        for item in json.loads(existing.read_text(encoding="utf-8")):
            counts[item["key"]] = (int(item.get("frames", 0)), int(item.get("duration_ms", 0)))

    def _report(result) -> Tuple[str, int, int, int]:
        key, count, total_ms, size = result
        counts[key] = (count, total_ms)
        print(
            "%-14s %3d 帧 %5.2fs %6.0f KB  %.1fs"
            % (key, count, total_ms / 1000.0, size / 1024.0, time.time() - t0),
            flush=True,
        )
        return result

    jobs = min(2, args.jobs) if args.matte == "rembg" else args.jobs
    if jobs <= 1 or len(tasks) <= 1:
        for task in tasks:
            _report(_build_pack(task))
    else:
        with Pool(min(jobs, len(tasks))) as pool:
            for result in pool.imap_unordered(_build_pack, tasks):
                _report(result)

    catalog = write_actions_json(out_dir, counts)
    bubble_count, bubble_size = build_bubbles(catalog, out_dir / "bubbles.bin", font_path)
    print("catalog: %d 个动作，bubbles: %d 条（%.1f KB）" % (len(catalog), bubble_count, bubble_size / 1024.0))
    build_icon(out_dir / "xiaobo.ico")
    print("done in %.1fs -> %s" % (time.time() - t0, out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
