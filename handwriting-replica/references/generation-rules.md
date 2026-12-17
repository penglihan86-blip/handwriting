# 生成、排版与反馈规则

## 字形来源（严格按优先级）

1. **P1 real phrase**：训练行中连续2–6字的已自检真实字序列（同来源同行）。短语只在同段落内生效；仅使用再通过质量门的真实字。
2. **P2 real single**：已通过保守质量门的真实单字变体。每个字有多个版本时打乱轮换，避免紧邻重复完全相同版本；按源内中位字高缩放，保留自然相对大小。
3. **P3 personal stroke model（v2，无印刷字体回退）**：未见字用 `stroke_model.py` 的公开笔画中心线 + 实测个人笔触重绘：
   - 汉字结构来自本地 Make Me a Hanzi medians（仅中心线，不是字体轮廓/栅格）；数字/拉丁/标点用内置矢量笔路；
   - 用实测笔宽4.4px、起/中/收压力、字宽高、轻微倾斜/抖动绘制真实圆头钢笔笔画；
   - 不调用任何系统字体；`manifest.placements[].font` 必须为空；provenance=`P3_personal_stroke_model`；
   - 不声称为真实字形或原作者亲笔。
4. 未被安全门接受的真实候选不会“凑数”调用；回退 P3。

## 自然排版

- 基准：字高中位57px、字宽中位47px、行距73px、基线/行心小抖动约±1.5px；字后间距基线=0.07字宽（来自实测紧框间隙P50–P90）；标点前后紧一些。
- 段落：文本 `\` 与换行视为分段；除第一段外首行缩进约2.42个实测字宽；可按 `--indent-first` 打开首段缩进。
- 折行：按每字渲染宽度做像素预算，不固定字数硬切；ASCII字母数字成词不拆；行首避让闭标点并允许约0.72字宽 hang；页尺寸可 auto 或 fixed 2300px 高。
- 分页：fixed模式一行不跨页；每页保留上下安全边距；输出每页 manifest 坐标，自动检查 out_of_page_bounds。
- 连笔：`--cursive` 影响合成字的起收压力与微扰；跨字仅在相同行、汉字相邻、间隙允许时以低概率（基准0.075×cursive/0.30）画轻微贝塞尔发丝连接，alpha≤0.72，限制数量。纯规则效果，不是人体运动模型。
- v2 选字：真实字多版本按相邻笔宽/墨色/字高/基线中心联合打分，避免相邻同 glyph_id；保留 `cell_center_offset_ratio` 原始基线偏移；旧缓存需 source_fingerprints 匹配，否则报 stale cache。
- 墨色/纸：背景为合成浅米纸纹理，不复制学校标识；ruled 仅极浅虚横线；透明墨迹 PNG 只含字。

## 反馈参数（有界、可审计）

`profiles/peng/feedback.json` 存历史与 overrides；`feedback_log.jsonl` 追加日志；SQLite feedback 表镜像。CLI:

```powershell
.\run.cmd feedback --issue "..." --correction "..." --param cursive_delta --delta 0.05 --source actual_user
```

- `cursive_delta` ±区间：叠加命令行 cursive 后过滤到[0,1]；
- `stroke_gain`：正=略粗、负=略细；对字 alpha 做温和形态混合；
- `char_scale_delta`：同时改基字高/宽；
- `spacing_delta`：改字后 spacing_ratio；
- `line_pitch_delta`：按相对量改行距；
- `rotation_delta`：改微旋转标准差倍数；
- `variation_delta`：改尺度/微扰幅度倍数。

历史记录中有原设计对话的 7 条修正，`source=imported_from_conversation`；报告不把它们当本轮已测指标。不能用反馈改原始图像或偷偷改文字。

## 生成后自动检查

- `text_integrity.exact_normalized_match`：去空白后的 Han/字母数字序列=输入；
- `exact_with_punctuation_match`：**含标点逐字符**与输入（换段符不计）相等；生成命令返回码2表示不通过；
- `out_of_page_bounds`必须空；
- `ocr_verify`独立可读性（见 evaluation-rules）；
- manifest 每个 placement 的来源 P1/P2/P3、glyph_id/source_id/font、坐标/尺寸/倾角，可回溯真实样本。
