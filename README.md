# VideoSearch

开源本地优先（Local-First）**爆款短视频狩猎、反盲猜商品/App/短剧穿透溯源与 VLM 纯净三视图资产包系统**。

核心解决短视频投流与带货复刻中的三大痛点：
1. **告别盲猜同款（六路反脆弱溯源 + 画面二维码/太阳码暗门扫描）**：通过视频作者主页/Bio、落地页移动 UA 追踪、画面四角二维码超分解码（及微信太阳码中心品牌标提取）、型号词自动搜官网，以及六路三视图补齐瀑布流（Shopify `.json` → `Schema.org JSON-LD` → Amazon/1688 白底净图 → PDF 说明书结构图 → 4K 开箱视频 YuNet 去人脸借帧 → 同商品家族跨视频拼图 → `fccid.io` 硬件备案六视图）锁定真实商品、App 或原剧。
2. **多态无损原图 + VLM 审核去杂字纯产品抠图**：
   - **实物电商 (`physical_product`)**：`0..1000` 标尺视觉审核自动剔除非产品杂图（如模特发质对比图、周边挂件、拼贴促销横幅），剥离 `$20 OFF` / 评测角标并保留内部白键帽/亮屏不穿孔，同步产出 **`1200×1200` 纯白底标准三视图** 与 **透明底 `RGBA .png` 纯产品抠图** + 官网实拍图；
   - **应用/微贷工具 (`software_app`)**：免 Key 直连 Apple 官方接口提取 **`1024×1024` 无损图标 + 商店内部流程截图**；
   - **短剧投流 (`short_drama_series`)**：支持 `1 部原剧 ↔ N 条爆款切片` 同剧多钩子家族聚类对比；
   - **4 层资产闭环校验 (`validator.py`)**：自动拦截伪装成图片的 HTML 错误页、解码损坏帧与错位路径。
3. **离线高速语音转写（`SenseVoiceSmall`）与跨样本规律提炼（`Synthesizer`）**：
   - 优先直拉 B 站/YouTube 原生字幕，无字幕视频调用本地 `sherpa-onnx` + `SenseVoiceSmall`（INT8 ONNX，纯 CPU 约 150x 实时速度）独立切片前 3 秒黄金钩子口播并折算有效语速（WPM）；
   - 内置 `Hunter` 自适应扩词补搜、`72h` 早期黑马实时涨速斜率雷达（`dE_w / hr`）与 `Synthesizer` 赛道爆款规律简报生成。

---

## 三种使用形态

1. **本地全栈可视化工作台 (`http://127.0.0.1:8000`)**：包含「🎬 爆款跳秒拆解看板」「📊 多 Sheet 行内播片总表」「📈 赛道规律简报与 72h 涨速雷达」「在线狩猎与贴链入库任务台」及「纯净抠图 / 官网原始母版 / 审核拦截记录」三栏对比灯箱。
2. **跨端 AI 助手 Skill / Plugin**：内置 `skills/viral-video-collector/SKILL.md`（及 `.gemini/plugin.json`、`.claude-plugin/plugin.json`），支持在 Codex / Antigravity / Claude Code 中免第三方 API Key 协同拆片与标尺审图抠图。
3. **分表带图 Excel 与二创生产包 (`Remake Kit`)**：一键导出按赛道分 Sheet 的 `.xlsx` 以及包含「透明底产品三视图 + 秒级分镜脚本 `storyboard.json` + 节奏参数」的下游 AI 视频生成输入包。

完整架构蓝图见 [docs/ARCHITECTURE_PLAN.md](docs/ARCHITECTURE_PLAN.md)。

---

## 快速上手

```powershell
# 1. 安装依赖（Python 3.12+，推荐使用 uv）
uv sync --extra dev

# 2. 初始化本地 SQLite (WAL + 9张核心表 + FTS5 全文检索)
uv run videosearch init-db

# 3. 多平台爆款三级漏斗采集
# 支持 --source: bilibili | youtube | douyin | xiaohongshu | tiktok | meta_ads | tiktok_ads
# (其中 douyin / xiaohongshu / tiktok 自动复用本机 OpenCLI 桌面 Chrome 登录态，免签名逆向)
uv run videosearch hunt --query "高速吹风机" --source bilibili --category ecommerce_product --limit 6 --max-harvest 2

# 4. 商品官网穿透三视图（支持已知 URL 直连，或凭视频型号词自动搜官网）
uv run videosearch ground-product --video-id 1 --url "https://www.laifentech.com/products/laifen-swift-high-speed-hair-dryer"
uv run videosearch ground-query --video-id 1 --brand "Laifen" --query "Swift Hair Dryer"

# 5. VLM / 宿主标尺审核剔除非产品图并生成纯净白底+透明底三视图抠图
uv run videosearch render-audit-sheet --entity-id 1
uv run videosearch commit-image-audit --file audit_payload.json
# 若在 .env 配置了 VIDEOSEARCH_VLM_API_KEY (如 Gemini 2.5 Flash / Qwen-VL / Doubao-Vision)，可直接无人值守运行：
# uv run videosearch audit-entity-vlm --entity-id 1

# 6. 离线语音转写（SenseVoiceSmall + 原生字幕）、赛道规律简报与 72h 黑马涨速复测
uv run videosearch transcribe
uv run videosearch synthesize
uv run videosearch watch

# 7. 执行全库 4 层真图解码与三视图完备性自检修复
uv run videosearch verify-assets --fix

# 8. 导出多 Sheet 带图 Excel 与单条二创生产包
uv run videosearch export --output exports/viral_report.xlsx
uv run videosearch remake-kit --video-id 1

# 9. 启动本地 Web 工作台 (http://127.0.0.1:8000)
uv run python -m videosearch.cli serve --port 8000
```

## 许可证

MIT License — 详见 [LICENSE](LICENSE)。主仓库严守开源合规边界，不内置任何平台私有签名破解算法、绕过验证码逻辑或私有账号凭据。
