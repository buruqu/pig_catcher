"""离线编译公共猪的单色剪影。仅需开发时使用，不向插件添加推理依赖。"""

from __future__ import annotations

import argparse
import base64
import json
from io import BytesIO
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw, ImageOps
from scipy import ndimage as ndi

ROOT = Path(__file__).resolve().parents[1]


CLEAN_POSTER = {
    "pig-bandori-hhw-opera",
    "pig-r2-red-note",
    "mirror:clock",
    "mirror:storm",
    "mirror:mist",
    "pig-bandori-avemujica-mutsumi",
    "pig-bandori-hina-genius",
    "pig-r2-stomach",
    "pig-r3-awakened",
    "pig-r3-miner",
    "pig-r3-pigseek",
    "pig-r4-washing-machine",
    "pig-r5-king-crab",
}


def silhouette(source, model, cutoff=0.56, *, mid_roll=False):
    with Image.open(source) as raw:
        # 可爱猪翻身和翻滚猪共用同一张动图，分别取起势和翻滚中的姿势。
        if mid_roll and getattr(raw, "n_frames", 1) > 1:
            raw.seek(raw.n_frames // 2)
        rgb = raw.convert("RGBA")
        paper = Image.new("RGB", rgb.size, "white")
        paper.paste(rgb, mask=rgb.getchannel("A"))
    im = ImageOps.contain(paper, (320, 320), Image.Resampling.LANCZOS)
    inputs = np.asarray(im.resize((320, 320)), dtype=np.float32) / 255.0
    inputs = (inputs - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
    saliency = model.run([model.get_outputs()[0].name], {model.get_inputs()[0].name: inputs.transpose(2, 0, 1)[None]})[
        0
    ]
    field = saliency[0, 0]
    field = (field - field.min()) / max(1e-6, float(field.max() - field.min()))
    components, _ = ndi.label(field > cutoff)
    weights = np.bincount(components.flatten())
    weights[0] = 0
    selected = components == weights.argmax()
    mask = ndi.binary_fill_holes(ndi.binary_closing(selected, iterations=2))
    mask = Image.fromarray(np.uint8(mask) * 255).resize(im.size, Image.Resampling.LANCZOS)
    mask = mask.point(lambda v: 255 if v > 127 else 0)
    trim = mask.getbbox()
    if not trim:
        raise ValueError(source)
    return mask.crop(trim)


def poster_shape(path, key):
    # 海报标题与幕布不属于角色。先隔离大面积深紫色的边缘，再取中间主体。
    with Image.open(path) as original:
        rgb = ImageOps.contain(original.convert("RGB"), (560, 560))
    p = np.asarray(rgb, dtype=np.int16)
    h, w = p.shape[:2]
    band = (p[:, :, 2] - p[:, :, 1] > 20) & (p[:, :, 2] > p[:, :, 0]) & (p[:, :, 1] < 145)
    seeds = np.zeros_like(band)
    seeds[:7] = True
    seeds[: int(h * 0.75), :7] = True
    seeds[: int(h * 0.75), -7:] = True
    curtain = ndi.binary_propagation(seeds & band, mask=band)
    subject = (p.min(axis=2) < 199) | (p.max(axis=2) - p.min(axis=2) > 22)
    subject &= ~ndi.binary_dilation(curtain, iterations=3)
    subject[: int(h * 0.06)] = False
    subject[int(h * 0.803) :] = False
    subject[:, :7] = subject[:, -7:] = False
    if key in {"mirror:storm", "mirror:mist"}:
        # 两张奇镜海报顶部的晶簇和嫩芽更高，底下的影子不算蹄。
        subject = (p.max(axis=2) - p.min(axis=2) > 39) | (p.max(axis=2) < 100)
        subject &= ~ndi.binary_dilation(curtain, iterations=2)
        subject[int(h * 0.774) :] = False
    if key == "pig-bandori-avemujica-mutsumi":
        subject |= (
            ((p.max(axis=2) - p.min(axis=2)) > 8)
            & (p.min(axis=2) < 229)
            & (~ndi.binary_dilation(curtain, iterations=3))
        )
        subject[int(h * 0.80) :] = False
    if key == "pig-bandori-hhw-opera":
        # 追光灯内的紫发与两侧幕布相近，用红蓝差分开，保留伸到灯外的马尾。
        r, g, b = p.transpose(2, 0, 1)
        subject = ((r - g > 25) & (b - r < 17) & (b < 195)) | (p.max(axis=2) < 61)
        subject &= (r - g > 43) | (r < 158)
        subject[int(h * 0.74) :] &= (r - g > 43)[int(h * 0.74) :]
        subject = ndi.binary_opening(subject, iterations=1)
        subject[: int(h * 0.218)] = subject[int(h * 0.795) :] = False
        subject[:, : int(w * 0.155)] = subject[:, int(w * 0.953) :] = False
    if key == "pig-r2-red-note":
        subject = p.min(axis=2) > 200
        subject[: int(h * 0.27)] = subject[int(h * 0.68) :] = False
        subject[:, : int(w * 0.225)] = subject[:, int(w * 0.76) :] = False
    if key == "pig-r3-pigseek":
        # 黑色线稿的尾巴伸进幕布，直接沿线稿闭合轮廓。
        subject = ndi.binary_dilation(p.max(axis=2) < 85, iterations=1)
        subject[int(h * 0.75) :] = False
    components, _ = ndi.label(ndi.binary_closing(subject, iterations=3))
    cnt = np.bincount(components.flatten())
    cnt[0] = 0
    body = ndi.binary_fill_holes(components == cnt.argmax())
    # 以主体内道具的原有轮廓留细窄镂空，避免贴身的吉他和表盘完全融入背影。
    if key in {"mirror:clock", "pig-bandori-hina-genius"}:
        r, g, b = p.transpose(2, 0, 1)
        accessory = (
            ((r - b > 86) & (g - b > 35) & (g > 119))
            if key == "mirror:clock"
            else ((b - r > 32) & (b - g > 9) | (r - g > 23) & (g - b > 18) & (r < 210))
        )
        accessory[: int(h * 0.39)] = False
        accessory[:, : int(w * 0.48)] = False
        a, n = ndi.label(ndi.binary_closing(accessory, iterations=4) & body)
        part = ndi.binary_fill_holes(a == np.argmax(np.bincount(a.flatten())[1:]) + 1)
        gap = ndi.binary_dilation(part, iterations=7) & (~part) & ndi.binary_erosion(body, iterations=5)
        body &= ~gap
    mask = Image.fromarray(body.astype("uint8") * 255)
    return mask.crop(mask.getbbox())


def transparent_shape(path, *, paired):
    with Image.open(path) as original:
        alpha = original.convert("RGBA").getchannel("A")
    if paired:
        a = np.asarray(alpha)
        lo = int(alpha.width * 0.415)
        mass = (a[:, lo : int(alpha.width * 0.585)] > 70).sum(axis=0)
        divide = lo + int(mass.argmin())
        alpha = alpha.crop((0, 0, divide, alpha.height))
    body = np.asarray(alpha) > 85
    labels, _ = ndi.label(body)
    cnt = np.bincount(labels.flatten())
    cnt[0] = 0
    mask = Image.fromarray(ndi.binary_fill_holes(labels == cnt.argmax()).astype("uint8") * 255)
    return mask.crop(mask.getbbox())


def hero_mask():
    """小折耳、长发、挎包与四蹄的独立一位轮廓，未解锁时不加载原画。"""
    shape = Image.new("L", (760, 712))
    pen = ImageDraw.Draw(shape)

    def trace(coords, *, ink=255):
        pen.polygon([(x - 40, y - 94) for x, y in coords], fill=ink)

    trace([
        (246, 158), (306, 128), (403, 106), (499, 100), (507, 135),
        (570, 143), (614, 159), (558, 221), (524, 210), (553, 180),
        (474, 162), (390, 174), (350, 224), (297, 239),
    ])
    trace([(282, 167), (374, 138), (476, 124), (475, 141), (368, 162), (300, 199)], ink=0)
    trace([
        (187, 338), (194, 317), (231, 298), (280, 252), (341, 221), (407, 207),
        (488, 210), (553, 232), (597, 253), (638, 217), (655, 225), (642, 264),
        (656, 270), (644, 293), (611, 319), (632, 349), (685, 308), (709, 338),
        (685, 335), (654, 357), (701, 384), (723, 425), (711, 466), (657, 484),
        (649, 511), (695, 555), (732, 620), (715, 659), (756, 686), (786, 729),
        (774, 776), (724, 795), (679, 775), (644, 744), (587, 750), (576, 772),
        (535, 774), (524, 721), (515, 760), (499, 770), (465, 767), (450, 728),
        (425, 730), (418, 771), (407, 779), (369, 776), (357, 728), (332, 722),
        (323, 766), (301, 775), (275, 771), (259, 746), (197, 737), (157, 768),
        (112, 759), (98, 718), (66, 711), (52, 671), (77, 636), (145, 591),
        (180, 529), (153, 506), (142, 476), (151, 424), (195, 343),
    ])
    trace([(78, 695), (89, 665), (142, 624), (107, 677), (94, 705)], ink=0)
    trace([(667, 388), (696, 414), (698, 447), (677, 463), (681, 426)], ink=0)
    trace([(681, 695), (746, 735), (753, 772), (726, 743)], ink=0)
    return shape.crop(shape.getbbox())


def encode(mask):
    out = BytesIO()
    mask = ImageOps.contain(mask, (184, 152), Image.Resampling.LANCZOS)
    mask.point(lambda v: 255 if v >= 128 else 0, mode="1").save(out, format="PNG", optimize=True)
    return base64.b64encode(out.getvalue()).decode("ascii")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", required=True, type=Path)
    ap.add_argument("--clock", required=True, type=Path)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--art", type=Path, required=True)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    opts.inter_op_num_threads = 1
    model = ort.InferenceSession(str(args.model), opts, providers=["CPUExecutionProvider"])
    sources = {
        e["template_id"]: args.library / e["image"]
        for e in json.loads((args.library / "assets.json").read_bytes())["entries"]
        if e["kind"] == "pig" and e["scope"] == "common"
    }
    for art in sorted((ROOT / "pig_catcher/rendering/sp_art").glob("*/pig.png")):
        sources["sp:" + art.parent.name] = art
    for key in ("mist", "storm"):
        sources[f"mirror:{key}"] = ROOT / "pig_catcher/rendering/mirror_art" / f"{key}.png"
    sources["mirror:clock"] = args.clock
    # 集合中只有获准公开的模板。额外舞台形态分别用独立立绘的透明轮廓。
    results = {"mirror:alice": encode(hero_mask())}
    for n, (key, path) in enumerate(sources.items()):
        if not key.startswith(("mirror:", "sp:")):
            assert path.resolve().is_relative_to(args.library.resolve())
        if key.startswith("sp:"):
            band = key[3:]
            source = args.art / "迷星企鹅样片-v3/pig.png" if band == "mygo" else args.art / "十团舞台" / f"{band}.png"
            mask = transparent_shape(source, paired=band != "mygo")
        elif key in CLEAN_POSTER:
            mask = poster_shape(path, key)
        else:
            mask = silhouette(path, model, mid_roll=key == "pig-r4-roll")
        results[key] = encode(mask)
        if n % 40 == 0:
            print(n, flush=True)
    args.out.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf8")
    print(len(results), args.out.stat().st_size)


if __name__ == "__main__":
    main()
