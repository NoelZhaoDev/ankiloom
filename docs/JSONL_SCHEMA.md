# AnkiLoom 标准 JSONL 词典导入契约（`ankiloom_jsonl_v1`）

为避免运行时维护五花八门的第三方 JSON 词典方言，AnkiLoom 的 `L1_JSON` 解析引擎仅直读**单一标准 JSONL 契约**。第三方开源词典（如 Wiktionary / Kaikki、Yomitan、EDICT、自制词表等）请先在外部转换为本格式，再通过一条命令校验入库。

> 仓库内置的无版权演示词典 [assets/demo/demo_en.jsonl](../assets/demo/demo_en.jsonl) 与 [assets/demo/demo_ja.jsonl](../assets/demo/demo_ja.jsonl) 均严格遵循本契约，可直接作为参考样本。

---

## 1. 文件格式要求

- 编码：**UTF-8**（兼容 UTF-8 BOM），扩展名为 `.jsonl` 或 `.ndjson`。
- 结构：**每行一个独立 JSON 对象**（不允许跨行缩进、不允许最外层包数组 `[...]`）；空行自动跳过。
- 严格校验：入库时逐行执行 Pydantic 强校验（`extra="forbid"`，禁止未定义多余字段）；遇到不合规行会**记录行号与原因并跳过**，不会中断整批入库。

---

## 2. 字段定义

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `headword` | `string` | **是** | 词头（主索引键，如 `"ephemeral"`、`"曖昧"`），不可为空 |
| `lang` | `string` | **是** | ISO 639-1 语种代码（小写，如 `"en"`、`"ja"`、`"zh"`、`"fr"`） |
| `aliases` | `string[]` | 否 | 检索别名、词形变体或假名读音（如 `["あいまい"]`、`["ran", "running"]`）；入库时自动建索引指向 `headword`（自动去重并忽略与词头同名项） |
| `pronunciations` | `object[]` | 否 | 发音列表，每项见下表 |
| `senses` | `object[]` | **是** | 释义列表（**至少 1 项**），每项见下表 |
| `tags` | `string[]` | 否 | 词频、考试等级等元信息标签（如 `["C2", "GRE"]`、`["JLPT-N1"]`） |
| `notes` | `string` | 否 | 词源或用法补充（展示在右栏「原词典排版」完整预览区） |

### 2.1 `pronunciations[]` 项结构

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `text` | `string` | **是** | 音标、假名或声调核文本（如 `"/ɪˈfem.ər.əl/"`、`"あいまい [0]"`） |
| `region` | `string` | 否 | 口音或注音体系标识：`"UK"` / `"US"` / `"AU"` 等按 IPA 口音聚合；`"pitch"` / `"pitch_accent"` 归为声调；`"kana"` / `"reading"` 归为假名；`"pinyin"` 归为拼音 |
| `audio_path` | `string` | 否 | 音频路径：推荐填写相对 `storage.local_media_dir`（默认 `./data/media/`）的本地相对路径（如 `"en/ephemeral_uk.mp3"`，自动归一为 `local://...` 支持离线试听与推卡）；也允许 `local://` / `mdd://` 或 `https://` 外链（外链仅作右栏逃生舱试听，不由后端代理下载）；禁止 `..` 路径穿越与绝对路径 |

### 2.2 `senses[]` 项结构

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `pos` | `string` | 否 | 词性标签（如 `"adj."`、`"n."`、`"形動"`、`"名・自サ"`）；右栏预览按词性自动分组 |
| `definition` | `string` | **是** | 释义正文（单解直接写释义；双解时写外语原释并搭配可选 `translation`） |
| `translation` | `string` | 否 | 可选中文译文；提供后工作台自动解锁「双解 / 仅译文 / 仅原释」三态切换 |
| `examples` | `object[]` | 否 | 例句数组，每项含 `text`（必填）、`translation`（可选）、`audio_path`（可选，规则同上） |

---

## 3. 标准样本（`.jsonl`）

实际文件中每条占单独一行：

```json
{"headword": "ephemeral", "lang": "en", "aliases": ["ephemerals"], "pronunciations": [{"text": "/ɪˈfem.ər.əl/", "region": "UK"}, {"text": "/əˈfem.ɚ.əl/", "region": "US"}], "senses": [{"pos": "adj.", "definition": "lasting for only a very short time", "translation": "短暂的；转瞬即逝的", "examples": [{"text": "Fame in the world of rock and pop is largely ephemeral.", "translation": "摇滚与流行乐坛的名声大多转瞬即逝。"}]}], "tags": ["C2", "GRE"], "notes": "源自希腊语 ephēmeros，意为仅持续一天的。"}
{"headword": "曖昧", "lang": "ja", "aliases": ["あいまい"], "pronunciations": [{"text": "あいまい [0]", "region": "pitch"}], "senses": [{"pos": "形動", "definition": "含糊不清的，模棱两可的", "examples": [{"text": "彼の返事はいつも曖昧だ。", "translation": "他的答复总是含糊其辞。"}]}], "tags": ["JLPT-N1", "常用"], "notes": ""}
```

---

## 4. 预检、入库与挂载命令

```bash
# 1. 入库前预检（流式校验全部行、统计有效/无效条数与别名数）
uv run ankiloom inspect-dict "./my_dict.jsonl"

# 2. 标准入库至 ./data/dicts/<dict_id>.sqlite（加 --mount 同步保注释挂载至 config.local.yaml）
uv run ankiloom dict import-jsonl "./my_dict.jsonl" --dict-id "en_custom" --label "自制核心词典" --mount

# 3. 也可放进 ./MyDicts/en/ 或 ./MyDicts/ja/ 目录后一键扫描建库与挂载
uv run ankiloom setup "./MyDicts"
```

入库完成后，右栏「原词典排版（逃生舱）」会自动将 JSON 词条渲染为适配深/浅色主题的语义化词典排版（含词头、标签徽标、发音、按词性分组的释义与例句、`notes` 补充，以及底部默认折叠的「原始 JSON」查看块）。

---

## 5. 已知设计边界：释义级标签的取舍

AnkiLoom 的核心架构以 MDX 词典制卡为主链路，数据模型默认围绕词头与精简释义设计，**刻意不在 `senses[]` 中设立独立的释义级 `tags` 字段**，`tags` 仅作用于词头层面（如词频、`C2`、`GRE`、`JLPT-N1`、`常用` 等全词元信息）。

当你的原始第三方 JSON 词典包含**分散在单个释义上的标签**（如语域、学科、地区或褒贬：`[正式]`、`[俚语]`、`[医学]`、`[英]`、`[古]`）时，请注意：

- **请勿将释义级标签一股脑上提到顶层 `tags`**：否则会丢失标签与具体义项的对应关系，造成全词信息混乱。
- **推荐的无损转换写法**：直接将释义级标签作为前缀拼入对应 `senses[].definition`（或 `translation`）正文前（例如 `"[医学] inflammation of ..."` 或 `"【正式】短暂的"`），次要说明可归入 `notes`。这样既不丢信息、不张冠李戴，勾选义项制卡时还能自带语域提示。

---

## 6. LLM 第三方词典转换脚本提示词模板

将你的原始 JSON / CSV / XML 词典抽样 2~3 条贴在下面提示词末尾，发给任意 LLM（如 ChatGPT / Claude / Gemini）即可生成一次性本地转换脚本：

````text
请帮我写一个 Python 3 脚本，把我提供的原始词典文件转换为 AnkiLoom Standard JSONL v1（.jsonl）格式。

严格输出契约（每行必须是一个独立 JSON 对象，UTF-8 编码，禁止任何未声明的多余字段）：
{
  "headword": "必填，非空字符串，主词头",
  "lang": "必填，小写 ISO 639-1 语种代码，如 en 或 ja",
  "aliases": ["可选，字符串数组，放假名读音、词形变体或检索别名"],
  "pronunciations": [
    {
      "text": "必填，音标或声调文本",
      "region": "可选，如 UK / US / pitch / kana",
      "audio_path": "可选，相对 data/media 的本地路径或 https URL，没有则省略该键"
    }
  ],
  "senses": [
    {
      "pos": "可选，词性标签，如 n. / v. / 形動",
      "definition": "必填，非空释义正文（若有释义级语域/领域标签如 [医学]/[正式]，请前置拼入此处）",
      "translation": "可选，若是双解词典可放中文译文，否则省略",
      "examples": [
        {
          "text": "必填，例句原文",
          "translation": "可选，例句译文",
          "audio_path": "可选，没有则省略"
        }
      ]
    }
  ],
  "tags": ["可选，仅放词头级元信息标签数组，如词频、考试等级"],
  "notes": "可选，词源或用法补充字符串，默认空串"
}

转换要求：
1. 跳过 headword 为空或没有任何有效 senses（senses 必须至少 1 项）的记录，并统计跳过数。
2. 所有字符串去除首尾空白；不要输出值为 null 的多余字段；严禁输出上述 schema 之外的键。
3. 严格区分词头级与释义级标签：顶层 tags 仅保留全词元信息（如词频/考试等级）；原词典中属于单条释义的语域/领域/地区标签（如正式、俚语、医学、英式）请直接以 `[标签] ` 前缀拼入对应 `senses[].definition`，不要全部堆到顶层 `tags`。
4. 流式读写以支持大文件，使用 json.dumps(..., ensure_ascii=False) 按行写出。
5. 转换完成后我可以直接用 `uv run ankiloom inspect-dict output.jsonl` 验证合规性。

以下是我的原始词典格式样本（2-3 条）：
<在此粘贴你的原始数据样本>
````
