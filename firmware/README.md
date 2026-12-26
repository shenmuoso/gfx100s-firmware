# 固件下载

## 本 Fork 最新：`v34-hs-lc`（`RA` + `FC` + `HS` + `LC`）

**[GitHub 下载 v34-hs-lc（HTTPS）](https://github.com/shenmuoso/gfx100s-firmware/raw/refs/heads/main/firmware/gfx100s-2.13-full-v34-hs-lc.zip)** · [技术说明与验证图](../docs/v34-hs-lc.md) · [manifest](../docs/v34-hs-lc-manifest.json)

v34-hs-lc 约 11.27 MiB，在上游 v34 全部功能基础上新增独立 **`HS`（HASSELBLAD HNCS / HS Pure）** 与 **`LC`（LEICA OIL）** 胶片模拟菜单、Q 卡片、顶肩屏图标及 EXIF MakerNote（`0x0D00`／`0x0E00`）。

- ZIP SHA-256：`ffd9e8cbf497a55dafff7a4a4b1c4c2a5ea60efa824d96a2cb3f9471f083d583`
- `FFINIT.BIN`（41,096 B）SHA-256：`6ea3235d3d8f1101436ae170afbe52aaf98dc3df77d3566af761a3c4cd1c6ca3`
- `FFBOOT.BIN`（37,916,672 B）CRC32：`0xe672e2a9` / SHA-256：`0671343d45bd0401bf56f30ca7163e296bc574c1b4478e777c35ba11de3a618e`

---

## 上游 `v34`（`RA` + `FC`）

**[七牛 CDN 下载 v34（HTTP）](http://cdn.xlxs.top/gfx100s/firmware/gfx100s-2.13-full-v34.zip)** · **[GitHub 下载（HTTPS）](https://github.com/xlxsui/gfx100s-firmware/raw/refs/heads/main/firmware/gfx100s-2.13-full-v34.zip)** · [v34 测试结果](../docs/v34.md)

v34 完整版约 11.16 MiB，包含 RA／FC、脸眼优化、4K 59.94P／50P 和快速启动。与原厂策略对比，电脑离线回放中 340 张照片检出 **203 → 321 张**，快速换图命中 **3/24 → 21/24**，38 段有脸视频命中 **17 → 34 段**。

ZIP 的 SHA-256 为 `d7db342b79324826fa1b98db020d3db8741cb43f7a578eae31c51ba47aec308b`。

解压后把 `FFINIT.BIN` 和 `FFBOOT.BIN` 一起复制到 **exFAT** 卡根目录。按住后拨轮向内＋AF-ON 开机。详见[使用方法](../README.md)与[v34 测试](../docs/v34.md)。

[历史版 v25](gfx100s-2.13-full-v25.zip)。历史版 v24 可从 [GitHub](gfx100s-2.13-full-v24.zip) 或[七牛 CDN](http://cdn.xlxs.top/gfx100s/firmware/gfx100s-2.13-full-v24.zip)下载。
