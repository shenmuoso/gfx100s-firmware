# FUJIFILM GFX100S · SD 卡扩展 v34-hs-lc

适用于 **GFX100S 原厂固件 2.13**。基于上游 [xlxsui/gfx100s-firmware](https://github.com/xlxsui/gfx100s-firmware) 的 **v34**，从 SD 卡启动，在不修改机内 NOR/NAND 闪存的前提下提供 **4 个独立扩展胶片模拟槽位**（**REALA ACE**、**FORTE CHROME**、**HASSELBLAD HNCS / HS Pure**、**LEICA OIL**）、人脸与人眼检测优化，以及 4K 59.94P／50P 录像。普通开机回到机内原厂系统。

**[GitHub 下载 v34-hs-lc（HTTPS）](https://github.com/shenmuoso/gfx100s-firmware/raw/refs/heads/main/firmware/gfx100s-2.13-full-v34-hs-lc.zip)** · [HS/LC 说明与验证](docs/v34-hs-lc.md) · [校验清单](docs/v34-hs-lc-manifest.json) · [所有版本与校验值](firmware/README.md)

参考上游基线：[上游 v34 测试结果](docs/v34.md) · [上游 v34 下载](https://github.com/xlxsui/gfx100s-firmware/raw/refs/heads/main/firmware/gfx100s-2.13-full-v34.zip)

## 快速使用

1. 备份卡内文件，准备一张 **exFAT** 格式的 SD 卡。下载并解压 `gfx100s-2.13-full-v34-hs-lc.zip`（约 11.27 MiB），把 `FFINIT.BIN` 和 `FFBOOT.BIN` 放在卡根目录。
   - **macOS 用户注意**：请使用 `COPYFILE_DISABLE=1 cp -X` 复制并清理 `._*` AppleDouble 残留文件后执行 `sync`，详见 [macOS 安全写入 SD 卡](docs/v34-hs-lc.md#macos-安全写入-sd-卡防-appledouble)。
2. 关机插卡。将**后拨轮向内按下，同时按住 AF-ON**，再拨动电源开关。看到画面后松开两个按键。
3. 打开「图像画质设置 → 胶片模拟」，看到 **`RA`、`FC`、`HS`（HASSELBLAD HNCS）与 `LC`（LEICA OIL）** 即可确认扩展已启动。每次使用扩展时重复第 2 步的组合键操作。

[SD 卡准备与启动排查](docs/SD卡准备.md) · [下载校验值与历史版本](firmware/README.md) · [更新记录](CHANGELOG.md)

## 新增胶片模拟（`HS Pure` & `Leica Oil`）

在上游 v34 的 `RA` 与 `FC` 之外，本 Fork 新增两个完全独立的胶片模拟菜单槽位、原生矢量徽章（遵循 `VG_NON_ZERO` 反向绕向）、Q 信息卡片、顶肩屏位图与独立 EXIF MakerNote：

| 槽位 | 名称 | 色彩风格特点 | Q 卡片页码 | MakerNote `0x1401` | 顶肩屏 ID |
|---|---|---|---:|---|---|
| `RA` | REALA ACE | 沿用上游 v34 忠实色彩与立体层次 | `11/15` | `0x0B00` | `0x158C` |
| `FC` | FORTE CHROME | 沿用上游 v34 浓郁反转片拟合 | `12/15` | `0x0C00` | `0x158D`（重定位） |
| **`HS`** | **HASSELBLAD HNCS (HS Pure)** | 纯净哈苏自然色彩，清澈蓝天、纯粹翠绿、干净白墙雪山与自然肤色 | **`13/15`** | **`0x0D00`** | **`0x158E`** |
| **`LC`** | **LEICA OIL** | 暗光油润德味，炭黑基底、立体高光过渡、浓厚宝石红与幽雾深松绿 | **`14/15`** | **`0x0E00`** | **`0x158F`** |

> 说明：菜单 `15/15` 为原厂 `ACROS`。实机模拟器验证中修复了 GFX100S 横幅与 Q 卡片跳过精确纯白 `(1.0, 1.0, 1.0, 1.0)` 的渲染特性（统一改为原厂同款 `0.976` 与 `w3=0`），并加入回归测试。完整地址表与校验值见 [docs/v34-hs-lc.md](docs/v34-hs-lc.md)。

### `gfx100s-emulator` 全系统 8 画面验证

冷启动约 `11.03s` 进入 `STAGE_6_INTERACTIVE_UI`，累计运行逾 300 亿条 Dynarmic ARMv7 指令，`undefinedException = 0`；虚拟 SD 卡实拍 JPEG 解析确认 `HS` 为 `0x0D00`、`LC` 为 `0x0E00`。

![gfx100s-emulator 八画面验证拼图](docs/images/hs_lc_emulator_verification.png)

### 矢量图标、Q 卡片与顶肩屏位图预览

![HS 与 LC 矢量图标、横幅、Q 卡片及顶肩屏位图预览](docs/images/hs_lc_icons_preview.png)

### 仓内复现构建与测试

```bash
# 重新生成固件包、manifest 与图标预览
python3 scripts/build_v34_hs_lc.py --preview --publish

# 标准库测试（无 unicorn 时自动跳过 ARMv7 模拟用例）
python3 -m unittest discover -s tests -v

# 包含 Unicorn ARMv7 模拟与纯白回归校验的完整测试
uv run --with unicorn --with capstone --with pillow --with numpy python3 -m unittest discover -s tests -v
```

## 对焦效果

在原厂菜单开启人脸／人眼检测，仍可选择自动、左眼或右眼优先。v34 在全图检测后增加 AF 点附近的局部搜索，镜头控制沿用原厂逻辑。

| 相同素材离线对照 | 原厂策略 | v34 |
|---|---:|---:|
| 检出目标人脸的照片（340 张，每张最多 80 次请求） | 203 张 | **321 张** |
| 快速换图后找到新目标（24 次） | 3 次 | **21 次** |
| 检出目标的有脸视频（38 段） | 17 段 | **34 段** |
| 无脸视频中出现误框的帧数（6 段，共 240 帧） | 86 帧 | 119 帧 |
| 给定脸框后找到的眼点（347 只可见睁眼） | 288 个 | **313 个** |

以上统计检测框与眼点。v34 找回了更多目标，背景误框也有所增加。固定脸框后，双眼搜索在电脑 QEMU Cortex-A7 上的中位耗时从 0.306 ms 降至 0.053 ms，计时范围仅含眼搜索。详见[照片与视频对照](docs/v34.md)和[眼搜索测试](docs/眼搜索优化.md)。

## 胶片模拟与录像

- **`RA`／`FC`／`HS`／`LC`** 均可从胶片模拟菜单和 Q 菜单独立选择、实时取景预览、回放显示并写入各自独立的 EXIF MakerNote。查看[v34-hs-lc 说明](docs/v34-hs-lc.md)与上游[成像与显示对照](docs/功能与测试状态.md)。
- **4K 59.94P／50P** 可在视频菜单选择。建议先短录并回放，检查画面和写卡情况。[视频测试记录](docs/v25交接.md)

## 常见问题

**开机后找不到 `RA`、`FC`、`HS`、`LC`？** 先检查卡是否为 **exFAT** 格式、根目录是否只有正确的 `FFINIT.BIN` 与 `FFBOOT.BIN`（macOS 用户请确认无 `._FFINIT.BIN` / `._FFBOOT.BIN` 残留），再确认后拨轮已向内按下。只转动拨轮无法触发扩展。

**如何反馈问题？** 本 Fork 扩展相关问题请在 [shenmuoso/gfx100s-firmware Issues](https://github.com/shenmuoso/gfx100s-firmware/issues) 反馈；上游对焦与视频问题也可附上版本、检测设置、复现步骤和 AF 日志反馈至 [xlxsui/gfx100s-firmware Issues](https://github.com/xlxsui/gfx100s-firmware/issues)。

## 开发与致谢

[v34-hs-lc 构建说明](docs/v34-hs-lc.md#构建与验证命令) · [v34 构建说明](docs/v34.md#构建与验证) · [XP4 人脸检测](https://github.com/xlxsui/fuji-xp4-face) · [Open Gate 视频研究](research/video/README.md) · [上游与许可](UPSTREAM.md)

感谢上游 **[xlxsui/gfx100s-firmware](https://github.com/xlxsui/gfx100s-firmware)** 提供 v34 基础框架、`RA`／`FC`、XP4 人脸人眼优化与 4K 59.94P／50P 录像实现。感谢 [@DearShokaku](https://github.com/DearShokaku) 在 [PR #1](https://github.com/xlxsui/gfx100s-firmware/pull/1) 中提供视频读出、RAW 缓冲和 ISP 到录像器的离线核验工具与测试，为 4:3 Open Gate 研究提供了可复现的依据。感谢 [FujiMod](https://github.com/justjake/fujimod) 的 SD 快速启动工作和 [moeKiwiSAMA](https://github.com/moeKiwiSAMA/gfx100s-emulator) 的 GFX100S 模拟器。

[AF5 RC4 可选模块、构建与对照结果](docs/AF5-RC1.md) · [PR #5 数码裁切和 R2 Lite 研究](docs/数码裁切与V1.8人眼优化.md)
