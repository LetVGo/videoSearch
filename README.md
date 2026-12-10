# VideoSearch

开源本地优先（Local-First）**爆款短视频漏斗采集、反盲猜商品/App/短剧穿透溯源与 100% 无损母版原图工作台**。

核心解决短视频选品、投流与二创复刻中的三大痛点：

1. **告别盲猜同款（六路反脆弱溯源 + 画面二维码/太阳码/RapidOCR 识别）**：
   - 通过视频作者主页/Bio、落地页移动 UA 追踪、画面四角二维码超分解码（含微信太阳码中心品牌标提取）、关键帧 `RapidOCR` 型号词提取与自动搜官网；
   - 六路母版原图补齐瀑布流（Shopify `.json` → `Schema.org JSON-LD` → Amazon/1688 高清原图 → PDF 说明书结构图 → 4K 开箱视频 YuNet 去人脸无损原帧 → 同商品家族跨视频借帧 → `fccid.io` 硬件备案六视图）锁定真实商品、App 或短剧载体。
2. **100% 原始无损母版原图（不做破坏性抠图，仅做非目标杂图筛除）**：
   - **实物电商 (`physical_product`)**：提取品牌官网 / 独立站无压缩三视图母版原图（正视 / 侧视 / 背视细节）与场景实拍原图，支持 VLM / 人工筛除非目标杂图（如纯参数表、模特特写），保留 100% 原始光影与材质细节；
   - **移动应用 / 微贷工具 (`software_app`)**：免 Key 直连 Apple 官方接口提取 **`1024×1024` 官方图标 + 商店内部 UI 流程原图**；
   - **短剧投流 (`short_drama`)**：支持 `1 部原剧 ↔ N 条爆款切片` 同剧多钩子家族聚类对比；
   - **4 层资产闭环校验 (`validator.py`)**：自动拦截伪装成图片的 HTML 错误页、损坏帧与相对路径偏移。
3. **离线高速语音转写（`SenseVoiceSmall`）+ `RapidOCR` + 跨样本规律提炼**：
   - 优先拉取平台原生字幕，无字幕视频调用本地 `sherpa-onnx` + `SenseVoiceSmall`（INT8 ONNX 离线推理）切片前 3 秒黄金钩子口播并计算实测语速（WPM）；
   - 内置 `DomainAntiCrawlGuard` 域名令牌桶限速、随机抖动与 429/验证码熔断保护，严守反爬安全边界；
   - 内置自适应扩词补搜、`72h` 潜力黑马涨速斜率雷达（`dEw/hr`）与量化节奏基线（Pacing DNA）简报生成。

---

## 多平台采集技术路线与反爬安全机制

系统对每个渠道均采用 **「免费生态/API + 自研解析引擎」双轨架构**，统一受 `DomainAntiCrawlGuard`（域名令牌桶限流 + 随机抖动 + 429/验证码熔断）与**国内外智能代理分流**（国内 B站/小红书/抖音强制直连防异地风控，国际 YouTube/Meta/TikTok 自动走代理）保护：

| 平台渠道 | 自研零依赖主路线 | 免费 / 开源生态增强路线 | 视频流落盘形态 |
| --- | --- | --- | --- |
| **B站 (`bilibili`)** | 公开检索 + `playurl (fnval=1)` 直连流解析 | OpenCLI Bilibili 会话字幕增强 | 原生高清 `.mp4` |
| **YouTube / Shorts (`youtube`)** | 内置最新 `yt-dlp` + `Node` JS 运行时 + 代理分流 | Google 官方 **YouTube Data API v3**（每日 10,000 免费配额） | `720p H.264 .mp4` |
| **Meta Ad Library (`meta_ads`)** | 自研无头浏览器 GraphQL + `<video>` 视频流拦截 | 免登录公开广告资料库（含在投天数与独立站落地页） | 竖屏原生广告 `.mp4` |
| **TikTok Top Ads (`tiktok_ads`)** | Creative Center SSR / 无头流捕获 | `yt-dlp` + OpenCLI TikTok 桥接 | 广告素材 `.mp4` |
| **小红书 (`xiaohongshu`)** | 自研 `window.__INITIAL_STATE__` 提取 `xhscdn` 无水印 `masterUrl` | OpenCLI 桌面 Chrome 会话检索与 `xiaohongshu download` | 无水印 `xhscdn .mp4` |
| **抖音 / TikTok (`douyin` / `tiktok`)** | 自研 `iesdouyin` `_ROUTER_DATA` / 无头 XHR `play_addr` 去水印流解析 | 开源自托管 `Evil0ctal/Douyin_TikTok_Download_API` / `TikHub` | 去水印 `.mp4` |

> **合规与反爬边界**：遇到目标站点的滑块、CAPTCHA 或强制登录拦截时，`DomainAntiCrawlGuard` 立即触发冷却熔断并如实提示，绝不尝试暴力绕过验证码或内置私有签名破解算法。

---

## 工程架构

项目采用严格的前后端分层工程架构：

- **后端 (`src/videosearch/`) — 单向四层架构（SQLAlchemy 2.0 + FastAPI + Alembic）**：
  - `controllers/`：薄路由层（参数校验、依赖注入、HTTP / `SSE` 实时任务事件流推送，零直接数据库读写）；
  - `services/`：核心业务编排层（`collection` 漏斗采集与 SSE 事件广播、`grounding` 商品/App 原图溯源、`analysis` 多模态拆解与规律合成、`video` 视图聚合与 ASR/OCR 富化、`export` 分表嵌图 Excel 与二创复刻包、`media_health` 资产自愈）；
  - `repositories/`：纯数据访问层（封装 SQLAlchemy 2.0 类型安全查询与 SQLite FTS5 全文检索，不跨层提交事务）；
  - `entities/` & `core/`：9 张 SQLAlchemy 2.0 `DeclarativeBase` ORM 实体表、数据库会话工厂、Alembic 迁移与反爬限流熔断器；
  - `tests/test_structure_smoke.py`：全包导入探测 + ORM Mapper 完整性校验 + AST 静态分层越界守卫。
- **前端 (`web/`) — Vue 3 + TypeScript + Vite + Pinia + Element Plus + UnoCSS + SCSS**：
  - 极简浅色工作台设计体系（灵感广场卡片墙、行内可播片与点击分镜跳转的多维总表、Pacing DNA 规律洞察与 72h 涨速雷达、`EventSource` SSE 实时采集控制台、100% 无损母版原图灯箱）。

完整架构说明见 [docs/ARCHITECTURE_PLAN.md](docs/ARCHITECTURE_PLAN.md)。

---

## 快速上手

### 1. 安装后端与前端依赖

```powershell
# Python 3.12+ 后端依赖（推荐使用 uv）
uv sync --extra dev

# 编译前端工作台静态产物 (Vue 3 + TypeScript -> web/dist)
corepack pnpm --dir web install
corepack pnpm --dir web build
```

### 2. 初始化数据库与启动工作台

```powershell
# 初始化 SQLite WAL 数据库（9 张 ORM 表 + FTS5 全文索引）
uv run videosearch init-db

# 启动本地全栈可视化工作台 (http://127.0.0.1:8000)
uv run videosearch serve --host 127.0.0.1 --port 8000
```

### 3. 常用 CLI 命令

```powershell
# 多平台爆款三级漏斗采集 (bilibili | youtube | xiaohongshu | douyin | tiktok | meta_ads | tiktok_ads)
uv run videosearch hunt --query "自带线充电宝" --source bilibili --category ecommerce_product --limit 6 --max-harvest 2

# 商品官网穿透母版三视图原图（支持直链穿透，或凭视频型号词自动搜品牌官网）
uv run videosearch ground-product --video-id 1 --url "https://sharge.com/products/pouch-mini"
uv run videosearch ground-query --video-id 1 --brand "Lofree" --query "Flow84"

# VLM / 宿主协同筛除非目标商品杂图（保留 100% 未修改原始母版图）
uv run videosearch render-audit-sheet --entity-id 1
uv run videosearch commit-image-audit --file audit_payload.json

# 离线语音转写 (SenseVoiceSmall) + RapidOCR + 二维码扫描、规律简报与 72h 涨速雷达
uv run videosearch transcribe
uv run videosearch synthesize
uv run videosearch watch

# 本地资产完整性校验与导出（分表嵌图 Excel / 二创复刻包）
uv run videosearch verify-assets --fix
uv run videosearch export --output exports/viral_report.xlsx
uv run videosearch remake-kit --video-id 1

# 代码质量与分层架构测试
uv run ruff check src/ tests/
uv run pytest -v
```

## 许可证

MIT License — 详见 [LICENSE](LICENSE)。主仓库严守开源合规边界，不内置任何平台私有签名破解算法、绕过验证码逻辑或私有账号凭据。
