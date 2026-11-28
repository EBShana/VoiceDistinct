# VoiceDistinct

轻小说多角色有声书生成器：AI 判断每句台词的说话人，按角色分配音色合成，产出带章节轨的 M4B 有声书和可跟读高亮的 EPUB3。

## 功能

- **解析**：EPUB / TXT / MD 自动拆章（EPUB 保留原文档结构，用于后续文字对齐）
- **角色识别**：LLM 通读采样提取角色表（性别、别称、说话习惯）
- **说话人归属**：三层引擎——发声标记锚点（0.98）→ 双人对话奇偶校验（0.92）→ LLM 判定（0.75），低置信度自动进入复核队列；人工金标作为锚点参与奇偶校验，可自动纠正相邻的相位翻转；无名台词按性别归入男路人/女路人
- **多音色 TTS**：小米 MiMo 在线 API（预设音色 + 参考音克隆）或局域网 Qwen3-TTS（vLLM-Omni，支持 LoRA）；哈希缓存，重跑只合成变更段
- **成品输出**：
  - 章节 MP3 + 时间轴对齐 SRT 字幕
  - M4B：QuickTime 章节轨、内封字幕、原书封面
  - EPUB3 Media Overlays：在原 EPUB 上注入音频与 SMIL，保留封面插图，朗读时文字高亮跟读
- **金标闭环**：人工复核沉淀为金标 → 反哺 LLM few-shot 示例 → 评测准确率并校准复核阈值
- **读音规则**：`pronunciation.json` 集中配置 TTS 读音替换（字幕使用实际朗读文本，EPUB 原文与高亮保持不变）

## 环境要求

- Python ≥ 3.10
- ffmpeg / ffprobe 在 PATH 中（拼接、转码、M4B 封装）
- OpenAI 兼容 LLM API（角色识别与归属判定，默认 DeepSeek，可换 MiMo 等）
- TTS 二选一：MiMo API key，或局域网 vLLM-Omni 部署的 Qwen3-TTS

## 安装

```bash
pip install -e .
cp .env.example .env   # 填入 LLM_API_KEY 与 MIMO_API_KEY
```

## 快速开始

```bash
# 端到端：角色识别 → 归属标注 → 合成（已完成的阶段自动跳过，可中断续跑）
voicedistinct run "book.epub"

# 打包成品
voicedistinct m4b "book.epub"     # → data/audiobooks/<书名>/<书名>.m4b
voicedistinct epub "book.epub"    # → data/audiobooks/<书名>/<书名>.epub
```

也可以分步执行：

```bash
voicedistinct parse "book.epub"               # 查看章节树
voicedistinct characters "book.epub"          # 提取角色表
voicedistinct annotate "book.epub"            # 归属标注（--chapter N 只标第 N 章）
voicedistinct synth "book.epub"               # 合成（--chapter N 只合第 N 章）
```

> `run` 与 `annotate` 重标时会自动保留人工确认/修正过的段；`synth` 按段缓存，修正说话人后重跑只重新合成受影响的段。

## 金标工作流（提高准确率）

```bash
voicedistinct review "book.epub"              # 列出待复核对话
voicedistinct review "book.epub" -i           # 交互复核：回车=确认 / 输入角色名=修正 / s=跳过 / q=退出
voicedistinct review "book.epub" --sample 20  # 额外随机抽查 20 句高置信度对话（锚点/parity 盲区）
voicedistinct review "book.epub" --narration  # 列出旁白段，人工发现被漏判成旁白的台词
voicedistinct fix "book.epub" 2 35 雪之下雪乃  # 直接修正第 2 章段 35
voicedistinct fix "book.epub" 2 35 雪之下雪乃 --dialogue  # 把误判为旁白的台词改回对话
voicedistinct add-character "book.epub" 新角色 --gender 女 --alias 小新  # 补充 LLM 漏掉的角色
voicedistinct confirm "book.epub" 2 5 6 7     # 批量确认正确段

voicedistinct gold list "book.epub"           # 查看已标记金标
voicedistinct gold export "book.epub"         # 导出 data/gold/<书名>.json
voicedistinct evaluate "book.epub" --gold "data/gold/<书名>.json"
```

- 确认/修正过的对话在下次 `annotate` 时自动作为 few-shot 示例注入提示词（每角色轮询取样，上限 20 句），并作为**金标锚点**参与奇偶校验——相邻句的相位翻转会被自动纠正
- 高置信度锚点/parity 段不进复核队列，用 `--sample N` 定期抽查防止规则过度自信
- `evaluate` 按来源/章节/置信度区间统计准确率，并给出 `REVIEW_THRESHOLD` 校准建议；评测衡量的是引擎原始判定，人工修正不会污染校准数据
- `gold apply --gold <文件>` 按章号+文本把金标写回为人工修正（重标后恢复，或同结构书籍复用）

## 音色定制

默认男角色用苏打、女角色用冰糖、旁白用白桦（MiMo 预设），可用 `MIMO_MALE_VOICE` / `MIMO_FEMALE_VOICE` / `MIMO_NARRATOR_VOICE` 覆盖；`NARRATOR_VOICE` 优先级更高。

```bash
voicedistinct voices add --name "我的声音" --kind reference ref.wav --ref-text "参考音原话"
voicedistinct voices add --name "少年音" --kind preset --voice-id Milo
voicedistinct voices list
voicedistinct voices assign "book.epub" 桐人 我的声音
```

- `reference`：参考音克隆（MiMo 走 voiceclone 模型；Qwen 本地克隆需要 ref-text）
- `lora`：仅 qwen_local 后端支持，MiMo 上自动回退预设并告警
- 旁白音色可用环境变量 `NARRATOR_VOICE` 覆盖

## 读音规则

编辑 `pronunciation.json`（源码仓库根目录；安装包读取包内 `voicedistinct/data/pronunciation.json`，也可用 `PRONUNCIATION_FILE` 指定自定义文件）：

```json
{"塚": "肿", "-": ""}
```

## 配置（.env）

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI 兼容 LLM | DeepSeek |
| `LLM_THINKING` | MiMo 思考模式，归属任务建议 `disabled` | 空 |
| `TTS_BACKEND` | `mimo` 或 `qwen_local` | `mimo` |
| `MIMO_API_KEY` / `MIMO_BASE_URL` | MiMo TTS | 官方地址 |
| `MIMO_MALE_VOICE` / `MIMO_FEMALE_VOICE` / `MIMO_NARRATOR_VOICE` | MiMo 默认预设音色 | 苏打 / 冰糖 / 白桦 |
| `PRONUNCIATION_FILE` | 自定义读音表路径 | 仓库或包内默认 |
| `QWEN_TTS_ENDPOINT` / `QWEN_TTS_MODEL` | vLLM-Omni 部署地址与模型 | — |
| `TTS_CONCURRENCY` | 并发合成请求数 | 3 |
| `NARRATOR_VOICE` | 旁白音色覆盖 | 后端默认 |
| `REVIEW_THRESHOLD` | 复核队列置信度阈值 | 0.8 |
| `DATA_DIR` | 数据库/缓存/输出根目录 | `./data` |

## 输出目录

```
data/
├── voicedistinct.db          # 书籍、角色、标注、音色资产
├── audiobooks/<书名>/         # 章节 MP3+SRT、M4B、EPUB3
├── gold/<书名>.json           # 导出的金标
└── cache/<backend>/           # 按段哈希缓存的 WAV
```

## 测试

```bash
pip install -e ".[dev]"
pytest
```

涉及 ffmpeg 的用例在缺少 ffmpeg 时自动跳过。