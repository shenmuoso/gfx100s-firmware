"""构建 GFX100S 2.13 V34 + HS Pure + LC Leica Oil 四槽位 SD 启动包。"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from film_simulations.hs_lc import build_v34_hs_lc  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="构建基于 v34 的 RA + FC + HS (HS Pure) + LC (Leica Oil) 四槽位固件。"
    )
    parser.add_argument(
        "--base-zip",
        type=Path,
        default=ROOT / "firmware/gfx100s-2.13-full-v34.zip",
        help="基础 v34 ZIP 路径",
    )
    parser.add_argument(
        "--hs-lut",
        type=Path,
        default=ROOT / "assets/film_simulations/hs_hncs_pure_16x16x16.bin",
        help="HS Pure 16x16x16 硬件 LUT 路径",
    )
    parser.add_argument(
        "--lc-lut",
        type=Path,
        default=ROOT / "assets/film_simulations/lc_leica_oil_16x16x16.bin",
        help="Leica Oil 16x16x16 硬件 LUT 路径",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "dist/v34-hs-lc",
        help="输出目录（默认 dist/v34-hs-lc）",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="同时生成 hs_lc_icons_preview.png 矢量图标与肩屏位图预览（需要 pillow 和 numpy）",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="将生成的 ZIP、manifest（及可选预览图）同步至 firmware/ 和 docs/",
    )
    args = parser.parse_args()

    manifest = build_v34_hs_lc(
        v34_zip=args.base_zip,
        hs_lut_path=args.hs_lut,
        lc_lut_path=args.lc_lut,
        out_dir=args.out_dir,
        write_preview=args.preview,
    )

    if args.publish:
        fw_dst = ROOT / "firmware/gfx100s-2.13-full-v34-hs-lc.zip"
        manifest_dst = ROOT / "docs/v34-hs-lc-manifest.json"
        shutil.copy2(args.out_dir / "gfx100s-2.13-full-v34-hs-lc.zip", fw_dst)
        shutil.copy2(args.out_dir / "hs_lc_manifest.json", manifest_dst)
        if args.preview:
            preview_dst = ROOT / "docs/images/hs_lc_icons_preview.png"
            preview_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(args.out_dir / "hs_lc_icons_preview.png", preview_dst)

    print(json.dumps(manifest["allocations"], indent=2, ensure_ascii=False))
    print(json.dumps(manifest["outputs"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
