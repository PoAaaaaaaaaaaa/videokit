"""Builds a 22-scene board that deliberately breaks the caption rules.

The point is to see the warnings a real writer would get: a translated name, a
Chinese numeral, a run-on sentence without punctuation, and a name spoken but not
shown. The board is otherwise valid, so it should pass structural validation and
come back with warnings rather than an error.
"""
from __future__ import annotations

import json
from pathlib import Path

ev = [{"id": "ev_01", "url": "https://example.com/a",
       "quote": "公开资料显示单位算力成本在一年内显著下降，具体幅度因统计口径不同而异，需要结合场景判断。",
       "title": "算力成本研究", "site": "example.com"}]

# Scenes 2-4 break a rule each; the rest are clean and dense.
openers = [
    ("statement", "超微半导体的显卡卖得好", "超微半导体在2024年的出货量增长了百分之三十五这是一个很长的没有标点符号的句子",
     ["显卡", "出货量"]),
    ("statement", "这是英伟达的对比", "英伟达在同一时期把价格压得更低，市场份额因此上升了不少。",
     ["价格", "份额"]),
    ("statement", "AMD 的架构更省电", "AMD 的架构在同功耗下能多跑一截，这是它被数据中心选中的原因。",
     ["架构", "功耗"]),
]

clean = [
    "制程从五纳米走到三纳米，同一块晶圆能切出更多裸片，单位成本自然下降，这是最直接的一条。",
    "架构优化让同样的晶体管做更多的事，这部分收益往往被低估，因为它在参数表上看不出来。",
    "规模效应把设计和流片的固定成本摊薄，产量越大，每一颗芯片越便宜，这是制造业的常识。",
    "数据中心把机柜功率从十千瓦推到四十千瓦，供电和散热反而成了比芯片更紧的瓶颈。",
    "推理框架把算子融合和显存复用做到了极致，端到端延迟下降了一半以上，成本随之下降。",
    "量化把权重从十六位压到四位，精度损失很小，吞吐却翻了好几倍，这是最直接的降本手段。",
    "批处理把很多请求合并成一批，显示卡的占用率从三成提到九成，单位推理成本直接除以三。",
    "公有云的按量计费把固定成本变成可变成本，小团队因此能先把产品跑起来，不用一次性投入。",
    "开源模型把训练成果公开，后来者不用重复付出同样的代价，这是成本下降里最容易被忘记的一环。",
    "先进封装把多颗小芯片拼在一起，良率比一整块大芯片高得多，单位面积的有效产出因此上升。",
    "供应端的竞争同样关键，同一款产品有第二家能做，价格谈判的格局就完全不一样了。",
    "出口管制改变了供给结构，同一款卡在不同市场的价格差出一倍，这部分的成本被转嫁到下游。",
    "自建集群的公司很快发现，买卡只是开始，网络和存储的投入往往被低估，这部分能占一半预算。",
    "模型结构上的改进让同样的参数量用更少的乘加完成一次推理，这是软件侧真正被忽略的贡献。",
    "调度做得好和做得差，有效算力能差出一半，这是同样的硬件跑出不同结果的根本原因。",
    "电价和土地的差别同样显著，同一个集群放在不同省份，度电成本能差出四成，长期看很关键。",
    "推理的需求曲线和训练不一样，它更平稳，也更贴近真实的用户请求，因此更容易做容量规划。",
    "缓存和预填充把重复的请求挡在前面，命中率每提高十个百分点，后端压力就下降一截。",
]

scenes = []
for index, (layout, screen, voice, words) in enumerate(openers, start=1):
    scenes.append({"layout": layout, "voiceover": voice, "on_screen": screen,
                   "keywords": words, "evidence_ids": ["ev_01"]})
for text in clean:
    scenes.append({"layout": "statement", "voiceover": text, "on_screen": text[:12],
                   "keywords": ["成本", "效率"], "evidence_ids": ["ev_01"]})
scenes.insert(0, {"layout": "cover", "voiceover": "算力便宜了两个数量级，这是三件事叠在一起的结果。",
                  "on_screen": "算力便宜了两个数量级", "keywords": ["制程", "架构", "规模"],
                  "evidence_ids": ["ev_01"]})
scenes.append({"layout": "closing", "voiceover": "以上数据来自公开资料，结论可以自行核对。",
               "on_screen": "来源可核对", "keywords": [], "evidence_ids": []})

payload = {"topic": "字幕规则验证", "duration": 200, "evidence": ev, "scenes": scenes}
Path("/tmp/warnjob.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
chars = sum(len(scene["voiceover"]) for scene in scenes)
print(f"scenes {len(scenes)}, chars {chars}, est {chars / 5.98:.1f}s")