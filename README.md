# meeting-notes

会议录音 → 带说话人的文字稿 → 结构化会议纪要。

**音频全程不出本机**：录音、转写、说话人分离都在本地完成（faster-whisper + pyannote，
支持 CUDA），只有最终的文字稿会发给 OpenAI 做总结。

一次会议的流程：

```
录音 ──ffmpeg──► 16k 单声道 wav ──┬─ pyannote ──► 说话人时间轴 ─┐
                                  └─ whisper ──► 文字分段 ─────┴─► 对齐合并
                                                                     │
                                              人员库比对 ◄────────────┤
                                                （认出谁是谁）        ▼
                                                              transcript.md
                                                                     │
                                                     notes.md ◄── OpenAI 总结
```

两个特点：

- **同时录麦克风和系统输出**，你的声音和会议里其他人的声音都会录进去。
  用 Windows WASAPI loopback，不依赖虚拟声卡或任何外部录音工具。
- **人员库会积累**。每场会结束后认不出的说话人会留一段样本，你标注一次，
  之后再遇到同一个人就自动认出来，纪要里的待办直接落到他名下。

## 纪要长什么样

固定六段：

1. **会议目的**
2. **讨论要点** —— 列表，每条附时间戳
3. **达成的一致**
4. **每个人的 Goal 与 Next Step** —— 按人分组，每条 Next Step 必须写清**交付物**和**时间节点**
5. **悬而未决 / 分歧**
6. **需要补充的信息** —— 缺负责人 / 缺时间 / 缺验收标准的，逐条列出为什么需要、该找谁确认

没说的绝不编：时间没提就写「时间节点：未定」，没人认领的归到「待指派」，
这些缺口都会在第六节汇总成待确认事项。每条都带时间戳，可以回原文核对。

## 目录结构

三层，依赖方向只能是 `app → component → util`：

| 层 | 放什么 | 命名 |
|---|---|---|
| `app` | 界面 | tab 按业务块命名 |
| `component` | 业务逻辑 | **业务词汇**（`transcription` 而不是 `transcribe`） |
| `util` | 技术层原子能力 | **技术能力**（`transcribe_helper`），不含任何会议概念 |

```
app/                          界面
  ui_meet/
    context.py                两行：meeting_context = MeetingApplication()
    ui_main.py                页面组装，程序入口
    tabs/
      note_taking_tab.py          会议记录
      speaker_annotation_tab.py   人物声音标注

component/                    业务逻辑，两块，对应界面的两个 tab
  meeting_application.py      门面：对外全部能力 + 命令行入口
  common/
    types.py                  Utterance
    naming.py                 会议目录名、说话人名字映射
    formatting.py             时长格式
  note_taking/                ── 会议记录（四步，每步自带它要的技术封装）
    recording.py              1 录音       ← audio_capture_helper
    identification.py         2 识别人物   ← diarize_helper
    transcription.py          3 转文字     ← transcribe_helper
    summary.py                4 做总结     ← openai_helper
    service.py                编排 2→4，自己不碰任何技术封装
  speaker_annotation/         ── 人物声音标注
    repository.py             人员与声纹的存储（一对多、合并、改名）
    service.py                人员库查询与标注、声纹比对

util/                         技术层，数据形状定义在产出它的 helper 里
  audio_helper.py             ffmpeg 转码与时长探测
  audio_capture_helper.py     设备枚举、双路采集、wav 读写
  transcribe_helper.py        faster-whisper 封装（定义 Segment）
  diarize_helper.py           pyannote 封装（定义 Turn）
  openai_helper.py            OpenAI Responses API 封装

config/                       settings.py 配置，*_prompt.md 提示词
model/                        download_models.py 预下载；whisper/ pyannote/ 存权重
```

**界面只认 `context.py` 一个名字**，tab 里不直接 import component。
`ui_meet/context.py` 就两行，任何业务判断都在 `MeetingApplication` 上。

**每个步骤持有且只持有它自己那一个技术封装**，编排层一个都不碰 —— 如果某个步骤
模块没用到对应的 helper，说明活儿漏到编排层了。

每个模块底部都有 `demo_xxx()` 自测，可以单独跑，见文末。

### 数据目录

运行时生成，都不在版本库里：

| 目录 | 存什么 | 能否删除 |
|---|---|---|
| `data/meeting/<会议名>/` | 会议录音（混音 wav + 两条原始轨） | 🚫 **绝不删除** |
| `data/speaker/` | 人员库与声纹样本 | 🚫 **绝不删除** |
| `data/term/` | 词汇表（手工维护） | 🚫 **绝不删除** |
| `output/meeting/<会议名>/` | 文字稿与纪要 | 🚫 **绝不删除** |
| `data/cache/` | 转码与转写缓存 | ✅ 可清空，自动重建 |
| `model/` | 模型权重 | ✅ 可删，重跑会重新下载 |

原始音频放在 `data/` 而不是 `output/`，是为了让「清空生成物」这个动作永远碰不到它。
`PathConfig.PROTECTED` 里列着前四个，任何清理逻辑都必须绕开。

## 安装

需要 Windows（录制系统输出用的是 WASAPI loopback）、Python 3.12，
以及一块 N 卡（可选，但转写会快一个数量级）。

### 1. ffmpeg

```bash
winget install --id Gyan.FFmpeg -e
```

装完**重开一个终端**，`ffmpeg -version` 能跑通即可。已经装过却提示找不到，
说明当前终端 / IDE 是在装之前打开的，继承了旧的 PATH —— 重启它。

### 2. 依赖

```bash
uv sync
```

`pyproject.toml` 里把 torch / torchaudio 指向了 CUDA 12.8 的 index，`uv sync` 直接装
CUDA 版。没有 N 卡就把 `[[tool.uv.index]]` 和 `[tool.uv.sources]` 两段删掉，回到 CPU 版。

验证 GPU：

```bash
uv run python -c "import torch, ctranslate2; print(torch.cuda.is_available(), ctranslate2.get_cuda_device_count())"
```

应输出 `True 1`。`TranscribeConfig.DEVICE = "auto"` 会自动选 cuda 并用 float16。

### 3. 两个 key

```bash
copy env_example .env
```

- `OPENAI_API_KEY` — 生成纪要用，https://platform.openai.com/api-keys
- `HF_TOKEN` — 说话人分离用，https://huggingface.co/settings/tokens 建一个 read token

**光有 HF token 不够**，还要在网页上接受三个模型的使用条款，少一个就会在更深的
地方报 403（401 = token 无效，403 = 没接受条款）：

- https://hf.co/pyannote/speaker-diarization-3.1
- https://hf.co/pyannote/segmentation-3.0
- https://hf.co/pyannote/speaker-diarization-community-1

### 4. 预下载模型（可选，建议）

```bash
uv run python -m model.download_models
```

先把 whisper（约 3GB）和 pyannote 拉到 `model/` 下，免得第一场真会议开到一半才开始下载。
加 `--check` 只查看已下载了什么。

### 5. 词汇表（可选）

语音识别对没听过的专名会硬猜 —— FastLio 听成 "fast leo"，T&S 听成「梯艾斯」。
把这些词写进 `data/term/`，**每行一个**，`#` 开头是注释：

```bash
copy data\term\person.example.txt data\term\person.txt
copy data\term\place.example.txt data\term\place.txt
copy data\term\organisation.example.txt data\term\organisation.txt
copy data\term\technical.example.txt data\term\technical.txt
```

分四类（人名 / 地名 / 机构 / 术语）而不是并成一张表，是因为「这是部门、那是模型」
本身能帮模型判断某个听错的词该往哪边靠。

**词表是拼写的唯一权威 —— 表里怎么写，纪要里就怎么写，不翻译。** 有英文名的写英文
（`Harvard`），没有英文名的直接写中文（`深蓝学院`），后者硬译反而没人认得。

改完直接重跑即可，不用重启：每次运行都重新读文件，转写缓存的键里也带了词表指纹，
词表一变会自动重新转写。

## 使用

### 网页版

```bash
uv run python -m app.ui_meet.ui_main
```

浏览器打开 http://127.0.0.1:7862（PyCharm 里直接点 ▶ 跑 `app/ui_meet/ui_main.py` 也行）。

#### 第一个 tab：录制与纪要

填会议主题 → 选麦克风和扬声器 → 「开始录制」→ 开完会「停止录制」→ 「生成纪要」。

也可以不现场录，用下方的**选择录音文件**载入一个已有录音（支持 mp3 / m4a / wav / mp4 等
13 种格式），同样能出纪要。

停止后页面会显示两路各自的电平。**其中一路接近 0 就说明设备选错了或被静音** ——
开会前先录十秒看一眼，比开完会才发现强。

#### 第二个 tab：声音标注

每场会结束后，每个说话人都会带一段样本存到这里，并附上机器的判断：

| 相似度 | 处理 | 你要做的 |
|---|---|---|
| ≥ 0.55 | 直接标好，纪要里已用这个名字 | 听一下复核，对就点「确认」 |
| 0.40 – 0.55 | 标成「疑似 XXX」，不占用名字 | 确认或改成正确的人 |
| < 0.40 | 留空 | 你来写是谁 |

确认之后，下次再遇到同一个人就自动认出来。右侧人员库可以改名、合并
（同一个人被建成两条记录时）、删除。

**标注前先听那段音频。** 说话人分离偶尔会把两个人并进同一个聚类，
不听就随手起名的话，这条被污染的声纹会一直影响后续匹配 —— 那种样本应该「丢弃这条」。

几个设计上的取舍：

- **只有你确认过的样本会参与后续比对。** 机器自己猜的不作为下一次的判断依据，
  否则一次错判会顺着传下去。
- 同一个人的多条声纹**不做平均**，匹配时取最高分。头戴麦和会议室麦的声纹差别不小，
  分开存能让其中任何一条促成匹配。
- 一个人攒够 8 条已确认声纹后不再新增样本，否则常来开会的人每周都会多一条，
  而后面那些对匹配已无贡献。

阈值在 `config/settings.py` 的 `SpeakerConfig` 里调。日志每次都打出实际相似度 ——
实测同一人跨不同采集链路 0.91–0.95，不同人 0.0–0.1，中间空档很宽。

### 命令行

处理一个已有录音：

```bash
uv run python -m component.meeting_application run 会议录音.m4a --speakers 4 --title "Q3 排期评审"
```

`--speakers` 知道就填，说话人分离会准很多。

推荐的两步走：先只出文字稿，人工看一眼谁是谁 ——

```bash
uv run python -m component.meeting_application run 会议录音.m4a --speakers 4 --transcript-only
```

打开 `output/meeting/会议录音/transcript.md` 确认 `SPEAKER_00` 是谁，带上真名重跑
（转写有缓存，这一步很快）：

```bash
uv run python -m component.meeting_application run 会议录音.m4a --names "SPEAKER_00=张三,SPEAKER_01=李四"
```

改完文字稿里的错字后，只重新生成纪要、不重跑转写：

```bash
uv run python -m component.meeting_application notes output\meeting\会议录音\transcript.md
```

| 参数 | 说明 |
|---|---|
| `--speakers N` | 确切的说话人数 |
| `--min-speakers` / `--max-speakers` | 不确定人数时给个范围 |
| `--names` | `SPEAKER_00=张三,...`，或一个 JSON 文件路径 |
| `--title` | 会议主题，作为上下文给模型，也用来命名输出目录 |
| `--out` | 指定输出目录 |
| `--language zh` | 指定语言，默认自动检测 |
| `--whisper-model medium` | 机器慢可以降到 `medium` / `small` |
| `--llm-model` | 换总结用的 OpenAI 模型 |
| `--no-diarize` | 跳过说话人分离（快，但 Next Step 落不到具体人头上） |
| `--transcript-only` | 只出文字稿，不调大模型 |
| `--no-cache` | 忽略缓存全部重跑 |

### 调整纪要风格

提示词全在 `config/*.md`，改这里不用动代码：

| 文件 | 作用 |
|---|---|
| `system_prompt.md` | 写作规则、防幻觉约束、专名拼写规则 |
| `notes_prompt.md` | 纪要的六段结构 |
| `chunk_prompt.md` | 长会议分块时提取要点 |
| `merge_prompt.md` | 把各块要点合成完整纪要 |

模型、分块阈值、合并间隔这些参数在 `config/settings.py` 的各 `XxxConfig` 类里。

## 单模块自测

每个模块底部都有 `demo_xxx()`，可以单独跑。纯离线、不花钱的：

```bash
uv run python -m component.common.formatting
uv run python -m component.common.naming
uv run python -m component.note_taking.transcription
uv run python -m component.note_taking.identification
uv run python -m component.note_taking.service
uv run python -m component.speaker_annotation.repository
uv run python -m component.speaker_annotation.service
uv run python -m component.meeting_application
uv run python -m app.ui_meet.tabs.note_taking_tab
uv run python -m app.ui_meet.tabs.speaker_annotation_tab
```

录音器的自测会真的录 5 秒并报告两路电平：

```bash
uv run python -m component.note_taking.recording
```

下面这些需要录音文件或 API key：

```bash
uv run python -m util.audio_helper 会议录音.m4a
uv run python -m util.transcribe_helper 会议录音.m4a
uv run python -m util.diarize_helper 会议录音.m4a 4
uv run python -m component.note_taking.summary
```

## 关于准确度

- **转写**：中文会议用 `large-v3`。远场、多人抢话、方言口音会明显掉准确率，
  专有名词几乎一定要靠词汇表纠正。
- **说话人分离**：`--speakers` 给准了效果最好。多人同时说话时会串标签，
  所以提示词里明确要求「内容和标签冲突时以内容为准，不确定就不点名」。
- **纪要**：Next Step 只从文字稿里实际认领 / 指派的内容提取，不猜；
  没人认领的归到「待指派」，时间没提就写「未定」，所有缺口在第六节汇总。

## 会议录音怎么来

网页版的录制功能会同时录麦克风和系统输出，一般够用。如果要处理别处来的录音：

- Slack / Zoom / Teams 的会议录制文件，下载后用「选择录音文件」载入即可
- 自己录：录**系统输出（loopback）**才能收到所有人的声音，只录麦克风就只有你自己
