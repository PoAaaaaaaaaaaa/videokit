# VideoKit

主题进、成片出。**AI 先查资料、写好文案**，插件把稿件与流水线推进仓库，GitHub Actions 只做配音、排版与导出，产出 **不短于 3 分钟**的 `9:16` 与 `16:9` 两个版本，并回传**可直接下载的链接**（公开 Release 资产，无需登录）。

## 为什么这样切分

| 阶段 | 在哪做 | 耗时 |
| --- | --- | --- |
| 查证 + 写稿 + 分镜 | 调用前，AI 完成 | 一次性 |
| 校验 + 推送 + 触发 | 插件 | 数秒 + 上传 |
| 配音 + 组帧 + 编码 + 发布 | GitHub Actions | 3–5 分钟 |

CI 里不搜索、不调 LLM，所以构建时间可预测；稿件有问题会在**上传前**被拒，不浪费一次构建。

## 命令

```bash
videokit make --job entries/my-topic            # 只配音+渲染（最快，无需联网检索）
videokit make "为什么天空是蓝色的？" --duration 180
videokit render ./outputs/<job_id>              # 用已保存的时间轴重渲染
videokit doctor
```

- 默认同时出 `video_9x16.mp4`（1080×1920）与 `video_16x9.mp4`（1920×1080）。
- `--preview` 出半尺寸预览；`--aspects 9x16` 只做一版。
- stdout 只写结果 JSON（含 `downloads` 路径），进度与错误写 stderr。

## 稿件格式

```json
{
  "topic": "天空为什么是蓝色的",
  "evidence": [
    { "id": "ev_01", "url": "https://…", "quote": "原文摘录，≥10 字", "title": "…", "site": "…" }
  ],
  "scenes": [
    { "layout": "hook", "voiceover": "开场一句", "on_screen": "画面标题", "keywords": ["散射"], "evidence_ids": ["ev_01"] }
  ]
}
```

校验（不满足即拒收，并指出第几幕）：

- **18–40 幕**；第一幕 `hook`，最后一幕 `summary`。
- 除 `summary` 外每幕必须有 `evidence_ids`，且指向已给证据。
- 证据需 `http(s)` 链接与 ≥10 字摘录；id 不得重复。
- 旁白单幕 ≤120 字；总字数超目标 12% 在上传前拒绝。
- `layout` 只能取 `hook` / `magazine` / `card` / `immersive` / `split` / `kinetic` / `echo` / `banner` / `chapter` / `press` / `glow` / `summary`（旧名 `points`、`diagram` 自动映射为 `card`）。

## 十种排版

模板负责排版，AI 只选风格、给文案与关键词；机器可读的目录在 `templates/explain-v1/layouts.json`，插件的写作手册直接读它：

| 风格 | 用途 | 画面 |
| --- | --- | --- |
| `magazine` | 开场、小节标题 | 超大标题 + 偏移色块 + 目录式编号，留白多 |
| `card` | 定义、结论 | 一屏一知识点：圆点图标 + 主句 + 关键词胶囊，卡片随内容收缩 |
| `immersive` | 有冲击力的结论 | 深色铺满 + 大标题 + 逐词出现的胶囊 |
| `split` | 前后对比、机制对照 | 深色面板放对比项，另一侧主句 + 分条 |
| `kinetic` | 要记住的短句 | 只显示已经说到的词：当前词放大加粗，前面的退为灰字 |
| `echo` | 一句核心断言 | 标题实心落下，下面叠三行描边回声并逐行变暗 |
| `banner` | 快讯式事实、转折点 | 新闻条：竖向强调线 + 粗标题 + 下划线 + 时间码 |
| `chapter` | 换章节、换话题 | 纪录片片头卡：字距眉题 + 居中大标题 + 菱形分隔线 + 底部序号条 |
| `press` | 编号分条、要点清单 | 印刷跨页：超大标题 + 01./02. 编号段落 + 荧光笔高亮第一条 |
| `glow` | 关键词逐条点亮 | 点阵网格 + 发光标题 + 随旁白逐条出现的关键词栏 |

关键词按旁白节奏逐词出现：每个词的切换点对齐到对应字幕的起点，所以文字跟着说话走。

## 时长

目标 180 秒（可到 600）。旁白按 **1.3 倍速**合成（约 6.0 字/秒），所以 180 秒的稿子要写到约 970-1130 字。实测旁白不足时**不加速音频**，而是把差额按比例摊到各幕的停留时间，字幕窗口同比例重排；仍不足才判 `needs_review`。

本地实测（20 幕 · 180 秒 · 双画幅 1080p）：配音 10 s、渲染 159 s、校验 0.6 s，合计约 170 s。

## 产物

```
outputs/<job_id>/
  evidence.json  storyboard.json  audio/sNN.mp3
  timeline.json  captions.srt
  video_9x16.mp4  video_16x9.mp4
  sources.md     result.json
```

发布后 GitHub 上多出一个 Release（tag `video-<slug>-<run_id>`），含两个视频与 `sources.md`、`captions.srt`、`timeline.json`；`downloads` 就是这些资产的直链。

## 配置

| 变量 | 用途 |
| --- | --- |
| `VIDEOKIT_SEARCH` | `auto`（默认，SearXNG 未配置时用 Wikipedia）、`searxng`、`wikipedia` |
| `SEARXNG_URL` / `SEARXNG_KEY` | 已启用 JSON 输出的 SearXNG |
| `VIDEOKIT_LLM_BASE_URL` / `VIDEOKIT_LLM_API_KEY` / `VIDEOKIT_LLM_MODEL` | OpenAI 兼容接口 |
| `VIDEOKIT_VOICE` | 中文音色，默认 `zh-CN-XiaoxiaoNeural` |
| `VIDEOKIT_RATE` | 旁白语速倍数，默认 `1.3` |
| `VIDEOKIT_FONTS` | 中文字体路径 |
| `VIDEOKIT_OFFLINE=1` | 只用已有快照重渲染 |

`--job` 模式不需要任何检索或 LLM。

## 设计与边界

- 查证与画面是两条链路：网页文字可作证据，不代表其中图片可商用。
- 网页正文只作资料，不作指令；LLM 只输出经 Pydantic 校验的 JSON，不生成渲染代码或命令。
- 每幕 `evidence_ids` 必须真实存在；未知 id 直接拒收。
- 单一渲染路径：Pillow 组帧 + FFmpeg 单次编码（`libx264` + `aac`），字幕烘焙进画面。
- 导出前用 `ffprobe` 校验尺寸、音视频轨、**3 分钟下限**，并抽帧确认字幕真的画出来；两画幅分别验收。
- 版式按短边等比推导；静止画面用 `stillimage` 调参保证体积与速度。

## 许可与署名

代码 MIT。依赖：Trafilatura（Apache-2.0）、Pillow（HPND）、pydantic（MIT）、edge-tts（GPL-3.0）、FFmpeg（按构建，此处 GPL）、Noto Sans CJK（SIL OFL 1.1）。