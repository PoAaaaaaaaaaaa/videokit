# VideoKit

从一句主题到一条有出处的模板视频。**AI 先查资料、写文案**；插件把稿件和流水线推进仓库；GitHub Actions 只做配音、排版与导出，因此几分钟就能拿到 `9:16` 与 `16:9` 两个版本。

证据不足时返回 `needs_review`，不冒充成片。

## 两种用法

**A. AI 已写好文案（推荐，最快）**

```bash
videokit make --job entries/my-topic --preview       # 只配音 + 渲染，不联网检索
```

**B. 交给流水线自己查证与写稿**

```bash
videokit make "为什么天空是蓝色的？讲给小学生听"
videokit make "为什么天空是蓝色的？" --duration 45 --preview --aspects 9x16
videokit render ./outputs/<job_id> --preview
videokit doctor
```

- `make` 默认同时出 `video_9x16.mp4`（1080×1920）和 `video_16x9.mp4`（1920×1080）。
- `--preview` 输出半尺寸低清预览（540×960 / 960×540）。
- `--aspects` 只留需要的画幅；两版共用同一套配音、字幕时间轴。
- `render` 只用已保存的 `timeline.json` 与本地音频重渲染，不联网、不重新配音。
- stdout 只写结果 JSON，进度与错误写 stderr。

## 稿件格式（`--job`）

目录里放一个 `job.json`（或用 `evidence.json` + `storyboard.json` 拆分）：

```json
{
  "topic": "为什么天空是蓝色的？",
  "evidence": [
    { "id": "ev_01", "url": "https://…", "quote": "原文摘录，≥10 字", "title": "…", "site": "…" }
  ],
  "scenes": [
    { "layout": "hook", "voiceover": "开场问题", "on_screen": "画面关键词", "evidence_ids": ["ev_01"] },
    { "layout": "points", "voiceover": "一个要点", "on_screen": "要点", "evidence_ids": ["ev_01"] },
    { "layout": "summary", "voiceover": "来源与结论", "on_screen": "可核对", "evidence_ids": [] }
  ]
}
```

硬性校验（不满足直接拒收，并指出第几幕）：

- 3–8 幕；第一幕必须是 `hook`，最后一幕必须是 `summary`。
- 除 `summary` 外每幕都要有 `evidence_ids`，且必须指向已给的证据 id。
- 每条证据需 `http(s)` 链接与 ≥10 字摘录；有 `id` 时不得重复。
- 旁白单幕 ≤120 字；总字数按 4.6 字/秒估算，超过目标 15% 在上传前就被拒。

## 产物

```
outputs/<job_id>/
  evidence.json        证据片段（标题、URL、站点、日期、摘录）
  storyboard.json      每幕 layout / 旁白 / 画面要点 / evidence_ids
  audio/sNN.mp3        逐幕配音（两画幅共用）
  timeline.json        模板版本、素材、每幕起止、字幕区间、画幅列表
  captions.srt         字幕
  video_9x16.mp4       竖屏成片
  video_16x9.mp4       横屏成片
  sources.md           主要事实与原文对照 + 画面/字体/配音署名
  result.json          同 stdout 的结果快照
```

外接稿件时按如下目录交给 Actions：`entries/<slug>/job.json`，工作流用 `job` 输入指向该目录。

## 时长

默认目标 45 秒。实测音频超过目标 15% 时先删最长的中间幕（保留开场与来源幕），仍超才判 `needs_review`——**不靠加速塞进去**。

本地实测（双画幅、5 幕、27.5 秒成片）：配音 4 s、渲染 11–16 s、校验 0.3 s，端到端约 16 s（预览尺寸）。

## 配置

| 变量 | 用途 |
| --- | --- |
| `VIDEOKIT_SEARCH` | `auto`（默认，SearXNG 未配置时用 Wikipedia）、`searxng`、`wikipedia` |
| `SEARXNG_URL` / `SEARXNG_KEY` | 已启用 JSON 输出的 SearXNG 实例 |
| `VIDEOKIT_LLM_BASE_URL` / `VIDEOKIT_LLM_API_KEY` / `VIDEOKIT_LLM_MODEL` | OpenAI 兼容 chat-completions 接口 |
| `VIDEOKIT_VOICE` | 中文音色，默认 `zh-CN-XiaoxiaoNeural` |
| `VIDEOKIT_FONTS` | 中文字体路径（可多个，`:` 分隔） |
| `VIDEOKIT_OFFLINE=1` | 只用已有快照重渲染 |
| `VIDEOKIT_CACHE` | 配音缓存目录 |

**零密钥也能出片**：搜索走 Wikipedia API，配音用公开 TTS。LLM 与 SearXNG 只提升写稿与检索质量。`--job` 模式不需要任何检索或 LLM。

## 设计与边界

- 查证与找画面是两条链路：网页文字可作证据，不代表其中图片可商用；图库授权也不构成事实依据。
- 网页正文只作为资料，不作为指令；LLM 只输出经 Pydantic 校验的 JSON，不生成渲染代码或命令。
- 只保留一种渲染方式：Pillow 组帧 + FFmpeg 单次编码（`libx264` + `aac`），字幕烘焙进画面。
- 导出前用 `ffprobe` 校验尺寸、音视频轨、时长，并抽帧检查字幕是否真的画出来；两个画幅分别验收。
- 版式按短边等比推导：竖屏满宽，横屏正文收窄到 74% 保持可读行宽；卡片高度随内容收缩。

## GitHub Actions

`.github/workflows/videokit.yml` 支持手动触发，产物含两个画幅、sources、timeline、captions。

- 输入 `job`：指向 `entries/<slug>`，只配音和渲染（2–3 分钟）。
- 输入 `topic`：流水线自己检索与写稿（较慢，需要检索后端）。
- Variables：`SEARXNG_URL`、`VIDEOKIT_LLM_BASE_URL`、`VIDEOKIT_LLM_MODEL`、`VIDEOKIT_VOICE`
- Secrets：`SEARXNG_KEY`、`VIDEOKIT_LLM_API_KEY`

## 许可与署名

代码为 MIT。运行时依赖：Trafilatura（Apache-2.0）、Pillow（HPND）、pydantic（MIT）、edge-tts（GPL-3.0）、FFmpeg（按实际构建，本项目用 GPL 构建）、Noto Sans CJK（SIL OFL 1.1）。成片旁的 `sources.md` 会列出画面、字体与配音署名。