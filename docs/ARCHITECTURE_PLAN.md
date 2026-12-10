# VideoSearch — 开源全网爆款短视频与投流素材采集拆解系统（架构与 MVP 方案）

> **项目定位**：面向开源社区与 AI Agent 生态（Codex / Antigravity / Claude Code）的**本地优先（Local-First）爆款视频狩猎、多模态逐秒拆解与创意资产库系统**。
> - **开源协议**：MIT License（本地优先 Local-First 架构，开箱零云端强依赖）
> - **首批实跑赛道**：**金融微贷（国内外） + 短剧（爆款切片与投流素材）**，后续平滑扩展至交互式试玩广告、电商带货、AI 工具与泛娱乐爆款。
> - **外部协同策略**：飞书多维表格与 Notion 暂设为 `Pending`（仅在导出层预留抽象 Sink 接口，避免受个人云盘视频容量限制；所有原片与关键帧统一在本地管理并通过轻量 Web 工作台流式浏览）。

---

## 一、数据源全景对比：免费通道 vs 按量轻量 API vs 商业重型 SaaS

针对“有没有免费来源、付费 API 怎么收费、开源项目如何规避爬虫法务风险”三个核心问题，将国内外短视频与广告数据源按成本和合规性划分为三档：

### 1.1 免费来源清单（MVP 零成本起步组合，已核实可用）

| 来源通道 | 覆盖平台与赛道 | 费用与额度 | 能拿到的核心字段 | 接入方式与限制 |
| --- | --- | --- | --- | --- |
| **YouTube Data API v3 + `yt-dlp`** | YouTube Shorts 全球自然爆款（短剧出海切片、财经微贷科普、3C 好物） | **$0**（官方默认每天 **10,000 Units** 免费配额；搜索每次耗 100 Units，查视频/频道详情仅 1 Unit） | 精确播放量、点赞数、评论数、发布时间、频道粉丝数、官方字幕轨 | 官方合规 API Key，配合本机已装 `yt-dlp` 下载视频流与字幕。 |
| **Meta Ad Library（公开库 / 官方 API）** | Facebook / Instagram / Audience Network 全球投流（**出海短剧 ReelShort/DramaBox、海外现金贷 Cash Advance 主阵地**） | **$0**（网页公开检索；官方 API 免费，验证身份后支持欧盟全量广告及全球特定类目查询） | 广告视频高清流、文案、落地页、**起投日期（算连续在投天数）**、**同素材多计划复用数**、欧盟区曝光人数 | Playwright 无头检索公开广告库或调官方 Graph API；无自然点赞，靠**在投存活天数**判爆款。 |
| **TikTok Creative Center（Top Ads & Trending）** | TikTok 全球热门短视频（Trending Videos）与高表现商业广告（Top Ads，支持筛 `Financial Services`、`Games`、`Apps`） | **$0**（网页公开榜单，基础浏览免商业付费） | 视频流、真实时长、点赞数（部分）、行业标签、**CTR / CVR / 留存率官方分位评级（如 Top 10%）** | Playwright / HTTP 接口拉取榜单元数据，是免费源中唯一带官方转化分位信号的渠道。 |
| **Bilibili 公开接口 / `bili-cli`** | B 站热门榜、分区排行榜、关键词搜索（国内财经防坑/信贷科普、短剧解说、数码知识爆款） | **$0**（免登录可读搜索与详情） | 精确播放量、点赞、投币、**收藏**、转发、弹幕、UP 主粉丝数 | 直接复用本机 `agent-reach` 集成的 `bili-cli` 或公开 Web 接口。 |
| **本机浏览器登录态通道（`opencli` + Playwright）** | **小红书**、**抖音网页端**、**巨量创意公开精选案例**、Facebook、Instagram、X(Twitter)、Reddit | **$0**（复用本地 Chrome 已登录普通账号态） | 点赞、收藏、评论、作者粉丝数、案例拆解标签（抖音/小红书大多不对外公开非本人播放量，以赞藏评推算爆款） | 仅适合个人本机低频采集（建议单次 ≤50 条并加随机延迟），避免高频触发滑块验证码。 |
| **`Evil0ctal/Douyin_TikTok_Download_API`**（开源自托管） | 抖音 & TikTok 单链/主页/热榜解析与无水印视频下载（自带 MCP Server） | **$0**（GitHub 2.1 万+ Star，**Apache-2.0 开源协议**） | 无水印原片、封面、点赞/评论/收藏/分享统计、作者粉丝信息 | 通过 Docker 或独立进程本地部署，我们的系统通过标准 HTTP Provider 调用它。 |

> [!CAUTION]
> **开源合规红线（前车之鉴）**
> 原 7.2 万 Star 的国内热门爬虫仓库 `NanmiCoder/MediaCrawler` 目前**已彻底清空源码并永久停更**。为了让你的 `2_videoSearch` 能安全长期在 GitHub 开源：
> 1. **主仓库绝不硬编码任何平台私有加密签名逆向算法（如 `X-Bogus` / `a_bogus`）与账号 Cookie**；
> 2. 采集层统一抽象为 `BaseConnector` 插件协议——主仓库内置**官方 API、公开广告透明中心、`yt-dlp` 通用下载器、外部 HTTP/MCP 桥接器**；需要抖音/小红书深度抓取的用户可自由挂载本机 `opencli`、自托管的 `Douyin_TikTok_Download_API` 或下方几分钱一次的第三方 API Key。

### 1.2 需要付费的 API 与商业情报平台对比表

当你不想自己维护国内平台 Cookie/滑块，或需要大规模全量检索时，付费方案分**「按量付费轻量开发者 API（几十元起步，个人开源友好）」**与**「商业重型情报 SaaS（数千至数万元/年，企业投流团队向）」**两类：

| 平台 / API 名称 | 类型 | 覆盖范围 | 计费模式与参考价格（已核实公开定价） | 核心优势 | 局限性 / 是否建议现在买 |
| --- | --- | --- | --- | --- | --- |
| **TikHub API** | 轻量按量开发者 API | **抖音、TikTok、小红书**、YouTube、Instagram（支持搜索、热榜、达人主页、评论、星图） | **按次扣费，无月租**；新注册赠约 `$0.05` 测试金；基础详情约 **`$0.001/次`**，搜索类约 **`$0.01/次`**（充 $10 可跑数千次） | 国内抖音/小红书与海外 TikTok 一站式 JSON 接口，免维护签名与代理池，极省心 | 不含广告网络暗投素材库；**性价比最高，免费浏览器态不够用时首选候补** |
| **ScrapeCreators API** | 轻量按量开发者 API | **TikTok（自然+Ad Library）、Meta Ad Library、Google Ads**、Reddit、YouTube | **一次性预付点数，永不过期**；免费赠 100 Credits；Freelance 包 **`$47 / 25,000 次`**（约 `$1.88/千次`） | 点数不过期，无月费焦虑，专门覆盖海外社媒与三大公开广告库 | 不覆盖国内抖音/快手/小红书；**海外采集怕封 IP 时备选** |
| **Apify Store Scrapers** | 云端爬虫算力市场 | TikTok Top Ads / 视频搜索、Meta Ads Library、Instagram、YouTube 等上千个现成 Actor | 免费层每月赠 **`$5` 额度**；Starter `$19/月`；主流 TikTok/Meta Scraper 按结果计费约 **`$0.30 ~ $2.30 / 千条`** | 每月 `$5` 免费额度足够小批量定时抓几千条海外爆款元数据 | 国内平台（抖音/小红书）现成稳定 Actor 较少；**可直接白嫖每月 $5 免费层** |
| **DataEye ADX（短剧版 / 行业版）** | 商业广告情报 SaaS | **国内外短剧投流榜**、手游买量、金融等 9 大行业信息流广告监测 | 年付 SaaS 订阅：国内单一垂直模块（如短剧基线版）约 **`¥3,000/年` 起**；海外版与开放 API 按企业席位单独询价 | 国内短剧热力榜、关联落地页与投流素材归集最专业 | 价格偏企业级，开放 API 门槛高；**个人开源阶段无需购买** |
| **AppGrowing（中国版 / 国际版 MCP）** | 商业广告情报 SaaS + 官方 MCP | 国内（巨量/腾讯/快手/百度全媒体金融、短剧、游戏）；国际版（全球买量 + **HTML5 试玩广告提取**） | 订阅制 + 积分消耗：国际版标准订阅约 **`$399/月` 起**（国内版与高阶 AI Plus/Pro 企业套餐按年计费，高阶套餐才解锁 MCP/API Key，每次工具调用扣约 100 积分） | 原生支持 MCP，自带金融/短剧/可玩广告多维筛选与卖点预处理 | 中国版与国际版分开计费，成本高昂；**仅预留插件接口供有企业账号的用户选配，绝不作为前置依赖** |
| **蝉妈妈 / 飞瓜 / 考古加** | 国内短视频电商 SaaS | 抖音直播与带货爆款视频、达人转化估算、商品销量榜 | 网页会员约 **数百元/月 ~ 数千元/年**；企业开放 API 按年单独商务授权 | 唯一能估算国内抖音带货视频关联销售额/转化量级的渠道 | 贵且主要面向电商选品，金融微贷覆盖弱；**不建议现阶段采购** |

**选型结论**：MVP 阶段采用 **100% 免费方案（Meta Ad Library + TikTok Creative Center + YouTube Data API + 本机 `opencli`/自托管 `Douyin_TikTok_Download_API` + `yt-dlp`）** 跑通微贷与短剧；同时在代码里设计好统一的 `ProviderKey` 配置项，未来任何开源用户想花几美金接 `TikHub` / `ScrapeCreators` / `Apify` 都能零改代码即插即用。

---

## 二、需要设计全栈吗？前后端框架选型与协调机制

### 2.1 这个项目到底长什么样？（三种实际表现形式）

`VideoSearch` 不是一个只能黑底白字跑命令的爬虫脚本，而是一套**「同一内核、三种交互外壳」**的本地开源工具包，满足不同使用场景：

| 表现形式 | 用户怎么操作 | 你在屏幕上看到什么 |
| --- | --- | --- |
| **形态 1：Web 可视化工作台**<br>（主力日常复盘与选品界面） | 终端运行一行 `uv run videosearch serve`，浏览器自动弹出 `localhost:8000` 网页。 | **左墙右抽屉看板**：外层是按爆款分（S/A/B）排列的视频卡片墙；点开任意一条，**左侧播本地高清原片**（点右边 `00:05 核心卖点` 视频立刻跳到第 5 秒），**右侧并排展示反推锁定的【真实商品名称、价格、购买/详情链接、溯源证据链】以及【正·侧·背标准白底三视图资产卡】**。 |
| **形态 2：AI 编程助手插件**<br>（Codex / Antigravity / Claude Code Skill） | 无需开网页，直接在当前聊天框对 AI 说：*“帮我抓 10 条近期爆款折叠充电宝/微贷视频，反推真实商品并出三视图”*。 | Agent 自动在后台调本项目的 CLI 完成检索、筛爆款、抠实物图、联网核验同款 SKU，直接在对话里回复提炼好的爆款公式与商品清单。 |
| **形态 3：分表带图 Excel + 本地资产包**<br>（团队分发交付物） | 在网页点「导出 Excel」或跑 `videosearch export`。 | 生成按赛道分 Sheet 的 `.xlsx` 表格（内嵌视频关键帧、实物三视图缩略图、可点击的原视频链接与同款商品链接）及本地高清图文件夹，发给运营、买手或 AI 视频二创设计师即开即用。 |

- **克制边界（绝不过度设计）**：**不引入 Redis、Celery、Kafka、MinIO 或强制 Docker Postgres**。默认单机 SQLite + 本地磁盘媒体流 + Python 原生异步任务池，任何开发者 `git clone` 后 2 分钟内即可跑起来。

### 2.2 技术栈选型（与你现有技术栈完全同构）

| 层级 | 选型 | 选择理由 |
| --- | --- | --- |
| **后端框架** | **FastAPI** (Python 3.11+, `uv` 管理) | 原生异步、自动生成 OpenAPI 3.1 文档、天然契合 SSE 流式推送与 HTTP Range 视频分片响应，与你熟悉的 Engine / Agent 服务技术栈一致。 |
| **核心引擎 & CLI** | **Typer + Rich** | 同一套 `src/videosearch/` 核心服务层同时暴露为 `videosearch` CLI 命令（供跨端 Agent `SKILL.md` 直接调用）与 FastAPI 路由，绝不维护两套逻辑。 |
| **数据库 & ORM** | **SQLite (WAL + FTS5)** → 可选 PostgreSQL<br>**SQLModel (SQLAlchemy 2.0 + Pydantic v2) + Alembic** | 默认单文件 `data/videosearch.db` 零配置开箱即用；`SQLModel` 让数据库表定义、Pydantic 校验、FastAPI Schema 三合一；`Alembic` 负责版本迁移。 |
| **前端框架** | **Vue 3 (Composition API) + TypeScript + Vite** | 与你熟悉的 Web 前端技术栈一致；搭配 **Tailwind CSS + Shadcn-vue（或 PrimeVue/Element Plus）+ Pinia + TanStack Query**，开发极快。 |
| **媒体与自动化** | **FFmpeg / FFprobe + `yt-dlp` + Playwright** | 本机均已有基础或可由 `uv` 一键拉起，负责视频拉流、清晰度抽帧、字幕提取与试玩广告沙箱交互。 |

### 2.3 前后端如何协调（四条工程契约）

```mermaid
sequenceDiagram
  autonumber
  participant User as 用户 / Vue 3 前端 (或 Agent Skill)
  participant API as FastAPI 后端 (/api/v1)
  participant Worker as Async 任务执行器 & Agent 管线
  participant DB as SQLite (WAL) + 本地媒体库 (data/media)

  User->>API: POST /api/v1/jobs (赛道=金融微贷+短剧, 目标数=10, 最低爆款档=B)
  API->>DB: 创建 collection_jobs 记录 (status=running)
  API-->>User: 202 Accepted { job_id }
  User->>API: GET /api/v1/jobs/{job_id}/events (建立 SSE 实时订阅)
  API->>Worker: 异步启动三级漏斗采集流水线
  Worker-->>User: SSE event: stage=discovery (拉取候选元数据 48 条)
  Worker-->>User: SSE event: stage=viral_gate (爆款打分过滤，入围 10 条 S/A/B 级)
  loop 逐条或并发处理入围爆款
    Worker->>DB: 下载 MP4 + ffprobe 测时长 + 混合清晰度抽帧落盘
    Worker->>DB: Analyst Agent 多模态逐秒拆解 -> 写入 videos / segments / analyses
    Worker-->>User: SSE event: item_completed { video_id, title, viral_tier }
  end
  Worker->>DB: Synthesizer Agent 生成本批次《赛道爆款公式简报》并标记 job=completed
  Worker-->>User: SSE event: job_completed
  User->>API: GET /api/v1/videos?category=short_drama&tier=S,A
  API-->>User: 返回结构化列表 + 分镜时间轴 + 关键帧 URL
  User->>API: GET /media/videos/{id}.mp4 (HTTP Range: bytes=0-)
  API-->>User: 206 Partial Content 流式播放，点击卖点秒数直接跳帧
```

1. **契约同步（零手写重复接口类型）**：后端 FastAPI 自动导出 `openapi.json`，前端通过 `npx openapi-typescript http://localhost:8000/openapi.json -o web/src/api/schema.d.ts` 一键生成强类型客户端，后端改字段前端编译即感知。
2. **长耗时任务解耦（REST + SSE）**：采集、抽帧和 VLM 看片单批耗时 30 秒~3 分钟，绝不阻塞 HTTP 请求；统一返回 `job_id` 并通过 **SSE（Server-Sent Events）** 实时推送阶段进度条与单条完成事件，前端列表自动增量刷新。
3. **本地媒体流与防盗链失效隔离**：所有入围爆款视频和精选无水印关键帧全部落盘到 `data/media/`，FastAPI 实现带 `Accept-Ranges: bytes` 的流媒体端点。原平台链接哪怕次日下架或 CDN 签名过期，本地库依然能随时跳秒回放。
4. **开发期双服代理、发布期单进程托管**：开发时 Vite (`:5173`) 代理 `/api` 和 `/media` 到 FastAPI (`:8000`)；正式构建后 `web/dist` 直接由 FastAPI 托管静态路由，一条 `videosearch serve` 命令完整交付前后端。

---

## 三、开源仓库代码结构设计

兼顾 **Python 标准包（`src/` 布局）**、**Vue 3 前端工作台（`web/`）** 与 **跨 Harness Agent 插件包（`skills/` + 多端插件清单）**：

```text
videoSearch/
├── .gitignore
├── .env.example                       # API Key 与路径配置模板（绝不含真实密钥）
├── LICENSE                            # MIT 或 Apache-2.0 开源许可证
├── README.md                          # 开源快速上手、架构图、免 Key / 全栈两种运行指南
├── pyproject.toml                     # uv 项目配置、依赖声明与 `videosearch` CLI 入口
├── alembic.ini                        # 数据库迁移配置
│
├── .gemini/plugin.json                # Antigravity 插件清单（整仓作为插件安装时识别）
├── .agents/plugins/marketplace.json   # Codex 插件清单兼容
├── .claude-plugin/plugin.json         # Claude Code 插件清单兼容
│
├── docs/
│   └── ARCHITECTURE_PLAN.md           # 本架构与 MVP 设计文档
│
├── skills/                            # 跨 Harness Agent Skill（可 Junction 到 ~/.agents/skills/）
│   └── viral-video-collector/
│       ├── SKILL.md                   # 给 Codex / Antigravity 读的工作流指令与免 Key 子 Agent 拆片协议
│       └── references/
│           ├── viral-scoring-rules.md # 双轨爆款判定口径说明
│           └── taxonomy-and-schema.md # 三维分类法与输出 JSON/Excel 字段约定
│
├── src/
│   └── videosearch/                   # 核心后端与 CLI 共享 Python 包
│       ├── __init__.py
│       ├── config.py                  # pydantic-settings 配置中心
│       ├── cli.py                     # Typer CLI: `hunt` / `ingest` / `analyze` / `export` / `serve`
│       │
│       ├── db/                        # 数据持久层
│       │   ├── session.py             # SQLite WAL / PostgreSQL Engine 与 Session 管理
│       │   ├── models.py              # SQLModel 8 张核心表定义
│       │   ├── fts.py                 # SQLite FTS5 台词/标题/卖点全文检索触发器
│       │   └── migrations/            # Alembic 版本脚本
│       │
│       ├── schemas/                   # Pydantic v2 领域契约
│       │   ├── raw_candidate.py       # Stage 1 跨平台统一候选视频元数据
│       │   ├── creative_analysis.py   # Analyst Agent 强制结构化输出 Schema
│       │   └── api_dto.py             # 前后端 REST / SSE 交互 DTO
│       │
│       ├── connectors/                # Stage 1 可插拔采集连接器（无私有逆向硬编码）
│       │   ├── base.py                # BaseConnector 抽象协议 (discover / fetch_detail)
│       │   ├── meta_ad_library.py     # Meta 公开广告库（海外短剧 + 海外微贷主力）
│       │   ├── tiktok_creative.py     # TikTok Trending 爆款榜 + Top Ads 榜单
│       │   ├── youtube_shorts.py      # YouTube Data API v3 Shorts 搜索与热榜
│       │   ├── opencli_bridge.py      # 桥接本机 opencli（小红书/抖音/巨量公开页浏览器态）
│       │   ├── external_provider.py   # 对接自托管 Douyin_TikTok_Download_API 或 TikHub/ScrapeCreators
│       │   └── url_and_csv.py         # 任意公开视频 URL (yt-dlp) 与外部 CSV/JSON 导入器
│       │
│       ├── scoring/                   # Stage 2 确定性分类与爆款判定引擎
│       │   ├── classifier.py          # 三维分类规则预判器
│       │   └── viral_engine.py        # 自然社媒轨 + 商业投流轨双轨爆款评分器
│       │
│       ├── media/                     # Stage 3 确定性媒体处理管线
│       │   ├── downloader.py          # yt-dlp / HTTP 限速下载与 SHA256 去重
│       │   ├── probe.py               # ffprobe 精确时长、分辨率与容器 AIGC 元数据提取
│       │   ├── keyframes.py           # 0-3s 加密帧 + 镜头切变 + 清晰度过滤 + 二维码/小程序码扫码 (QR decode)
│       │   ├── audio_pacing.py        # ★ 音频与剪辑节奏指纹：BGM ID 聚类、平均镜头时长(ASL)、口播语速、开场音效峰值
│       │   ├── asr.py                 # 平台字幕优先提取 + 可选 Whisper 带时间戳转写
│       │   └── playable_sandbox.py    # (Phase 2) Playwright + MRAID 试玩广告自动录屏与离线归档
│       │
│       ├── grounding/                 # ★ 核心创新层：全暗门穿透溯源、六路真实三视图补齐与分类型母版原图包
│       │   ├── profile_hopper.py      # 穿透卖家主页橱窗 + Bio官网 + Linktree聚合页展开 + 移动端UA追踪H5留资落地页
│       │   ├── clue_extractor.py      # 汇总 JSON-LD、作者置顶挂链、画面二维码URL、搜索口令词、ASR型号、包装微距OCR
│       │   ├── entity_resolver.py     # 双端交叉检索(卖家销售页 + 1688/Amazon/AppStore源头页) + VLM几何同款核验
│       │   ├── three_view_hunter.py   # ★ 六路真实三视图补齐：360°展台序列/SKU变体JSON、Amazon/1688净图借用、说明书PDF尺寸图、4K测评长视频借帧、同商品跨视频拼图、FCC/外观专利六视图
│       │   ├── master_image.py        # CDN 缩略参数剥离还原母版原图 (Shopify/OSS/天猫/AppStore 无损直取)
│       │   └── asset_pack_builder.py  # 自适应封装：实物(三视图+实拍) / App与H5(1024px图标+商店UI+H5留资长图) / 短剧(海报+剧照)
│       │
│       ├── agents/                    # 智能体编排层（兼容外部 VLM API 与宿主免 Key 半自动模式）
│       │   ├── hunter.py              # Hunter Agent：需求扩词、跨源配额调度、不足自动补搜
│       │   ├── analyst.py             # Analyst Agent：看拼图+口播，输出分镜卖点、AI 核验、关键帧定位
│       │   ├── grounder.py            # ★ Grounder Agent：多源证据交叉锁定真实商品 SKU / 剧名 / App 并编排三视图
│       │   ├── synthesizer.py         # Synthesizer Agent：跨样本提炼赛道爆款公式简报
│       │   └── prompts/               # 版本化系统提示词模板
│       │
│       ├── exporters/                 # 导出与下游二创生产衔接接口
│       │   ├── excel_exporter.py      # 按赛道分 Sheet、内嵌高清原图缩略图的 .xlsx 导出器
│       │   ├── remake_kit_exporter.py # ★ 一键导出二创生产包（母版原图集 + 改编分镜脚本 + 节奏语速参数 + 合规提示）
│       │   └── sink_interface.py      # 预留 BaseSink 接口（飞书 / Notion Pending 扩展位）
│       │
│       └── api/                       # FastAPI Web 服务端
│           ├── app.py
│           ├── worker.py              # 基于 asyncio 的本地后台任务队列
│           └── routers/
│               ├── videos.py          # 多维筛选、全文搜索、详情与分镜读取
│               ├── jobs.py            # 采集任务创建与 SSE 实时进度流
│               ├── exports.py         # 一键生成并下载分表 Excel / JSON
│               └── media.py           # 支持 HTTP Range 的本地视频与关键帧流服务
│
├── web/                               # Vue 3 + TypeScript + Vite 前端工作台
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│       ├── api/                       # openapi-typescript 自动生成的类型与请求封装
│       ├── views/
│       │   ├── ExploreView.vue        # 爆款卡片墙（赛道/S-A-B等级/流量类型/AI标记多维过滤）
│       │   ├── HuntConsoleView.vue    # 发起采集任务 + SSE 实时漏斗进度监控
│       │   └── InsightsView.vue       # 赛道爆款公式与高频前 3 秒钩子统计看板
│       └── components/
│           ├── VideoBreakdownDrawer.vue # 左侧播放器 + 右侧分镜时间轴（点击秒数直跳）
│           └── KeyframeGallery.vue    # 多角度产品图 / 关键画面高清对比画廊
│
└── tests/                             # 单元测试（爆款打分公式、Schema 校验、抽帧管线）
```

---

## 四、数据库与 ORM Schema 详细设计

### 4.1 需要的 ORM 与数据层组件

1. **`SQLModel` (`>=0.0.22`)**：作为主 ORM 层（底层直接封装 **SQLAlchemy 2.0** 与 **Pydantic v2**）。一张表定义同时承担 ORM 持久化与 API 序列化，非常适合 FastAPI + AI 结构化工程。
2. **`SQLAlchemy 2.0` + `aiosqlite`**：开启 SQLite `WAL (Write-Ahead Logging)` 模式与 `foreign_keys=ON`，解决后台采集线程写库与前端 Web 并发读库的锁冲突；未来切 PostgreSQL 只需把 `DATABASE_URL` 换成 `postgresql+psycopg://...`。
3. **`Alembic`**：管理 Schema 演进迁移，确保开源用户升级版本时本地已采集的数千条爆款数据不丢失。
4. **`SQLite FTS5` 虚拟表**：对视频标题、ASR 口播全文、画面花字、卖点拆解描述建立本地毫秒级全文检索（例如一键搜出库里所有台词提到“免押”“三分钟到账”或“离婚协议”的爆款片段）。

### 4.2 实体关系图（ER Diagram，升维为「1 个真实标的 ↔ N 条爆款视频」资产图谱）

将 **`promoted_entities` 升维为独立主中枢**（一对多关联 `videos`）：当不同平台、不同账号的 10 条爆款都在推同一款充电宝、同一个微贷 App 或同一部短剧时，自动聚合成**「同标的爆款家族」**，不仅母版原图只需存一份，还能直接横向对比**“同一个产品别人试出了哪几种爆款开场钩子”**。

```mermaid
erDiagram
  COLLECTION_JOBS ||--o{ VIDEOS : "discovers_or_updates"
  CREATORS ||--o{ VIDEOS : "publishes"
  PROMOTED_ENTITIES ||--o{ VIDEOS : "clusters_viral_variants"
  PROMOTED_ENTITIES ||--o{ VIDEO_ASSETS : "owns_master_originals"
  VIDEOS ||--o{ VIDEO_METRIC_SNAPSHOTS : "tracks_72h_velocity"
  VIDEOS ||--|| VIRAL_EVALUATIONS : "scored_by"
  VIDEOS ||--o| VIDEO_ANALYSES : "broken_down_by"
  VIDEOS ||--o{ VIDEO_SEGMENTS : "timeline_splits"
  VIDEOS ||--o{ VIDEO_ASSETS : "stores_video_frames"
  VIDEO_ASSETS ||--o{ VIDEO_SEGMENTS : "evidences"

  COLLECTION_JOBS {
    string id PK
    string query_prompt
    string target_categories_json
    string connectors_json
    string status "pending|running|completed|failed"
    int discovered_count
    int viral_passed_count
    int analyzed_count
    string synthesis_report_md
    datetime created_at
  }

  CREATORS {
    int id PK
    string platform
    string platform_creator_id
    string handle_or_name
    string avatar_url
    string profile_url "点击头像进入的主页链接"
    string bio_official_site_url "主页简介提取的卖家官网/独立站"
    string storefront_url "主页商品橱窗/店铺页链接"
    int follower_count
    float median_views_baseline
    float median_likes_baseline
    datetime updated_at
  }

  VIDEOS {
    int id PK
    string dedup_key UK "platform:platform_video_id"
    string platform "douyin|tiktok|meta_ads|youtube|xhs|bilibili"
    string platform_video_id
    int creator_id FK
    int promoted_entity_id FK "指向归一化后的真实商品/App/短剧实体"
    string last_job_id FK
    string source_url
    string title
    boolean is_title_generated
    string traffic_type "organic_viral|paid_ad|native_spark_ad"
    string vertical_category "finance_microloan|short_drama|playable_game|..."
    string sub_category
    float duration_sec
    string resolution
    string bgm_music_id "平台原声/BGM ID，用于爆款神曲聚类"
    string bgm_title
    float avg_shot_len_sec "平均镜头时长ASL(秒)，衡量剪辑快慢压迫感"
    int cuts_first_3s "前3秒切镜次数"
    string ai_disclosure "视频中未标明 | AI(具体标签与秒数)"
    string local_video_rel_path
    string file_sha256
    int latest_views
    int latest_likes
    int latest_favorites
    int latest_comments
    int latest_shares
    string impressions_range
    int active_ad_days
    float disclosed_cvr
    string platform_cvr_tier
    boolean watch_72h_active "是否纳入72小时早期黑马复测队列"
    datetime published_at
    datetime collected_at
  }

  VIDEO_METRIC_SNAPSHOTS {
    int id PK
    int video_id FK
    int views
    int likes
    int favorites
    int comments
    int shares
    int active_ad_days
    int ad_variant_count
    datetime captured_at
  }

  VIRAL_EVALUATIONS {
    int id PK
    int video_id FK
    string scoring_track "organic_track|ad_longevity_track"
    string viral_tier "S|A|B|C"
    float viral_score "0.0 ~ 100.0"
    float breakout_ratio "播放或赞藏 / 粉丝基线"
    float weighted_engagement_rate
    float daily_velocity_score
    float ad_longevity_score
    string matched_reasons_json
    datetime evaluated_at
  }

  VIDEO_ANALYSES {
    int id PK
    int video_id FK
    string summary_overview
    string hook_type "冲突耳光|痛点账单|反常识悬念|视觉奇观|..."
    string hook_first_3s_desc
    int speech_wpm "口播语速(字/分钟)"
    string creative_format
    string value_proposition
    string proof_mechanism
    string audience_motivation
    string viral_formula "一句话可复用爆款脚本公式"
    string compliance_flags_json "★ 广告合规扫描(如微贷利率披露/违规承诺词预警)"
    string transcript_full_text
    string ocr_highlights_text
    string model_name
    datetime analyzed_at
  }

  VIDEO_SEGMENTS {
    int id PK
    int video_id FK
    int seq_order
    float start_sec
    float end_sec
    string segment_role "hook|pain_point|selling_point|twist|proof|cta"
    string visual_description
    string dialogue_or_caption
    int primary_asset_id FK
  }

  VIDEO_ASSETS {
    int id PK
    int video_id FK
    int entity_id FK
    string asset_type "contact_sheet|three_view_orig|real_shot_orig|app_icon|app_ui_screen|drama_poster|playable_html"
    string asset_slot "front|side|back_or_detail|real_shot|icon_1024|store_screen|in_video_ui|poster"
    string provenance "official_site_orig|storefront_orig|app_store_orig|video_lossless_frame"
    string original_source_url "剥离缩略后缀后的母版原图 URL"
    int width_px
    int height_px
    float timestamp_sec
    string angle_or_ui_note "正面原图|官网场景实拍|App图标|测额内部页|短剧海报"
    float sharpness_score
    string local_rel_path
  }

  PROMOTED_ENTITIES {
    int id PK
    string entity_key UK "全局唯一标的键: sku:anker:a1654 | app:cn:duxiaoman | drama:reelshort:xxx"
    string entity_kind "physical_product|software_app|h5_lead_form|short_drama_series|playable_game"
    string canonical_name "锁定的真实商品名 / App名 / 原剧全名"
    string brand_or_developer "品牌方 / App开发者或持牌主体 / 剧场出品方"
    string model_or_bundle_id "商品型号SKU / App Bundle ID"
    string seller_price_display "卖家销售价 / App评分信息"
    string source_wholesale_price "1688/源头同款参考底价(白牌商品选品用)"
    string official_site_url "卖家品牌官网或H5投放落地页"
    string primary_store_url "主页橱窗商品页 / App Store页 / 剧集播放页"
    string wholesale_or_alt_urls_json "1688/Amazon/速卖通等源头同款页(补齐白底三视图用)"
    string asset_pack_mode "product_3view_and_realshot | app_icon_screens_and_h5 | drama_poster_and_stills"
    string match_level "exact_match|generic_whitelabel|category_only"
    float grounding_confidence "0.0 ~ 1.0"
    string evidence_chain_json "溯源证据链: 主页橱窗/Bio聚合页/画面二维码/口令/台词OCR/以图搜款"
  }
```

### 4.3 核心 SQLModel 代码落地形态（可直接写入 `models.py`）

```python
from datetime import datetime, timezone
from typing import Optional
from sqlmodel import Field, Relationship, SQLModel, UniqueConstraint


class Video(SQLModel, table=True):
    __tablename__ = "videos"
    __table_args__ = (UniqueConstraint("dedup_key", name="uq_videos_dedup_key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    dedup_key: str = Field(index=True, description="全局幂等去重键: {platform}:{platform_video_id}")
    platform: str = Field(index=True)
    platform_video_id: str
    creator_id: Optional[int] = Field(default=None, foreign_key="creators.id", index=True)
    last_job_id: Optional[str] = Field(default=None, foreign_key="collection_jobs.id", index=True)

    source_url: str
    title: str
    is_title_generated: bool = Field(default=False)

    # 三维分类核心列
    traffic_type: str = Field(index=True, description="organic_viral | paid_ad | native_spark_ad")
    vertical_category: str = Field(index=True, description="finance_microloan | short_drama | ...")
    sub_category: Optional[str] = Field(default=None, index=True)

    # 媒体硬指标
    duration_sec: Optional[float] = None
    resolution: Optional[str] = None
    ai_disclosure: str = Field(default="视频中未标明", index=True)
    local_video_rel_path: Optional[str] = None
    file_sha256: Optional[str] = Field(default=None, index=True)

    # 最新互动与投放冗余列（加速列表页多维排序，历史曲线存 snapshots 表）
    latest_views: Optional[int] = Field(default=None, index=True)
    latest_likes: Optional[int] = Field(default=None, index=True)
    latest_favorites: Optional[int] = None
    latest_comments: Optional[int] = None
    latest_shares: Optional[int] = None
    impressions_range: Optional[str] = None
    active_ad_days: Optional[int] = Field(default=None, index=True)
    disclosed_cvr: Optional[float] = None
    platform_cvr_tier: Optional[str] = None

    published_at: Optional[datetime] = Field(default=None, index=True)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
```

---

## 五（核心差异化创新）、主页/官网穿透溯源与「分类型原图资产包」（实物三视图+实拍图 vs App 图标+内部截图）

普通爬虫只看单条视频表面，既拿不到真实商品详情，也容易把实物、App、短剧胡乱塞进同一套截图字段里。本模块坚持两条硬原则：**① 顺着卖家头像穿透主页、橱窗与品牌官网拿一手原图；② 按标的类型（实物 vs App vs 短剧）自适应组装最契合的真实原图资产包，拒绝强套三视图、拒绝默认用 AI 假图充数。**

### 5.A 五步穿透防盲猜溯源链路（新增「头像 → 卖家主页 → 橱窗 / 卖家官网」一级路径）

```mermaid
flowchart LR
  V["入围爆款视频"] --> P1["Step 1 直链解析\n广告落地页 / 简介挂载链 / 置顶评论链"]
  V --> P2["Step 2 ★ 头像穿透卖家主页\n进作者/广告主主页 -> 抓【主页橱窗/Shop商品栏】\n+ 抓【Bio 品牌官网 / 独立站域名】"]
  P1 & P2 -->|"仍未拿到详情页时"| P3["Step 3 视频内硬线索提取\nASR口播品牌型号 + 包装微距OCR + 作者本人置顶挂链"]
  P3 --> P4["Step 4 外部交叉检索\n品牌官网/电商搜索 + App Store官方检索 + 实物框反向搜图"]
  P1 & P2 & P4 --> P5["Step 5 VLM 同款核验与 CDN 母版原图还原\n核对几何外观/Logo 一致性 (输出置信度)\n剥离 CDN 缩略后缀，直取 1000px~3000px 未压缩原图"]
```

- **为什么「穿透卖家主页与卖家官网」极其关键**：
  1. 绝大多数品牌投流号与垂直带货号虽然不在单条爆款标题里放外链，但**点击头像进主页**后，简介（Bio）里直接挂着品牌独立站官网（如 Shopify 品牌站），或主页自带「商品橱窗 / TikTok Shop / 小红书店铺」栏，爆款对应的同款商品就在置顶前三位；
  2. 进入**卖家品牌官网详情页**后，不仅能拿到顶部的多角度标准白底原图，还能一次性抓取详情页下方的**高清场景实拍原图与买家实拍图（Real-Shot Originals）**。

### 5.B 坚持「100% 真实原图直取」的技术手段（`master_image.py`）

网页 `<img>` 标签默认加载的往往是被压缩裁剪过的缩略图。系统内置 **CDN 母版原图 URL 还原规则**，下载前自动还原出服务器上的未压缩原图：
- **Shopify / 品牌独立站**：剥离文件名中的 `_480x480`、`_720x` 及 `?width=` 参数，直取 `2048×2048` 母版原图；
- **国内电商 / 阿里云 OSS / 腾讯云 COS**：剥离 `_{w}x{h}q90.jpg`、`?x-oss-process=image/resize...`、`?imageView2/...`，直取卖家上传的原始大图；
- **Apple App Store / Google Play**：通过 Apple 官方免费免 Key 的 **iTunes Search API**（`itunes.apple.com/search`）拿到图标与内部截图 URL 后，将分辨率槽位替换为 `1024x1024bb.png` 与原始无损尺寸截图；
- **视频内补充帧**：直接从最高码率原视频流按原始分辨率无损导出 PNG 原帧（可选附带一份 `rembg` 去背景透明原图，同时保留未裁切原帧备查；**主流程默认关闭 AI 脑补生图，确保库内每一张图都是真实原图**）。

### 5.C 按标的类型自适应的「三套原生资产包」（不给 App 硬套三视图！）

工作台详情抽屉与 Excel 导出器会根据识别出的 `entity_kind` 自动切换最合理的视觉资产结构：

| 标的类型 (`entity_kind`) | 适用赛道 | 采集的文字档案 | 采集的**原图视觉资产包**（全部存母版原图） |
| --- | --- | --- | --- |
| **1. 实物商品**<br>(`physical_product`) | 电商带货、消费品常规广告、奇特好物爆款 | 真实商品名、品牌/卖家、型号 SKU、售价、**卖家官网详情页链接**、主页店铺链接 | **① 实物三视图原图**：优先从卖家官网/店铺画廊归类出 `正视原图`、`侧视/45°原图`、`背视/细节接口原图`（缺失视角用视频无损翻转特写原帧补充，绝不强行造假）<br>**② 卖家官网/主页实拍原图组**：真实使用场景与质感实拍大图 |
| **2. App 应用**<br>(`software_app`) | **金融微贷 App**、AI 与效率工具、非试玩买量手游 | App 官方全称、开发者/持牌主体、应用商店评分、官网落地页、App Store / Google Play 下载页 | **① 高清 App 图标原图**（1024×1024 无损 Icon）<br>**② 应用商店官方内部页面截图组**（5~8 张商店原图 UI）<br>**③ 视频内核心业务流实操截图**（例如金融微贷：`额度展示首页 → 费率/资料填写页 → 审批到账结果页`） |
| **3. 短剧内容**<br>(`short_drama_series`) | 国内外短剧投流切片、剧场爆款自然切片 | 被切片隐去的**真实原剧全名**、总集数/题材、出品剧场、播放载体（红果 / ReelShort / DramaBox）链接 | **① 官方竖版剧集高清海报原图**<br>**② 承载播放端 App/小程序高清图标**<br>**③ 视频内片名卡原帧 + 男女主高光冲突剧照原帧** |
| **4. 交互试玩游戏**<br>(`playable_game`) | HTML5 / WebGL 轻交互游戏广告 | 关联正式游戏名称、发行商、商店页链接、试玩在线入口与本地离线包路径 | **① 游戏高清 App 图标原图 + 商店内部实机截图**<br>**② 试玩实测三态原图**（`首屏手势引导 → 交互反馈特效 → Endcard 下载卡`） |
| **5. H5 线索表单页**<br>(`h5_lead_form`) | **金融微贷 H5 测额获客**、保险/教培/本地生活留资广告 | 投放主体、表单步骤数、索取字段清单（如手机号/额度需求/城市）、移动端真实落地页 URL | **① 移动端 UA 渲染的 H5 落地页原图长截图**<br>**② 表单分步交互状态截图 + 资质/利率合规公示区特写** |

### 5.D 实物真实三视图的「六路原图补齐矩阵」（`three_view_hunter.py`）

只靠“视频抽帧 + 卖家主页橱窗 + 卖家官网首屏图”在实战中仍有约 40% 概率凑不齐干净的正·侧·背三视图（常见卡点：官网首屏全是模特氛围海报、国内电商主图铺满“买一送一”牛皮癣促销大字、15 秒投流短视频剪辑太快只拍了正面）。

为确保 **100% 获取真实原图（绝不默认用 AI 假图充数）**，当主图画廊凑不齐三个正交视角时，系统按以下六条真实渠道依次补齐：

| 优先级 | 补齐渠道 | 解决什么实战卡点 | 技术实现原理 |
| --- | --- | --- | --- |
| **1** | **网页底层 360° 旋转展台帧序列 / 官方 `.glb` 3D 模型 / 多色 SKU 隐藏变体 JSON** | 首屏轮播图只有 1~2 个角度，隐藏的多角度白底图没渲染在首屏 DOM 中 | 解析 Shopify/电商页面底层 `variants` JSON（不同颜色 SKU 常挂不同角度净图）；嗅探 `Magic360 / Spin-Viewer` 旋转图集（底层是每隔 10°~15° 棚拍的 24~36 张白底原图，直接按 `0° / 90° / 180°` 取三张即教科书级正交三视图）；若捕获卖家官方 `.glb/.gltf` 模型则正交相机无损拍三面。 |
| **2** | **跨平台「净图借用」（向 Amazon 强制纯白底区 & 1688 跨境白底图包借图）** | 抖音/淘宝/独立站卖家的图全是满屏促销文字水印（“牛皮癣图”） | Amazon 官方强制规定商品主图及部分副图必须是 `RGB(255,255,255)` 纯白底且零文字水印；1688 代工厂页普遍提供无字「跨境白底图包」。锁定同款型号或以图搜款后，跨平台拉取对应的无字纯净白底多角度母版原图。 |
| **3** | **详情页底部「规格尺寸结构图」与官网「产品说明书 PDF（User Manual）」** | 品牌官网首屏全是生活场景照，找不到规整的侧面厚度与背面接口图 | 扫描电商详情长图最底部的「产品参数 / 尺寸标注图（Dimension Sheet）」以及官网 Support 栏目的 `.pdf` 说明书前 3 页——工厂说明书与参数表几乎必含最标准的正视、侧视与背面接口结构图（PDF 矢量渲染清晰度极高）。 |
| **4** | **向 YouTube / B 站「同款 4K 开箱测评长视频」跨源借帧** | 15 秒竖屏投流短视频画质糊、手部遮挡重、全程没拍背面 | 一旦锁定精确商品名称/型号（如 `Anker A1654`），自动调用本机免费的 `yt-dlp` / `bili-cli` 搜一条同款 **4K 横屏开箱测评长视频（`"{型号} 开箱 / unboxing"`）**——测评博主的固定机位外观环绕展示段光线均匀、慢速 360° 翻转，从中无损抽正/侧/背原帧清晰度远超原广告短视频。 |
| **5** | **同卖家 / 同商品家族「跨视频多角度拼图」** | 当前这条爆款视频只拍了正面使用，没拍侧面和背面 | 依托 `promoted_entities (1:N)` 实体图谱，自动检索该卖家主页下或同商品家族关联的其他开箱/细节投流视频，跨视频互补提取缺失的侧面或背面高清原帧。 |
| **6** | **公开硬件认证库与外观专利库（FCC ID / Google Patents 标准六视图）** | 3C 数码、蓝牙无线、小家电、智能硬件新品全网都只有精修宣传海报 | 凡带无线/蓝牙/充电功能的海外爆品，依法在公开的 `fccid.io` 提交实验室纯白底 **External Photos（正/背/左/右/顶/底标准六面实拍高清原图）**；外观专利库则法定公开**主视/后视/左视/右视/俯视/仰视标准七视图**。识别出型号或包装 FCC ID 后直接拉取官方备案六视图。 |

### 5.E 其余五大深度增强机制（已剔除易受控评水军干扰的评论区统计）

1. **破解卖家藏链接的「四大暗门」**：
   - **Bio 多链接聚合页穿透**：自动展开 `Linktree / Beacons` 等多按钮导航页，按当前视频商品词/缩略图精准匹配单品页；
   - **移动端 UA 伪装与微贷 H5 留资漏斗抓拍**：全程用真实 iOS/Android 移动端 UA 防屏蔽（Cloaking）追踪重定向；遇到微贷 H5 测额表单自动保存原图长截图并提取留资步骤；
   - **画面二维码扫码 + 平台搜索口令提取**：`QR Decoder` 毫秒级解码片尾二维码/小程序码，并提取口播/花字里的平台搜索口令（仅读取作者本人置顶挂链，不采信普通评论区以防控评水军误导）；
   - **白牌爆品「双端溯源」（卖家溢价销售页 + 1688/Amazon 源头同款页）**：既看卖家独立站溢价包装话术，又反查源头底价与工厂白底原图。
2. **音频与剪辑节奏指纹（`audio_pacing.py`）**：
   - 本地 `ffmpeg` 零成本提取：**BGM ID 溯源**（爆款神曲聚类）、**前 3 秒切镜次数与全片平均镜头时长（ASL）**、**口播语速（字/分钟）**及**开场 1 秒音效钩子峰值**。
3. **「1 个真实标的 ↔ N 条爆款视频」家族聚类（横向对比钩子矩阵）**：
   - 数据库以 `PROMOTED_ENTITIES` 为中心聚合推广同一商品/同一微贷 App/同一部短剧的所有爆款视频，支持在工作台并排对比**“同一产品不同爆款账号试出的前 3 秒钩子矩阵”**。
4. **赛道合规风控扫描 + 一键导出「二创生产包（Remake Kit）」**：
   - 针对金融微贷扫描年化利率合规公示与高危封号承诺词；一键打包 `母版原图集（实物三视图+实拍 / App 1024px图标+内部UI） + 脱敏改编分镜脚本 + 语速/镜头时长节奏参数`，直接对接编导翻拍或心影等下游 AI 视频生产流。
5. **72 小时早期黑马追踪雷达（`videosearch watch`）**：
   - 对刚发布 `<72 小时` 的低粉潜力黑马次日轻量复刷一次互动数，按 **24h 真实涨速斜率**第一时间抓出正在起飞的新爆款。

### 5.F 跨平台低维护工程实现：为什么不需要手写脆弱的“点头像坐标”与成千上万套 HTML 规则？

针对“不同平台头像位置不同、卖家官网各有各的网页模板、网站改版怎么办”这一核心工程痛点，采用**「平台层与落地页层 `N + 1` 解耦」+「四层反脆弱解析栈」+「凑齐即停瀑布流」**：

1. **进卖家主页绝不靠“模拟鼠标找头像点击”**：
   - 95%+ 的短视频与广告数据源在返回视频基础元数据 JSON 时，**直接自带作者唯一 ID 与主页标准 URL**（例如 `yt-dlp -J` 对 TikTok/YouTube/B站/IG 统一输出 `uploader_url` 与 `channel_url`；Meta Ad Library 直接返回 `page_id` 可直拼广告主主页）。网站前端把头像从左边改到右边、混淆 CSS 类名，对程序**零影响**。
2. **面对成千上万个长相各异的卖家官网，不写死 CSS 选择器，走「四层反脆弱提取栈」**：
   - **第 1 层：全球电商通用机器协议层（覆盖 ~80% 正规官网与电商页，前端改版也不坏）**
     - **Shopify 公开 `.json` 捷径**：海外 70%+ 投流独立站基于 Shopify，任意商品页 URL 后追加 `.json` 即可免解析 HTML 直接拿到包含全部多色变体（`variants`）和未裁剪母版原图（`images[].src`）的官方纯净 JSON；
     - **`Schema.org JSON-LD` 与 `OpenGraph`**：所有需要做 Google SEO 与广告投放的站点都会在 `<script type="application/ld+json">` 中内置标准 `@type: "Product"` 结构（含商品名、SKU、价格、主图数组）；
     - **SSR 状态树直读**：Next.js / Nuxt / 现代电商页直接读取 `<script id="__NEXT_DATA__">` 或 `window.__INITIAL_STATE__` 数据树。
   - **第 2 层：浏览器网络响应流嗅探（Network Asset Sniffing，与 DOM 布局完全无关）**
     - Playwright 加载页面时直接监听底层网络响应：凡是请求了 `.glb/.gltf` 模型、连续编号的 `360° 旋转序列图`、宽高 `>800px` 的大图资源或 `.pdf` 说明书，直接在网络层捕获原图 URL，无视前端按钮叫什么名字。
   - **第 3 层：外跳域名语义过滤（解析主页 Bio / Linktree 聚合页）**
     - 不匹配随机混淆的 CSS class，直接提取页面所有 `<a href>` 的目标域名与路径特征（过滤平台自身导航链接，锁定外跳独立域名、`/product/`、`/shop/`、`itunes.apple.com`、`play.google.com`）。
   - **第 4 层：LLM 精简链接树自愈指认（最后 5% 非标怪异网页兜底）**
     - 前三层均未命中时，将剔除样式脚本后的**候选 `<a>/<img>` URL 清单 + 首屏截图**交由多模态模型从真实存在的 URL 列表中指认商品图与购买链接（从已有 URL 中选，绝不编造假链接），实现网页改版自动兜底不报错。
3. **六路三视图不是每个平台各写一套（`N × 6`），而是全局共用一套引擎并「凑齐即停（Short-Circuit）」**：
   - 不同视频平台只在“拉视频和主页 URL”这一步有 4~5 个轻量 Connector；进入商品溯源与三视图阶段后 **100% 共用同一套 `three_view_hunter.py`**。
   - 系统维护 `{正视, 侧视, 背视/细节}` 槽位板：第 1 路（官网 `.json` / `JSON-LD` / `360°序列`）在 3 秒内填满三个无水印原图槽位就**立刻短路结束**，不再跑后 5 路；只有缺视角或图片带满屏促销字时，才依次触发 Amazon/1688 借净图 → 说明书尺寸图 → 4K 测评长视频借帧。

---

## 六、爆款视频采集的四大基础机制设计

### 6.1 采集如何实现：三级漏斗法（省 80% 带宽、磁盘与大模型 Token）

绝不“搜到什么就全量下载分析”，而是分三级漏斗推进：

1. **Stage 1：轻元数据广撒网（Discovery，只拉列表 JSON，0 视频下载）**
   - 按检索任务并发请求对应 Connector（例如一次拉回 50~100 条候选视频的标题、链接、发布时间、点赞/播放/收藏、作者粉丝数，或广告库的起投时间与在投组数）。
   - 先用 `dedup_key` 对照本地 SQLite：已存在则仅追加一条 `video_metric_snapshots` 更新涨速，不重复下载媒体。
2. **Stage 2：爆款闸门初筛（Viral Gate，纯数学毫秒级打分，淘汰 80% 平庸视频）**
   - 运行 5.3 节的双轨爆款判定器，仅放行评级达到 **`B 级（潜力黑马）` 及以上**（或用户指定 Top K）的视频进入下载队列。
3. **Stage 3：深度媒体获取与取证（Deep Harvest，仅针对入围爆款）**
   - 令牌桶限速下载无水印/高清原片 → 计算 `file_sha256`（拦截跨账号搬运的完全相同视频文件！）→ `ffprobe` 提取精确秒数与容器 AIGC 标签 → **混合清晰度抽帧**（`0.3s / 1.2s / 2.5s` 前三秒钩子必采 + 全片镜头切变采样 + 拉普拉斯方差剔除模糊帧 + 首尾帧四角水印放大图）→ 优先读取原平台内嵌字幕轨（无字幕轨再按需调轻量 Whisper ASR）→ 拼装单张带精确秒数编号的 `contact_sheet.jpg` 送入拆解 Agent。

### 6.2 视频如何分类：三维正交分类体系（解决自然爆款与广告混采时的概念冲突）

单维分类无法回答“一条真人口播形态的金融微贷原生投流爆款归哪类”。系统将分类拆成三个正交维度：

| 维度 | 字段名 | 枚举值设计 | 作用 |
| --- | --- | --- | --- |
| **1. 流量属性** | `traffic_type` | `organic_viral`（自然爆款）<br>`paid_ad`（纯广告库投流）<br>`native_spark_ad`（原生达人商单/挂车投流） | 决定走哪套爆款判定公式（自然互动轨 vs 投流存活轨） |
| **2. 行业/内容赛道** | `vertical_category` + `sub_category` | - `finance_microloan`（金融微贷：消费贷 / 海外现金贷 / 账单分期 / 征信科普）<br>- `short_drama`（短剧：女频豪门逆袭 / 男频战神赘婿 / 悬疑反转 / 海外狼人契约）<br>- `playable_game`（交互试玩与手游）<br>- `ecommerce_product`（实物电商与奇特好物）<br>- `ai_knowledge_tool`（AI 工具与知识干货口播）<br>- `general_viral`（泛娱乐情绪/热点爆款） | **决定 Excel 分哪个 Sheet、以及按哪个赛道的基线水位打分** |
| **3. 制作与叙事形态** | `creative_format` + `ai_disclosure` | 形态：`情景剧切片` / `真人痛点口播` / `App 录屏实操` / `多角度实物开箱` / `HTML5 试玩`<br>AI 标记：`视频中未标明` vs `AI（标注原文与出现秒数）` | 支持跨行业横向找规律（例如：“看所有赛道里用【App 录屏实操】做卖点的 S 级爆款”） |

### 6.3 爆款如何判定：双轨归一化评分模型（拒绝唯播放量论）

千万粉大 V 发一条 5 万播放是扑街，1,000 粉小号发一条 8 万播放是神级脚本；而广告库没有点赞数，连续烧钱投 30 天不停的才是真赚钱爆款。因此系统内置**双轨打分引擎**，最终统一归一化为 **`0~100 分` 与 `S / A / B / C` 四档**：

#### 轨道 A：自然短视频与原生内容轨（抖音 / TikTok / YouTube Shorts / 小红书 / B 站）

1. **加权深度互动量 $E_w$**（收藏代表“有用/转化意图”，转发代表“强情绪/社交裂变”，权重大于随手点赞）：
   $$E_w = \text{Likes} + 2.5 \times \text{Comments} + 3.0 \times \text{Favorites} + 4.0 \times \text{Shares}$$
2. **四个核心评分因子（加权合成 `0~100` 分）**：
   - **低粉突破比 $R_{\text{breakout}}$（权重 35%）**：优先除以该账号近期中位表现；无历史基线时除以粉丝数（设 1,000 粉保底分母防极小号噪点）：
     $$R_{\text{breakout}} = \frac{\text{Views（无播放量平台用 } 15 \times E_w \text{）}}{\max(\text{Followers}, 1000)}$$
     （例：$R_{\text{breakout}} \ge 20$ 为极强黑马脚本，$\ge 5$ 为显著破圈。）
   - **时间衰减涨速 $V_{\text{daily}}$（权重 25%）**：衡量爆发力，发布越近、冲量越快得分越高：
     $$V_{\text{daily}} = \frac{E_w}{\left(\frac{\text{HoursSincePublish}}{24} + 1\right)^{0.85}}$$
   - **深度互动结构分 $Q_{\text{engage}}$（权重 25%）**：
     - 有播放量平台看互动播放比 $\frac{E_w}{\text{Views}}$（$>5\%$ 高分）；
     - 无播放量平台看**藏赞比** $\frac{\text{Favorites}}{\text{Likes}}$（金融科普、工具、好物赛道 $>25\%$ 代表极强收藏转化价值）与**评赞比** $\frac{\text{Comments}}{\text{Likes}}$（短剧赛道高评赞比代表强剧情争议钩子）。
   - **赛道水位分位校准 $P_{\text{category}}$（权重 15%）**：金融微贷窄众赛道 3,000 赞即可进 A 级，短剧泛娱乐需 30,000 赞才进 A 级；内置各赛道冷启动基线，库内同赛道满 50 条后自动按 `P70(B) / P88(A) / P96(S)` 动态校准。

#### 轨道 B：纯商业投流广告轨（Meta Ad Library / TikTok Top Ads / 巨量创意）

没有粉丝和自然赞藏时，依据**买量止损铁律（不回本的素材 3 天内必关停）**评分：
1. **连续活跃在投天数（权重 45%）**：`<3 天` = 测试期（C）；`7~13 天` = 跑通正向 ROI（B）；`14~29 天` = 稳定放量爆款（A）；`≥30 天` = 赛道常青树超级爆款（S）。
2. **多计划/多地区裂变复用数（权重 30%）**：同一创意在广告主账户下关联活跃广告组数 `≥5`（A）、`≥15`（S）。
3. **平台官方效果标签（权重 25%）**：命中 TikTok Top Ads `CTR / CVR Top 10%` 或巨量精选高转化标签直接加满该项。

### 6.4 Agent 如何设计：确定性管线为骨，四专职 Agent 为脑（支持双宿主运行）

**设计铁律**：凡是能用确定性代码算准的事（拉流、`ffprobe` 时长、清晰度抽帧、`rembg` 抠图、爆款公式计算、入库、画 Excel），一律不让 LLM 插手；Agent 聚焦四个高认知价值节点：

```mermaid
flowchart TD
  U["用户输入自然语言目标\n例：抓近 14 天爆款好物/金融微贷/逆袭短剧，反推真实商品与三视图"] --> H

  subgraph Agent1["1. Hunter Agent (狩猎规划与自适应补搜)"]
    H["拆解中英文赛道搜索词矩阵 + 选择免费可用 Connectors"]
    H --> C1["Stage 1 Discovery 批量拉元数据"]
    C1 --> C2["Stage 2 Viral Gate 确定性打分过滤"]
    C2 -->|"入围爆款 < 目标配额"| H2["自动改写关键词 / 切换热榜补搜"]
    H2 --> C1
  end

  C2 -->|"入围 S/A/B 级爆款"| MP["确定性媒体管线\n下载去重 + ffprobe + 清晰度抽帧 + Contact Sheet + 字幕/ASR"]
  MP --> A

  subgraph Agent2["2. Analyst Agent (Map 并发单片逐秒拆解)"]
    A["看带秒数拼图 + 四角水印图 + 台词稿"]
    A --> AO["输出：前3秒钩子 / 逐秒卖点分段 / AI标记核验\n+ 提取视频内商品型号词、包装OCR线索、最佳实物帧时间段"]
  end

  AO --> G

  subgraph Agent3["3. Grounder Agent (★ 主页/官网穿透溯源与分类型原图包编排)"]
    G["落地页直链 + 穿透卖家头像进主页(橱窗/Bio官网) + 台词OCR以图搜款"]
    G --> GV["VLM 核验同款一致性 + CDN 缩略后缀剥离直取母版原图"]
    GV --> G3["按类型封装原图包：\n• 实物 → 官网/店铺原图三视图 + 场景实拍原图\n• App → 1024px高清图标 + 商店与内部页面原图截图\n• 短剧 → 原剧高清海报 + 播放端图标 + 高光剧照原帧"]
  end

  G3 --> DB[("写入 SQLite 9张核心表 & 落盘三视图资产")]
  DB --> S

  subgraph Agent4["4. Synthesizer Agent (Reduce 跨样本规律提炼)"]
    S["汇总本批全部 S/A 级爆款与锁定商品"]
    S --> SO["产出《赛道爆款与同款商品简报》：\nTop 3 钩子套路 / 高频爆品清单 / 拍片或AI二创模仿模板"]
  end
```

- **双宿主无缝切换（开源项目核心工程优势）**：
  - **宿主插件免 Key 模式**：在 Codex 或 Antigravity 中直接对话触发 `skills/viral-video-collector/SKILL.md`——由当前宿主模型调用 `videosearch` CLI 完成检索、爆款筛选、抽帧与抠图，再派子 Agent 完成看图拆片与同款比对，**无需额外配置第三方大模型 API Key**。
  - **全栈独立运行模式**：在 `.env` 配好任意多模态模型接口，即可在 Web 工作台点按钮或定时任务无人值守运行。

---

## 七、最小实现（MVP）交付定义

将最小可用版本拆成 **两个紧凑里程碑**，第一步先把「采集 + 爆款打分 + 商品/标的溯源 + 分表带图 Excel」跑出真数据，第二步立刻上线本地 Web 可视化看板：

### 7.1 MVP 里程碑 1（内核 + CLI + 商品/标的溯源 + 分表 Excel）

- **范围**：落地 `src/videosearch/` 核心包（含 `grounding/` 溯源与三视图模块）+ `skills/viral-video-collector/`。
- **首批接通的免费连接器**：
  1. `meta_ad_library`（海外微贷 + 出海短剧 + 跨境爆品投流，自带落地页直链便于测试 JSON-LD 商品溯源）；
  2. `tiktok_creative`（TikTok Top Ads / Trending 热门爆款）；
  3. `opencli_and_ytdlp`（国内巨量创意公开案例 / 抖音 / 小红书 / B 站样本，支持公开 URL 列表与开源解析桥接）。
- **核心能力闭环**：
  - SQLite (`videosearch.db`) + SQLModel **9 张表**（含 `promoted_entities` 与三视图 provenance 字段）；
  - 双轨爆款判定器输出 `S/A/B/C` 等级与 `0~100` 爆款分；
  - `ffmpeg` 混合清晰度抽帧 + 多模态逐秒卖点拆解 + **四级证据链标的溯源**（微贷锁真实信贷 App 与落地页、短剧锁真实原剧名与播放端、实物锁真实 SKU 链接与正/侧/背三视图）；
  - 导出多工作表 `.xlsx`（包含 **爆款等级(得分)、广告/视频名、时长、AI 标记、互动与曝光指标、逐秒结构简介、锁定的真实商品名/剧名/App 名、同款/落地页链接、溯源置信度与证据、实物三视图/核心画面缩略图、来源 URL**）。
- **验收标准**：实跑产出 **金融微贷 ≥5 条 + 短剧 ≥5 条**（外加 **2~3 条实物电商爆款** 专门验收「商品防盲猜溯源 + 正·侧·背三视图提取」效果！）。

### 7.2 MVP 里程碑 2（FastAPI + Vue 3 本地爆款与商品三视图工作台）

- **3 个最小必做界面**：
  1. **爆款灵感墙（Explore）**：按赛道、爆款档位（S/A/B）、是否已锁定同款 SKU、AI 标记筛选卡片，支持 FTS5 秒搜台词与商品名；
  2. **逐秒拆解 & 商品三视图抽屉（Breakdown & 3-View Drawer）**：左侧播本地原片（点击卖点秒数直跳），右侧上方展示分镜拆解与爆款公式，右侧下方展示**防盲猜锁定的真实商品卡（含证据链与电商链接）+ 正·侧·背三视图切换画廊（带 🟢/🔵/🟣 来源角标）**；
  3. **狩猎任务台（Hunt Console）**：输入赛道或关键词一键狩猎，SSE 实时展示漏斗进度并支持一键导出 Excel。

### 7.3 后续演进（Phase 2+）

- `playable_sandbox.py`：交互式游戏试玩广告（Playwright + MRAID 注入 + 自动交互录屏与离线 HTML 归档）；
- `sink_interface.py`：未来按需开启企业飞书多维表格 / Notion 数据库增量同步；
- 对接下游 AI 视频生成工作流：一键将锁定的「爆款分镜脚本公式 + 标准白底商品三视图」导出为 AI 视频二创标准输入包。

---

## 八、剩余进阶模块专项技术调研与工程落地细则（已核实避坑版）

针对第 5~7 节中尚未编码的剩余 ~15% 进阶能力，经本机环境（Windows + Python 3.12 + RTX 5060 Laptop GPU）与外部接口实测调研，明确具体实现路径与真实技术边界如下：

### 8.1 语音转写（ASR）与精确语速（WPM）：为什么选 `sherpa-onnx + SenseVoiceSmall` 而非重型 Whisper？

1. **各平台原生字幕现状（零算力优先层）**：
   - **YouTube Shorts**：`yt-dlp --write-auto-sub --skip-download` 免登录即可直接拉取时间轴字幕；
   - **B 站**：公开未登录 `x/player/v2` 接口默认不返回 AI 字幕 URL，需复用本机 `opencli bilibili subtitle <BV号>`（带桌面浏览器 `SESSDATA` 登录态）直取秒级 JSON 字幕；
   - **抖音 / 小红书 / 广告库 MP4**：绝大多数硬压画面花字、无外挂字幕轨，必须走本地离线 ASR。
2. **离线 ASR 选型对比与本机适配**：
   - `faster-whisper` 依赖 `CTranslate2`（GPU 模式需严格对齐 Windows CUDA 12 + cuDNN 9 动态库，在 RTX 5060 Blackwell 新架构上易遇算子/DLL 兼容摩擦，且带强烈 BGM 的短视频易出现尾部重复幻觉）；
   - **推荐落地路径：`sherpa-onnx` + 阿里开源 `SenseVoiceSmall`（INT8 量化 ONNX，约 230MB）**：
     - 非自回归架构，纯 CPU 即可达 **150x 实时速度**（60 秒短视频音频转写耗时 `< 0.5 秒`），零 CUDA DLL 依赖；
     - 专为中文互联网口语与强 BGM 噪杂短视频训练，抗背景音乐干扰强，且原生输出情感与事件标签（如 `<|BGM|>`、`<|LAUGHTER|>`），可直接折算出精确口播语速 `speech_wpm = 中文字数 / (有效口播秒数 / 60)`。

### 8.2 画面二维码与小程序码提取：标准 QR 码 vs 微信圆形「太阳码」的真实边界

1. **标准方块二维码（ISO/IEC 18004）**：
   - 基础 `opencv-python-headless` 自带的 `cv2.QRCodeDetector` 对视频压缩/小尺寸角落二维码漏检率较高；
   - **工程解法**：使用微信团队开源至 OpenCV 的 `wechat_qrcode`（包含 `detect` 检测网 + `sr` 超分放大网 4 个轻量模型文件，共 `< 2MB`），对片尾角落小尺寸、运动模糊方块二维码检出率显著高于 `pyzbar` 与原生 `QRCodeDetector`。
2. **真实技术禁区（原方案未点明的坑）：微信圆形小程序码（太阳码 / 菊花码）不可离线反解 URL**：
   - 微信太阳码采用非标环形射线矩阵，且内部承载的是微信私有 `scene` 句柄而非公开 HTTP URL，任何第三方开源库（含 `wechat_qrcode`、`pyzbar`）均**无法将其离线解码为网页链接**；
   - **工程替代方案**：检测到圆形太阳码时，不强行解码 URL，而是裁剪太阳码**中心圆形品牌 Logo** + OCR 提取紧邻的「微信搜一搜【XXX】」引导文字，写入 `extracted_search_passcodes` 反查小程序/品牌主体。

### 8.3 跨源搜「4K 开箱长视频借帧」与「FCC ID 硬件备案六视图」的实现细则

1. **跨源 4K 开箱长视频借帧（避免抽到“测评博主大脸口播帧”）**：
   - **检索**：锁定精确型号（如 `Laifen Swift` / `Osmo Pocket 3`）后，用 `BilibiliPublicConnector` 或 `yt-dlp` 检索 `"{品牌} {型号} 开箱 外观"`（筛时长 `3~12 分钟`、分辨率 `>=1080p`）；
   - **防人脸/防废帧三步漏斗**：① 仅截取前 `40%` 时长（开箱外观环绕通常在前 3 分钟，后半段多为参数图表）；② OpenCV Haar/YuNet 人脸检测直接剔除含博主人脸的口播镜头；③ 取拉普拉斯清晰度 Top 6 候选帧拼入 `0..1000` 标尺网格，复用现有 `product_auditor.py` 识别缺失的 `side / back` 视角并抠出纯产品主体。
2. **公开硬件备案库 `fccid.io` 六视图（适用边界与直连路径）**：
   - **适用边界（并非万物皆有）**：仅适用于**在美国销售且含无线射频模块（蓝牙 / Wi-Fi / 2.4G / 无线充）的电子硬件**（如无线键盘、运动相机、磁吸无线充电宝、蓝牙耳机）；**无射频普通插电小家电（如普通吹风机）、服饰、美妆、家居日用百货无 FCC ID**，因此只能作为 3C 数码品类的第 6 路兜底；
   - **实测网络路径**：美国官方旧系统 `apps.fcc.gov/oetcf/eas` 对脚本直连返回 `HTTP 403`，而镜像库 `https://fccid.io/<GranteeCode-ProductCode>` 本机实测 `HTTP 200` 免验证码可达；从视频微距铭牌 OCR 或搜索 `"{Brand} {Model} site:fccid.io"` 拿到 FCC ID 后，解析详情页 `External Photos` 附件 PDF，直接复用已落地的 `deep_channels.py -> extract_diagrams_from_manual_pdf()`（`PyMuPDF`）即可无损抽出实验室白底/蓝底正交六面实拍图。

### 8.4 `Synthesizer` 赛道规律简报与 `Hunter` 自动扩词补搜

1. **`Hunter` 自适应扩词补搜**：当首次关键词（如 `"折叠充电宝"`）经 Stage 2 爆款闸门后入围 `S/A/B` 数量 `< max_harvest` 时，基于预设同义词库或轻量 LLM 将词改写为最多 2 轮近义高热词（如 `"自带线充电宝 实测"`、`"口袋移动电源"`），按 `dedup_key` 幂等合并后再进 Stage 3 下载，严格设 `max_rounds=3` 防止死循环。
2. **`Synthesizer` 跨样本规律提炼**：读取同批次或同赛道全部 `S/A` 级视频的 `hook_type`、`cuts_first_3s`、`avg_shot_len_sec`、`viral_formula` 与关联 `PromotedEntity` 频次，先用确定性 SQL/Python 算出硬统计值（中位时长、平均前 3 秒切镜频次、Top 爆品榜），再生成结构化 Markdown 写入 `collection_jobs.synthesis_report_md` 并在工作台顶部展示。
