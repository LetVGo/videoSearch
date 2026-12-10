---
name: viral-video-collector
description: 采集国内外爆款短视频与广告素材（金融微贷、短剧、实物电商好物、交互式试玩游戏等），执行双轨爆款评分、FFmpeg 混合清晰度抽帧与节奏指纹提取、四层反脆弱商品/App/短剧穿透溯源（直取官网母版原图三视图+场景实拍图、或 1024px 高清 App 图标+商店内部页面截图），导出多工作表带图 Excel、二创生产包（Remake Kit）或启动本地 Web 可视化工作台。
---

# Viral Video Collector & Entity Asset Pack Skill (`VideoSearch`)

本 Skill 驱动 `videoSearch` 开源工程（自动定位仓库根目录运行 `uv run --project $proj videosearch ...`）。

## 核心工作流（免第三方大模型 Key 的宿主协同拆片 SOP）

1. **检索与爆款漏斗采集（Stage 1 ~ Stage 3）**
   ```powershell
   $proj = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
   # 支持平台: bilibili | youtube | douyin | xiaohongshu | tiktok | meta_ads | tiktok_ads
   uv run --project $proj videosearch hunt --query "<关键词>" --source <平台> --category <finance_microloan|short_drama|ecommerce_product> --limit 8 --max-harvest 3 --min-tier B
   ```
   - `douyin / xiaohongshu / tiktok` 自动复用本机 `opencli` 桌面 Chrome 登录态会话（遵循 `agent-reach` 频控与 `xsec_token` 规范）。
   - 支持直接导入单链（`videosearch ingest-url "<URL>" --category ...`）或批量广告库导出文件（`videosearch ingest-json <batch.json>`）。

2. **宿主多模态逐秒拆片（无需配置外部 VLM API Key）**
   - 读取 `data/media/frames/<dedup_key>/contact_sheet.jpg`（含精确秒数头标 `#F01 @ 00:00.3s`）与 `corners_ai_qr_check.jpg`（四角 AI 水印与二维码放大检视）。
   - 生成符合 `CreativeAnalysisPayload` 的 JSON 文件（如实标注 `ai_disclosure`：无明确标记统一填 `视频中未标明`；按秒拆解 `segments`），执行：
   ```powershell
   uv run --project $proj videosearch commit-analysis --video-id <ID> --file <payload.json>
   ```

3. **反脆弱商品 / App / 短剧穿透溯源 + 深水区回退 + VLM 纯净抠图审核**
   - **实物商品（已知官网/主页直链，或仅凭视频内型号词自动搜官网 + Amazon/1688借净图 + PDF说明书结构图 + 视频高清帧抠图兜底）**：
     ```powershell
     # 已知官网或 Bio 链接：
     uv run --project $proj videosearch ground-product --video-id <ID> --url "<卖家官网/主页Bio/商品页URL>"
     # 仅从视频画面/台词提取到品牌型号词，自动搜索锁定品牌官网：
     uv run --project $proj videosearch ground-query --video-id <ID> --brand "<品牌>" --query "<产品型号>"
     ```
   - **VLM / 宿主视觉非产品图审核与去杂字纯净抠图（生成 1200×1200 纯白底三视图 + 透明底 RGBA PNG）**：
     ```powershell
     uv run --project $proj videosearch render-audit-sheet --entity-id <ENTITY_ID>
     # 查看 data/media/audits/entity_<ID>_audit_ruler.jpg (带 0..1000 标尺)，驳回非产品杂图并框选纯主体 BBox 后提交：
     uv run --project $proj videosearch commit-image-audit --file <audit_payload.json>
     ```
   - **App 应用（金融微贷/工具）或短剧承载端（直连官方免费 iTunes Search API 拉取 1024×1024 图标与商店内部页面原图截图）**：
     ```powershell
     uv run --project $proj videosearch ground-app --video-id <ID> --term "<App名>" --country <cn|us> [--drama-title "<原剧全名>"]
     ```

4. **离线语音转写（SenseVoice）、赛道规律简报（Synthesizer）与 72h 黑马涨速雷达**
   - 对库内本地原片批量执行原生字幕优先提取 + `sherpa-onnx` `SenseVoiceSmall` 离线转写（提取前 3 秒钩子口播与有效语速 WPM）及画面二维码/太阳码扫描：
     ```powershell
     uv run --project $proj videosearch transcribe
     ```
   - 一键生成《赛道爆款钩子规律与二创复刻简报》（含剪辑/口播节奏基线、高频钩子公式、`1:N` 标的资产聚合榜）：
     ```powershell
     uv run --project $proj videosearch synthesize [--category ecommerce_product]
     ```
   - 复刷 72 小时早期黑马监控队列实时涨速斜率（`dE_w / hr`）：
     ```powershell
     uv run --project $proj videosearch watch
     ```

5. **全库资产闭环校验、交付导出与可视化工作台**
   - 执行 4 层真图解码与三视图完备性校验自愈：`uv run --project $proj videosearch verify-assets --fix`
   - 导出分赛道多 Sheet 内嵌纯净抠图缩略图 Excel：`uv run --project $proj videosearch export --output exports/viral_report.xlsx`
   - 导出单条爆款二创生产包（含透明底 RGBA PNG + 纯白底三视图 + 实测口播全文 + 分镜脚本）：`uv run --project $proj videosearch remake-kit --video-id <ID>`
   - 启动本地跳秒播放、原图/纯净抠图双视图与赛道规律简报 Web 工作台：`uv run --project $proj python -m videosearch.cli serve --port 8000`
