# GFX100S 2.13 · v34-hs-lc 四槽位胶片模拟说明

基于上游 `xlxsui/gfx100s-firmware` 的 **v34**（`RA` + `FC` + XP4 人眼/人脸检测 + 4K 59.94P/50P + 快速启动），在**不修改机内 NOR/NAND 闪存**的前提下，通过 SD 卡启动新增两个完全独立的胶片模拟菜单槽位：

- **`HS`（`HASSELBLAD HNCS` / `HS Pure`）**：纯净哈苏自然色彩风格，强调清澈蓝天、纯粹翠绿、干净白墙雪山与自然肤色过渡。
- **`LC`（`LEICA OIL` / `Leica Oil`）**：暗光油润德味风格，炭黑基底、立体高光过渡、浓厚宝石红与幽雾深松绿，同时保持白墙与肤色自然。

下载完整包：[gfx100s-2.13-full-v34-hs-lc.zip](../firmware/gfx100s-2.13-full-v34-hs-lc.zip)（约 11.27 MiB，SHA-256：`ffd9e8cbf497a55dafff7a4a4b1c4c2a5ea60efa824d96a2cb3f9471f083d583`）

## 槽位、标识与内存布局

| 槽位 | 名称 | LUT 地址 (32 KiB) | `setting_val` | `mode` | `film_id` | LUT Slot | MakerNote `0x1401` | 顶肩屏 ID |
|---|---|---|---|---|---|---|---|---|
| `RA` | REALA ACE | 沿用 v34 | `2` | `2` | `13` | `3` | `0x0B00` | `0x158C` |
| `FC` | FORTE CHROME | 沿用 v34 | `4` | `22` | `14` | `4` | `0x0C00` | `0x158D`（重定位） |
| `HS` | HASSELBLAD HNCS (HS Pure) | `0x046B0000` | `6` | `23` | `15` | `5` | `0x0D00` | `0x158E` |
| `LC` | LEICA OIL | `0x046B8000` | `25` | `24` | `1`（别名至 Provia） | `6` | `0x0E00` | `0x158F` |

- **代码段**：`0x00887000..0x00887A9C`（已用 `2,716 B` / `8,192 B`，剩余 `5,476 B`）
- **数据段**：`0x046C0400..0x046C9E30`（已用 `39,472 B` / `228,352 B`，剩余 `188,880 B`）
- **菜单页码顺序**：`13/15 HS`、`14/15 LC`、`15/15 ACROS`
- **完整符号与校验清单**：[v34-hs-lc-manifest.json](v34-hs-lc-manifest.json)

### 关键实现与修复记录

- **设置转换器与表重定位**：`0x011569C0` 扫描 `0x014E3124` 与 `0x014E2F24` 时要求第 0 列为 `setting_val + 1`（`RA=3, FC=5, HS=7, LC=26`）；同时将 12 张 ISP `film_id` 表 `[1]` 与 5 张 EEPROM 表别名至 Provia `[0]`，避免表越界。
- **矢量徽章绕向与纯白兼容**：
  - 所有徽章遵循 `VG_NON_ZERO` 反向绕向（外轮廓面积 `< 0`，镂空字母与齿孔面积 `> 0`），确保真机 GPU 上 `H`、`S`、`L`、`C` 均清晰镂空。
  - 实机模拟器测试发现 GFX100S 菜单横幅与 Q 信息卡片渲染器会跳过精确纯白 `(1.000, 1.000, 1.000, 1.000)`；现已统一改为原厂卡片同款 `(0.976, 0.976, 0.976, 1.0)`、填充路径 `w3=0`，并移除卡片左上角冗余空白 `52×52` 方块，使 `HNCS` 与 `LC` 卡片完整清晰显示。

## 图标与模拟器验证预览

### 矢量图标、Q 卡片与顶肩屏位图

![HS 与 LC 矢量图标、横幅、Q 卡片及顶肩屏位图预览](images/hs_lc_icons_preview.png)

### `gfx100s-emulator` 全系统 8 画面验证

冷启动约 `11.03s` 进入 `STAGE_6_INTERACTIVE_UI`，累计运行逾 300 亿条 Dynarmic ARMv7 指令，`undefinedException = 0`；虚拟 SD 卡实拍 JPEG 解析确认 `HS` 的 MakerNote `Tag 0x1401 = 0x0D00`，`LC` 的 `Tag 0x1401 = 0x0E00`。

![gfx100s-emulator 八画面验证拼图](images/hs_lc_emulator_verification.png)

## 构建与验证命令

```bash
# 重新生成固件包、manifest 与图标预览
python3 scripts/build_v34_hs_lc.py --preview

# 发布至 firmware/ 和 docs/
python3 scripts/build_v34_hs_lc.py --preview --publish

# 运行标准库测试（无 unicorn 时自动跳过模拟测试）
python3 -m unittest discover -s tests -v

# 运行包含 Unicorn ARMv7 模拟与纯白回归校验的完整测试
uv run --with unicorn --with capstone --with pillow --with numpy python3 -m unittest discover -s tests -v
```

### 校验摘要（可复现字节级一致）

- `FFINIT.BIN`（`41,096 B`）：SHA-256 `6ea3235d3d8f1101436ae170afbe52aaf98dc3df77d3566af761a3c4cd1c6ca3`
- `FFBOOT.BIN`（`37,916,672 B`）：CRC32 `0xe672e2a9` / SHA-256 `0671343d45bd0401bf56f30ca7163e296bc574c1b4478e777c35ba11de3a618e`
- `assets/film_simulations/hs_hncs_pure_16x16x16.bin`：`a4089d4df79ec70b9628c2e1381b637bb760a0cec4ba23b29cbd4e4adac9ef73`
- `assets/film_simulations/lc_leica_oil_16x16x16.bin`：`a6f887777efc6926f9b52708dffc5396ea0ced7e1fb423938691fdc741b05d65`

## macOS 安全写入 SD 卡（防 AppleDouble）

在 macOS 上向 **exFAT** SD 卡写入时，请清除扩展属性与 `._*` 残留文件并执行 `sync`：

```bash
rm -f /Volumes/Untitled/FFINIT.BIN /Volumes/Untitled/FFBOOT.BIN /Volumes/Untitled/._FFINIT.BIN /Volumes/Untitled/._FFBOOT.BIN
COPYFILE_DISABLE=1 cp -X FFINIT.BIN /Volumes/Untitled/FFINIT.BIN
COPYFILE_DISABLE=1 cp -X FFBOOT.BIN /Volumes/Untitled/FFBOOT.BIN
xattr -c /Volumes/Untitled/FFINIT.BIN /Volumes/Untitled/FFBOOT.BIN
dot_clean -m /Volumes/Untitled
sync
```

完成后核对 SHA-256 / CRC32，并在访达中安全推出 SD 卡后再插入相机按「后拨轮向内按 + AF-ON」开机。
