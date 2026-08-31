# meeting-notes

会议录音 → 带说话人的文字稿 → 结构化会议纪要。

音频**全程不出本机**：转写用本地 faster-whisper，说话人分离用本地 pyannote。
只有最终的文字稿会发给 OpenAI 做总结。

```
录音文件 ──ffmpeg──► 16k 单声道 wav ──┬─ faster-whisper ─► 带时间戳的文字分段 ─┐
                                      └─ pyannote ───────► 说话人时间轴 ───────┴─► 对齐合并
                                                                                    │
                                                            transcript.md ◄──────────┤
                                                                                    ▼
                                                              notes.md ◄────── OpenAI 总结
```

纪要固定六段：

1. **会议目的**
2. **讨论要点** —— 列表，每条附时间戳
3. **达成的一致**
4. **每个人的 Goal 与 Next Step** —— 按人分组，每条 Next Step 必须写清**交付物**和**时间节点**；
   没人认领的归到「待指派」
5. **悬而未决 / 分歧**
6. **需要补充的信息** —— 缺负责人 / 缺时间 / 缺验收标准的，逐条列出为什么需要、该找谁确认

没说的绝不编：时间没提就写「时间节点：未定」，交付物说不清就写「待明确」，
这些在第六节都会有对应的一条。

## 结构

三层，依赖方向只能是 `app → component → util`：

- **app** 放界面。tab 只 import `ui_meet/context.py`，不直接碰 component。
- **component** 放业务逻辑，用**业务词汇**命名（`transcription` 而不是 `transcribe`）。
  **业务块和 UI 的 tab 一一对应**：一个「会议记录」，一个「人物声音标注」。
- **util** 放技术层原子能力，按**技术能力**命名（`transcribe_helper`），不含任何会议概念，
  且**不许反向引用 component**。

目录范式与 [robot-guide](https://github.com/rfouyang/robot-guide) 一致：每块出一个
`service.py`（大的再拆 `repository.py`），根门面是 `<domain>_application.py`，
`context.py` 放在 ui 包里，tab 按业务块命名。

```
app/                          界面
  ui_meet/
    context.py                两行：meeting_context = MeetingApplication()
    ui_main.py                页面组装
    tabs/
      note_taking_tab.py          会议记录 tab
      speaker_annotation_tab.py   人物声音标注 tab

component/                    业务逻辑，两块，对应两个 tab
  meeting_application.py      门面：对外全部能力 + 命令行入口
  common/
    types.py                  Utterance（业务形状；Segment/Turn 各自跟着 helper 走）
    naming.py                 会议目录名、说话人名字映射
    formatting.py             时长格式，三处共用
  note_taking/                ── 会议记录（四步，每步自带它要的技术封装）
    recording.py              1 录音       ← audio_capture_helper
    identification.py         2 识别人物   ← diarize_helper
    transcription.py          3 转文字     ← transcribe_helper
    summary.py                4 做总结     ← openai_helper
    service.py                编排 2→4，自己不碰任何技术封装
  speaker_annotation/         ── 人物声音标注
    repository.py             人员与声纹的存储（一对多、合并、改名）
    service.py                人员库查询与标注、声纹比对

util/                         技术层原子能力（数据形状定义在产出它的 helper 里）
  audio_helper.py             ffmpeg 转码与时长探测
  audio_capture_helper.py     设备枚举、双路采集、wav 读写
  transcribe_helper.py        faster-whisper 封装（定义 Segment）
  diarize_helper.py           pyannote 封装（定义 Turn）
  openai_helper.py            OpenAI Responses API 封装

config/                       settings.py 配置，*_prompt.md 提示词
model/                        download_models.py 预下载；whisper/ pyannote/ 存权重
```

## 数据目录

| 目录 | 存什么 | 能否删除 |
|---|---|---|
| `data/meeting/<会议名>/` | **会议录音**（混音 wav + 两条原始轨） | 🚫 **绝不删除** |
| `data/speaker/` | **人员库与声纹样本**（`library.json` + `clips/`） | 🚫 **绝不删除** |
| `output/meeting/<会议名>/` | **文字稿与纪要**（transcript.md / notes.md） | 🚫 **绝不删除** |
| `data/term/` | **词汇表**（person / place / organisation / technical .txt） | 🚫 **绝不删除**（手工维护） |
| `data/cache/` | 转码后的 wav、转写结果缓存 | ✅ 可随时清空，会自动重建 |
| `model/` | 模型权重 | ✅ 可删，重跑会重新下载 |

前四个目录里的东西**不可再生**：录音丢了就没了，人员库丢了要重新一个个标注。
原始音频放在 `data/` 而不是 `output/`，就是为了让「清空生成物」这个动作永远碰不到它。
`PathConfig.PROTECTED` 里列着这三个目录，任何清理逻辑都必须绕开。

**步骤 1「录音」不在 `service.run()` 里** —— 它由界面驱动（点开始、点停止），
塞不进一个批处理函数，所以 `MeetingRecording` 由 `MeetingApplication` 直接持有。
`service.run()` 拿到一个已有的录音文件，跑 2→4。

每个模块底部都有 `demo_xxx()` 自测，可以单独跑（见文末「单模块自测」）。

## 网页版（推荐）

```bash
uv run python -m app.ui_meet.ui_main
```

PyCharm 里直接点 ▶ 跑 `app/ui_meet/ui_main.py` 即可。已有录音文件时用命令行，见下方。

浏览器打开 http://127.0.0.1:7862：填会议主题 → 点「开始录制」→ 开完会点「停止录制」→ 点「生成纪要」。

**同时录麦克风和系统输出**，也就是你的声音和会议里所有其他人的声音都会被录进去，
不依赖虚拟声卡或任何外部录音工具（Windows WASAPI loopback）。存到
`data/meeting/<会议名>/`，除了混音文件还会留两条原始轨（`track-mic.wav` / `track-system.wav`），
事后某段听不清时可以判断是哪一边的问题。

停止后页面会显示两路各自的电平，其中一路接近 0 就说明设备选错了或被静音 —— 
开会前先录十秒看一眼比开完会才发现强。

### 声音标注（第二个标签页）

维护一个**全局人员库**：人是一等记录，一个人可以挂多条声纹（**一对多**）——
同一个同事在不同会议、不同麦克风下的声音都归到他名下，样本越攒越准。

每场会结束后，每个说话人都会带一段样本存进来，并附上机器的判断：

| 相似度 | 处理 | 你要做的 |
|---|---|---|
| ≥ 0.55 | **直接标好**，纪要里已经用了这个名字 | 听一下复核，对就点「确认」 |
| 0.40 – 0.55 | 标成「疑似 XXX」，**不占用名字** | 确认或改成正确的人 |
| < 0.40 | **留空** | 你来写是谁 |

确认之后，下次再遇到同一个人就自动认出来，Goal / Next Step 直接落到他名下，不用再手动 `--names`。

页面上可以：**确认 / 保存**（接受判断，或改成另一个人，或输入新名字建人）、
**清空标注**（判断错了但你也说不准是谁，留空等以后）、**丢弃这条**（噪音或串了两个人的样本）。
右侧人员库可以改名、合并（同一个人被建成两条记录时）、删除。

关键设计：

- **只有你确认过的样本会参与后续比对。** 机器自己猜的不作为下一次的判断依据，
  否则一次错判会顺着传下去，越错越远。
- 同一个人的多条声纹**不做平均**，匹配时取最高分。头戴麦和会议室麦的声纹差别不小，
  分开存能让其中任何一条促成匹配，平均反而把每条都拉偏。
- 一个人攒够 `MAX_SAMPLES_PER_PERSON`（默认 8）条已确认声纹后就不再新增样本，
  否则常来开会的人每周都会多一条，而后面那些对匹配已经没有贡献。
- 阈值在 `SpeakerConfig` 里调。日志每次都打出实际相似度 —— 实测同一人跨不同采集链路
  0.91–0.95，不同人 0.0–0.1，中间空档很宽。
- 数据在 `data/speaker/`（`library.json` 存人员和声纹元数据，`clips/` 存样本音频）。

**标注前先听那段音频。** 说话人分离偶尔会把两个人并进同一个聚类，
不听就随手起名的话，这条被污染的声纹会留在库里持续影响匹配 —— 那种样本应该「丢弃这条」。

### 词汇表

语音识别对没听过的专名会硬猜 —— FastLio 听成 "fast leo"，T&S 听成「梯艾斯」。
把这些词写进 `data/term/`，**每行一个**，`#` 开头的行是注释：

```
data/term/person.txt         人名
data/term/place.txt          地名
data/term/organisation.txt   机构名、部门名
data/term/technical.txt      专业术语、项目名、模型名
```

分四类而不是并成一张表，是因为「GTO 是部门、GraspNet 是模型」这个信息本身
能帮模型判断某个听错的词该往哪边靠。

**词表是拼写的唯一权威 —— 表里怎么写，纪要里就怎么写，不翻译。**
有英文名的写英文（`Harvard`、`FastLio`），没有英文名的直接写中文
（`北京人行`、`智元`），后者硬译成英文反而没人认得。不在表里的名字：
有通行英文写法的用英文，没有的保留原文，一律不自己音译。

两处都会用上：**转写时**作为 whisper 的提示在识别阶段纠偏，**总结时**作为唯一正确
拼写让模型还原文字稿里的错拼。改完文件直接重跑即可，**不用重启** ——
每次运行都重新读文件，而且转写缓存的键里带了词表指纹，改了词表会自动重新转写。

提示词全在 `config/*.md`，调纪要风格改这里，不用动代码。
模型、分块阈值、合并间隔等参数在 `config/settings.py` 的各 `XxxConfig` 类里。

## 一次性安装

### 1. ffmpeg

```bash
winget install --id Gyan.FFmpeg -e
```

装完**重开一个终端**（PATH 需要刷新），`ffmpeg -version` 能跑通即可。

### 2. 依赖

```bash
uv sync
```

`pyproject.toml` 里已经把 torch / torchaudio 指到 CUDA 12.8 的 index（`[[tool.uv.index]]`），
`uv sync` 直接装 CUDA 版，不用额外操作。换到没有 N 卡的机器上跑，把那两段
`[[tool.uv.index]]` 和 `[tool.uv.sources]` 删掉即可回到 CPU 版。

验证 GPU：

```bash
uv run python -c "import torch, ctranslate2; print(torch.cuda.is_available(), ctranslate2.get_cuda_device_count())"
```

应该输出 `True 1`。`TranscribeConfig.DEVICE = "auto"` 会自动选 cuda 并用 float16。

### 3. 配置

```bash
copy .env.example .env
```

填两个 key：

- `OPENAI_API_KEY` — 总结用，https://platform.openai.com/api-keys
- `HF_TOKEN` — 说话人分离用，https://huggingface.co/settings/tokens 建一个 read token

说话人分离**还需要在网页上接受模型条款**（401 = token 无效，403 = 没接受条款），
**三个都要点**一次同意 —— 少一个就会在更深的地方失败：

- https://hf.co/pyannote/speaker-diarization-3.1
- https://hf.co/pyannote/segmentation-3.0
- https://hf.co/pyannote/speaker-diarization-community-1

### 4. 预下载模型（可选，但建议）

```bash
uv run python -m model.download_models
```

先把 whisper（约 3GB）和 pyannote 拉到 `model/` 下，免得第一场真会议开到一半才开始下载。
`--check` 只看已下载了什么。

## 命令行

已有录音文件时用这个：

```bash
uv run python -m component.meeting_application run 会议录音.m4a --speakers 4 --title "Q3 排期评审"
```

`--speakers` 知道就填，说话人分离会准很多。

### 推荐的两步工作流

第一遍只出文字稿，人工看一眼谁是谁：

```bash
uv run python -m component.meeting_application run 会议录音.m4a --speakers 4 --transcript-only
```

打开 `output/meeting/会议录音/transcript.md` 确定 `SPEAKER_00` 是谁，带上真名重跑
（转写结果有缓存，这一步很快）：

```bash
uv run python -m component.meeting_application run 会议录音.m4a --speakers 4 --names "SPEAKER_00=张三,SPEAKER_01=李四"
```

改完文字稿里的错字后，只重新生成纪要：

```bash
uv run python -m component.meeting_application notes output\meeting\会议录音\transcript.md
```

### 参数

| 参数 | 说明 |
|---|---|
| `--speakers N` | 确切的说话人数 |
| `--min-speakers` / `--max-speakers` | 不确定人数时给个范围 |
| `--names` | `SPEAKER_00=张三,...`，或一个 JSON 文件路径 |
| `--language zh` | 指定语言，默认自动检测 |
| `--whisper-model medium` | 机器慢可以降到 `medium` / `small` |
| `--llm-model` | 换总结用的 OpenAI 模型 |
| `--no-diarize` | 跳过说话人分离（快，但 Next Step 落不到具体人头上） |
| `--transcript-only` | 只出文字稿，不调大模型 |
| `--no-cache` | 忽略缓存全部重跑 |

## 单模块自测

每个模块底部都有 `demo_xxx()`，可以单独跑：

```bash
uv run python -m component.note_taking.transcription
```

```bash
uv run python -m component.meeting_application
```

人物标注分存储和比对两层，会议记录里的识别那一步也有独立自测，都是纯离线：

```bash
uv run python -m component.speaker_annotation.repository
```

```bash
uv run python -m component.speaker_annotation.service
```

```bash
uv run python -m component.note_taking.identification
```

录音器的自测会真的录 5 秒并报告两路电平：

```bash
uv run python -m component.note_taking.recording
```

下面这些需要录音文件 / API key：

```bash
uv run python -m util.audio_helper 会议录音.m4a
```

```bash
uv run python -m util.transcribe_helper 会议录音.m4a
```

```bash
uv run python -m util.diarize_helper 会议录音.m4a 4
```

```bash
uv run python -m component.note_taking.summary
```

## 关于准确度

- **转写**：中文会议用 `large-v3`。远场、多人抢话、方言口音会明显掉准确率，专有名词几乎一定要人工改。
- **说话人分离**：`--speakers` 给准了效果最好。多人同时说话时会串标签，所以提示词里明确要求
  「内容和标签冲突时以内容为准，不确定就不点名」。
- **纪要**：Next Step 只从文字稿里实际认领/指派的内容提取，不猜；没人认领的归到「待指派」，
  时间节点没提就写「未定」。每条带时间戳出处，可回原文核对；所有缺口在第六节汇总。

## Slack 录音怎么拿

当前版本处理本地文件。两条路：

- huddle 结束后 Slack 会把录制文件放在频道里（需付费套餐开启录制），下载下来直接喂进来；
- 自己录：OBS 或系统录音，录**系统输出（loopback）**才能把所有人的声音都收进去，只录麦克风就只有你自己。

要自动从 Slack 拉取的话，需要一个带 `files:read` 的 Bot Token 调 `files.list` 筛出 huddle 录制文件再下载 —— 这块没做。
