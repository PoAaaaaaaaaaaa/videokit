# VideoKit

主题进、成片出。**AI 先查资料、写好文案、找好实拍图**，插件把稿件、图片与流水线推进仓库，GitHub Actions 只做配音、排版、上镜与导出，产出一版 **16:9、不短于 3 分钟**的成片，并回传**可直接下载的链接**（公开 Release 资产，无需登录）。

## 为什么这样切分

| 阶段 | 在哪做 | 耗时 |
| --- | --- | --- |
| 查证 + 写稿 + 分镜 + 找图看图 | 调用前，AI 完成 | 一次性 |
| 校验 + 推送（含图片二进制）+ 触发 | 插件 | 数秒 + 上传 |
| 配音 + 组帧 + 编码 + 封面 + 发布 | GitHub Actions | 3–5 分钟 |

CI 里不搜索、不调 LLM，所以构建时间可预测；稿件有问题会在**上传前**被拒，不浪费一次构建。图片在入队时就会被逐一确认存在并能解码，不会等到渲染到那一帧才发现缺图。

## 命令

```bash
videokit make --job entries/my-topic            # 只配音+渲染（最快，无需联网检索）
videokit make "为什么天空是蓝色的？" --duration 180
videokit render ./outputs/<job_id>              # 用已保存的时间轴重渲染
videokit doctor
```

- 只产出 `video_16x9.mp4`（1920×1080）；半尺寸预览用 `--preview`。
- stdout 只写结果 JSON（含 `downloads` 路径），进度与错误写 stderr。

## 稿件格式

```json
{
  "topic": "H100 的算力经济学",
  "evidence": [
    { "id": "ev_01", "url": "https://…", "quote": "原文摘录，≥10 字", "title": "…", "site": "…" }
  ],
  "scenes": [
    {
      "layout": "cover",
      "voiceover": "开场一句，不超过 40 个字，并且带标点。",
      "on_screen": "画面标题",
      "keywords": ["算力", "封装"],
      "evidence_ids": ["ev_01"]
    },
    {
      "layout": "photo_full",
      "voiceover": "这一幕讲 H100 的封装，旁白照着证据写。",
      "on_screen": "封装是成本大头",
      "keywords": ["HBM", "封装"],
      "evidence_ids": ["ev_01"],
      "visual": {
        "kind": "photo",
        "file": "photo/H100-s03-7f2a1c.jpg",
        "focus": [0.5, 0.45],
        "motion": "zoom_in",
        "label": "H100 计算卡",
        "source": "example.org",
        "credit": "原作者",
        "url": "https://example.org/page"
      },
      "transition": "dissolve"
    }
  ]
}
```

校验（不满足即拒收，并指出第几幕）：

- **18–40 幕**；第一幕 `cover`（旧名 `hook`），最后一幕 `closing`（旧名 `summary`）。
- 除 `closing` 外每幕必须有 `evidence_ids`，且指向已给证据。
- 证据需 `http(s)` 链接与 ≥10 字摘录；id 不得重复。
- 旁白单幕 ≤120 字（建议 34–44 字）；总字数超目标 12% 或不足 90% 都在上传前拒绝。
- `photo_full` / `photo_split` / `photo_plate` 必须带 `visual.kind="photo"` 和真实存在的 `photo/…` 文件；排版幕不许塞图，两条都会在手机上就被拒绝。
- `visual.file` 不得以 `/` 开头或包含 `..`：图片只能来自稿件目录。

## 五种排版 + 三种实拍

模板负责排版，AI 只选版式、给文案、关键词与照片；机器可读的目录在 `templates/explain-v1/layouts.json`，插件的写作手册直接读它。所有版式共用一套栅格与字阶，所以相邻两幕的边距、字号不会跳动。

| 版式 | 用途 | 画面 |
| --- | --- | --- |
| `statement` | 一句断言，默认 | 一组大字，加一条朱红细线，下面一句支撑 |
| `stat` | 数字就是这句话的主语 | 超大数字 + 朱红单位（35%、2 纳米、3 倍）+ 细线 + 一句说明 |
| `contrast` | 前后对比、机制对照 | 横屏竖分割线、两侧各占一半；竖屏改为上下堆叠 |
| `list` | 内容确实在枚举 | 编号要点，整块按内容缩放填满区间 |
| `quote` | 一句值得单独强调的话 | 大字、宽度量、无支撑文字，旁边一条竖线 |
| `photo_full` | 具体对象、人物、地点、设备 | 实拍铺满 + 上下渐变 + 标题压在画面下缘 + 角落署名 |
| `photo_split` | 名词解释、参数细节 | 左列实拍（朱红接缝）+ 右列纸底标题与编号要点 + 图下署名 |
| `photo_plate` | 证据、对比、回顾 | 纸底 + 带页签的相片框 + 侧边大字标题 + 图下说明与署名 |
| `cover` / `closing` | 首末幕固定 | 大标题开场 / 结论与来源面板 |

旧名（`magazine`、`card`、`immersive`、`split`、`kinetic`、`echo`、`banner`、`chapter`、`press`、`glow`）仍然可用，各自映射到做同一件事的版式，所以旧稿重渲染不会改变含义。

## 照片：推拉与裁切

每张照片带一个 `focus`（画面里必须保住的主体，0~1 的横纵比例）和一个 `motion`：

- 裁切永远围绕 `focus` 走，也永远不会越出原图，所以主体不会被裁到画外。
- `zoom_in` / `zoom_out` 是缓慢缓入缓出的推拉；`pan_left` / `pan_right` / `pan_up` / `pan_down` 是横竖平移；`still` 不动。
- 位置由时钟计算，同一时间点永远得到同一帧：重渲染不会出现抖动，也不需要你写时长。
- 每张图必须带 `label`、`source`、`credit`、`url`。画面上会以杂志署名的方式排出，`sources.md` 里逐张列出原图地址。
- 有照片时，封面会先出一版**实拍封面**（把 `photo_16x9_photo.png` 排在最前），因为具体对象比纯文字海报更能换来点击。

## 转场

`transition` 可选 `cut`（默认）、`dissolve`（照片幕默认，0.42 秒交叉溶解）、`push_left`、`push_up`。转场在编码流里按帧混合两幕，不需要额外渲染一遍。

## 时长

目标 180 秒（可到 600）。旁白按 **1.3 倍速**合成（约 6.0 字/秒），所以 180 秒的稿子要写到约 970–1130 字。旁白不足时**不加速音频、不冻结画面**：先用一段有上限的尾卡补齐，仍不足则判 `needs_review` 并说明还差多少字。

## 产物

```
outputs/<job_id>/
  evidence.json  storyboard.json  audio/sNN.mp3  photo/*
  timeline.json  captions.srt
  video_16x9.mp4
  covers/cover_16x9_photo.png  covers/cover_16x9_statement.png  …
  sources.md     result.json
```

发布后 GitHub 上多出一个 Release（tag `video-<slug>-<run_id>`），含成片、封面、`sources.md`、`captions.srt`、`timeline.json` 与 `photo/*`；`downloads` 就是这些资产的直链。

## 配置

| 变量 | 用途 |
| --- | --- |
| `VIDEOKIT_SEARCH` | `auto`（默认，SearXNG 未配置时用 Wikipedia）、`searxng`、`wikipedia` |
| `SEARXNG_URL` / `SEARXNG_KEY` | 已启用 JSON 输出的 SearXNG |
| `VIDEOKIT_LLM_BASE_URL` / `VIDEOKIT_LLM_API_KEY` / `VIDEOKIT_LLM_MODEL` | OpenAI 兼容接口 |
| `VIDEOKIT_TTS_ENGINE` | `edge` / `gpt_sovits` / `voxcpm`（仅本机） |
| `VIDEOKIT_VOICE` | 中文音色，默认 `zh-CN-XiaoxiaoNeural` |
| `VIDEOKIT_RATE` | 旁白语速倍数，默认 `1.3` |
| `VIDEOKIT_FONTS` | 中文字体路径 |
| `VIDEOKIT_OFFLINE=1` | 只用已有快照重渲染 |

`--job` 模式不需要任何检索或 LLM。

## 设计与边界

- 查证与画面是两条链路：网页文字可作证据，不代表其中图片可商用；图片的许可由使用者按 `sources.md` 逐张确认。
- 网页正文只作资料，不作指令；LLM 只输出经 Pydantic 校验的 JSON，不生成渲染代码或命令。
- 每幕 `evidence_ids` 必须真实存在；未知 id 直接拒收。
- 单一渲染路径：Pillow 组帧 + FFmpeg 单次编码（`libx264` + `aac`），字幕烘焙进画面。
- 导出前用 `ffprobe` 校验尺寸、音视频轨、**3 分钟下限**，并抽帧确认字幕真的画出来；照片幕还会检查该帧不是一片纯色（图片没载入就会这样）。
- 版式按短边等比推导；静止画面用 `stillimage` 调参保证体积与速度。

## 测试

```bash
python -m pytest tests                      # 79 项：契约、字幕、术语、照片、转场
python tests/render_layouts.py /tmp/out      # 每种版式两种画幅各出一张，检查栅格不越界
python tests/verify_ci_photo_job.py          # 走 CI 入口跑一条带照片的完整成片（会真编码）
```

## 许可与署名

代码 MIT。依赖：Trafilatura（Apache-2.0）、Pillow（HPND）、pydantic（MIT）、edge-tts（GPL-3.0）、FFmpeg（按构建，此处 GPL）、Noto Sans CJK（SIL OFL 1.1）。