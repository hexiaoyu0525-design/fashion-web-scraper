# fashion-web-scraper · 时尚官网/秀场素材自动采集

> 给一个品牌官网 / 秀场链接，变成一批归档可用的参考素材：自动定位最新季秀场、提取设计理念、下载高清图、按素材库规范落盘登记。可独立使用，也可作为 [fashion-studio](https://github.com/hexiaoyu0525-design/fashion-studio) 的可选旁挂。

License: **CC BY 4.0**（使用须署名）· 版本 0.2.0 · 作者：hexiaoyu0525-design

---

## 这是什么

一个 **Agent Skill**：`SKILL.md` + `assets/setup.ps1`（可选本地批量通道的初始化脚本）+ `assets/download.py`（并发批量下载器）。核心是「通道选择 + 落盘规范 + 版权分级」方法论——零代码也能用（通道③手动放图，人人可用、永远可用）。

## 三条通道（按环境选，不强制）

| 通道 | 场景 | 代价 |
|---|---|---|
| ① 本地 playwright-cli | 批量 / 定时 / 无人值守 | 需本地 Node.js ≥ 18 + 浏览器内核 |
| ② Agent 内置浏览器 | 临时少量、零部署 | 慢；出口网络受限时国际站可能被拦 |
| ③ 手动放图 / 直接发参考图 | **零门槛，人人可用** | 慢，但永远可用 |

## 批量下载（assets/download.py）

通道①/② 只负责开页面、定位、取图片直链；URL 到手后统一交给下载器并发落地，不再逐张手工保存。

```bash
python assets/download.py urls.txt --out "01_前期企划板/灵感版/参考图/LV_SS27_秀场" --prefix LV_SS27_keylook --workers 8 --referer https://www.louisvuitton.com/
```

- 输入：TXT 每行一个 URL；或 TSV 三列 `URL / 文件名 / 来源页`
- 格式 `--format`：默认 `original`（去 CDN 参数取原图，失败自动回退）；可选 `jpeg` / `png` / `keep`
- 并发默认 16（**陌生站建议 4–8**，避免限流）；失败重试 3 次；断点续传；URL 去重
- 自动写 `manifest.csv`（下载清单：文件名/来源URL/来源页/字节/状态/实际请求URL），归档时再补登记字段
- 多数图片 CDN 缺 Referer 会 403，`--referer` 基本必填
- 实测：同批 17 张，串行 1.5s → 16 并发 0.2s
- 依赖 Python 3；Pillow 可选（仅当 CDN 只返回 webp 且需要转 jpg 时）

## 安装

- **独立使用**：把 `fashion-web-scraper` 文件夹放入 Agent 的 skills 目录（Claude Code `~/.claude/skills/`、WorkBuddy `~/.workbuddy/skills/`、豆包 `.user_skills/` 等）。
- **配合 fashion-studio**：[fashion-studio](https://github.com/hexiaoyu0525-design/fashion-studio) 的路由表指向本技能；不装也完全可用（fs 自带手动放图通道）。
- **换新电脑**：需要通道①时运行 `pwsh -NoProfile -File assets/setup.ps1 -InstallBrowser`；不装内核不影响使用。

## 与 fashion-studio 的关系

- 独立仓库、独立方法论；`fashion-studio` 负责设计生产，本技能只负责「官网/秀场素材采集」这一件事。
- 采集素材的命名、落盘、版权分级沿用 fashion-studio 的 `references/asset-library-schema.md` 口径；未装 fs 时按 SKILL.md 内「落盘规范」执行。

## 使用边界

本仓库公开，欢迎学习与借鉴方法论（通道设计、降级思路、版权分级思路均可参考）。但不得在未署名或改名换名后作为自己作品发布；引用本作品内容请注明出处。

## 许可证

[CC BY 4.0](LICENSE) · 完整法律文本见 LICENSE。© 2026 hexiaoyu0525-design · 仓库：<https://github.com/hexiaoyu0525-design/fashion-web-scraper>
