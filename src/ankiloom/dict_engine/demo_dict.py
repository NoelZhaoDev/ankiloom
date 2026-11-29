from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.models import utc_now_iso


@dataclass(frozen=True)
class DemoDictSpec:
    id: str
    lang: str
    label: str
    sqlite_path: Path
    entry_count: int
    sample_words: tuple[str, ...]


# 100% original, copyright-free sample entries for zero-dictionary onboarding (`ankiloom setup --demo`).
DEMO_EN_ENTRIES: tuple[dict[str, Any], ...] = (
    {
        "word": "ephemeral",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ɪˈfem.ər.əl/", "tags": ["uk"]},
            {"ipa": "/ɪˈfem.ɚ.əl/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "短暂的；转瞬即逝的",
                "glosses": ["lasting for only a very short time"],
                "examples": [
                    {
                        "text": "Autumn foliage is breathtaking, yet painfully ephemeral.",
                        "translation": "秋日的红叶美得令人屏息，却又转瞬即逝。",
                    },
                    {
                        "text": "Social media trends are often ephemeral, fading within days.",
                        "translation": "社交媒体上的潮流往往十分短暂，几天内就会消退。",
                    },
                ],
            },
            {
                "pos": "n.",
                "translation": "短暂存在的事物；短生植物",
                "glosses": ["something that exists or is used for only a short period"],
                "examples": [
                    {
                        "text": "Desert ephemerals bloom quickly after a rare spring rain.",
                        "translation": "沙漠中的短生植物在一场罕见的春雨后会迅速绽放。",
                    }
                ],
            },
        ],
    },
    {
        "word": "serendipity",
        "pos": "n.",
        "sounds": [
            {"ipa": "/ˌser.ənˈdɪp.ə.ti/", "tags": ["uk"]},
            {"ipa": "/ˌser.ənˈdɪp.ə.t̬i/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "n.",
                "translation": "机缘巧合；意外发现美好事物的运气",
                "glosses": ["the chance occurrence of finding valuable or pleasant things unexpectedly"],
                "examples": [
                    {
                        "text": "Finding that quiet bookshop down a side alley felt like pure serendipity.",
                        "translation": "在小巷深处偶遇那家安静的书店，感觉纯粹是机缘巧合。",
                    },
                    {
                        "text": "Many scientific breakthroughs owe at least a small debt to serendipity.",
                        "translation": "许多科学突破多少都要归功于意外的机缘巧合。",
                    },
                ],
            }
        ],
    },
    {
        "word": "ubiquitous",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/juːˈbɪk.wɪ.təs/", "tags": ["uk"]},
            {"ipa": "/juːˈbɪk.wə.t̬əs/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "无处不在的；随处可见的",
                "glosses": ["seeming to be everywhere at the same time"],
                "examples": [
                    {
                        "text": "QR codes have become ubiquitous in cafés and transit stations.",
                        "translation": "二维码在咖啡馆和交通枢纽里已经随处可见。",
                    },
                    {
                        "text": "Smartphone cameras are now so ubiquitous that every moment can be recorded.",
                        "translation": "智能手机摄像头如今无处不在，每个瞬间都能被记录下来。",
                    },
                ],
            }
        ],
    },
    {
        "word": "resilient",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/rɪˈzɪl.jənt/", "tags": ["uk"]},
            {"ipa": "/rɪˈzɪl.jənt/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "有韧性的；能迅速恢复的",
                "glosses": ["able to recover quickly from difficult conditions or setbacks"],
                "examples": [
                    {
                        "text": "Local communities proved remarkably resilient after the winter storm.",
                        "translation": "冬季风暴过后，当地社区展现出了惊人的韧性。",
                    },
                    {
                        "text": "A resilient workflow degrades gracefully instead of crashing outright.",
                        "translation": "有韧性的工作流会优雅降级，而不是直接崩溃。",
                    },
                ],
            }
        ],
    },
    {
        "word": "pragmatic",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/præɡˈmæt.ɪk/", "tags": ["uk"]},
            {"ipa": "/præɡˈmæt̬.ɪk/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "务实的；注重实效的",
                "glosses": ["dealing with problems sensibly and realistically rather than theoretically"],
                "examples": [
                    {
                        "text": "She took a pragmatic approach, shipping a simple version before adding extras.",
                        "translation": "她采取了务实的做法，先发布精简版再逐步添加扩展功能。",
                    },
                    {
                        "text": "We need a pragmatic compromise that both teams can maintain long term.",
                        "translation": "我们需要一个双方团队都能长期维护的务实折中方案。",
                    },
                ],
            }
        ],
    },
    {
        "word": "meticulous",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/məˈtɪk.jʊ.ləs/", "tags": ["uk"]},
            {"ipa": "/məˈtɪk.jə.ləs/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "一丝不苟的；细致入微的",
                "glosses": ["showing great attention to detail; very careful and thorough"],
                "examples": [
                    {
                        "text": "He kept meticulous notes on every experiment he ran that summer.",
                        "translation": "那个夏天，他对所做的每一次实验都做了细致入微的记录。",
                    },
                    {
                        "text": "Restoring the antique clock required hours of meticulous work.",
                        "translation": "修复这座古董钟需要数小时一丝不苟的精细工作。",
                    },
                ],
            }
        ],
    },
    {
        "word": "eloquent",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ˈel.ə.kwənt/", "tags": ["uk"]},
            {"ipa": "/ˈel.ə.kwənt/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "雄辩的；富有表现力的",
                "glosses": ["fluent, persuasive, and expressive in speaking or writing"],
                "examples": [
                    {
                        "text": "Her eloquent closing remarks won over even the most skeptical listeners.",
                        "translation": "她富有感染力的总结发言连最持怀疑态度的听众都折服了。",
                    },
                    {
                        "text": "Sometimes a quiet pause is more eloquent than a lengthy explanation.",
                        "translation": "有时候，片刻的沉默比冗长的解释更有表现力。",
                    },
                ],
            }
        ],
    },
    {
        "word": "nuance",
        "pos": "n.",
        "sounds": [
            {"ipa": "/ˈnjuː.ɑːns/", "tags": ["uk"]},
            {"ipa": "/ˈnuː.ɑːns/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "n.",
                "translation": "细微差别；微妙之处",
                "glosses": ["a subtle difference in meaning, expression, or tone"],
                "examples": [
                    {
                        "text": "Reading real context sentences helps learners grasp each word's nuance.",
                        "translation": "阅读真实语境例句能帮助学习者体会每个词的细微差别。",
                    },
                    {
                        "text": "A literal translation often misses the cultural nuance of an idiom.",
                        "translation": "直译往往会丢失习语背后的文化微妙之处。",
                    },
                ],
            }
        ],
    },
    {
        "word": "candid",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ˈkæn.dɪd/", "tags": ["uk"]},
            {"ipa": "/ˈkæn.dɪd/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "坦诚的；直言不讳的",
                "glosses": ["truthful and straightforward; frank"],
                "examples": [
                    {
                        "text": "Thank you for your candid feedback on the onboarding documentation.",
                        "translation": "非常感谢你对上手文档提出的坦诚反馈。",
                    },
                    {
                        "text": "In a candid interview, the founder admitted the first prototype failed.",
                        "translation": "在一次坦诚的采访中，创始人承认第一个原型失败了。",
                    },
                ],
            }
        ],
    },
    {
        "word": "alleviate",
        "pos": "v.",
        "sounds": [
            {"ipa": "/əˈliː.vi.eɪt/", "tags": ["uk"]},
            {"ipa": "/əˈliː.vi.eɪt/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "v.",
                "translation": "缓解；减轻",
                "glosses": ["to make suffering, pain, or a problem less severe"],
                "examples": [
                    {
                        "text": "Keyboard shortcuts significantly alleviate the tedium of reviewing dozens of cards.",
                        "translation": "键盘快捷键能大幅缓解审阅几十张卡片时的枯燥感。",
                    },
                    {
                        "text": "A short walk outdoors can help alleviate afternoon fatigue.",
                        "translation": "到户外短暂散步有助于缓解午后的疲惫。",
                    },
                ],
            }
        ],
    },
    {
        "word": "ambiguous",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/æmˈbɪɡ.ju.əs/", "tags": ["uk"]},
            {"ipa": "/æmˈbɪɡ.ju.əs/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "模棱两可的；有歧义的",
                "glosses": ["open to more than one interpretation; not having one obvious meaning"],
                "examples": [
                    {
                        "text": "The command description was ambiguous about when the flag should be used.",
                        "translation": "这条命令的说明对于何时该使用该参数写得有些模棱两可。",
                    },
                    {
                        "text": "The film ends on an intentionally ambiguous note that sparks debate.",
                        "translation": "电影以刻意留白的开放式结局收尾，引发了热烈讨论。",
                    },
                ],
            }
        ],
    },
    {
        "word": "catalyst",
        "pos": "n.",
        "sounds": [
            {"ipa": "/ˈkæt.əl.ɪst/", "tags": ["uk"]},
            {"ipa": "/ˈkæt̬.əl.ɪst/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "n.",
                "translation": "催化剂；促成变革的因素",
                "glosses": ["a person or event that quickly causes significant change or action"],
                "examples": [
                    {
                        "text": "Reading a single novel in the original language was the catalyst for her daily study habit.",
                        "translation": "读完第一本原版小说成了她养成每日学习习惯的催化剂。",
                    },
                    {
                        "text": "Clear user feedback often acts as a catalyst for cleaner design.",
                        "translation": "清晰的用户反馈往往能成为推动设计更简洁的催化剂。",
                    },
                ],
            }
        ],
    },
    {
        "word": "empirical",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ɪmˈpɪr.ɪ.kəl/", "tags": ["uk"]},
            {"ipa": "/ɪmˈpɪr.ɪ.kəl/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "基于实证的；经验性的",
                "glosses": ["based on observation or verifiable experiment rather than theory alone"],
                "examples": [
                    {
                        "text": "Spaced repetition is backed by decades of empirical memory research.",
                        "translation": "间隔重复法有着数十年记忆实证研究作为支撑。",
                    }
                ],
            }
        ],
    },
    {
        "word": "inevitable",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ɪˈnev.ɪ.tə.bəl/", "tags": ["uk"]},
            {"ipa": "/ɪnˈev.ə.t̬ə.bəl/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "不可避免的；必然发生的",
                "glosses": ["certain to happen and unable to be avoided or prevented"],
                "examples": [
                    {
                        "text": "Forgetting new vocabulary without review is almost inevitable.",
                        "translation": "不复习就遗忘新词汇几乎是不可避免的。",
                    }
                ],
            }
        ],
    },
    {
        "word": "versatile",
        "pos": "adj.",
        "sounds": [
            {"ipa": "/ˈvɜː.sə.taɪl/", "tags": ["uk"]},
            {"ipa": "/ˈvɝː.sə.t̬əl/", "tags": ["us"]},
        ],
        "senses": [
            {
                "pos": "adj.",
                "translation": "多才多艺的；多用途的",
                "glosses": ["able to adapt to many different functions, tasks, or situations"],
                "examples": [
                    {
                        "text": "A versatile flashcard template works well for both single words and phrases.",
                        "translation": "一套多用途的闪卡模板既适合单词，也适合短语学习。",
                    }
                ],
            }
        ],
    },
)


DEMO_JA_ENTRIES: tuple[dict[str, Any], ...] = (
    {
        "word": "刹那",
        "pos": "名",
        "sounds": [{"ipa": "せつな [1]"}],
        "senses": [
            {
                "pos": "名",
                "translation": "刹那；极短的一瞬间",
                "glosses": ["きわめて短い時間；瞬間"],
                "examples": [
                    {
                        "text": "夕日が沈む刹那、空が深い茜色に染まった。",
                        "translation": "夕阳沉落的那一刹那，天空染上了深邃的茜红色。",
                    },
                    {
                        "text": "迷った刹那に、電車のドアが閉まってしまった。",
                        "translation": "就在犹豫的那一瞬间，电车车门关上了。",
                    },
                ],
            }
        ],
    },
    {
        "word": "曖昧",
        "pos": "名・形動",
        "sounds": [{"ipa": "あいまい [0]"}],
        "senses": [
            {
                "pos": "形動",
                "translation": "含糊的；模棱两可的",
                "glosses": ["はっきりしないさま；どちらともとれるさま"],
                "examples": [
                    {
                        "text": "曖昧な返事ではなく、はっきり意見を聞かせてほしい。",
                        "translation": "希望你能明确说出意见，而不是含糊地敷衍。",
                    },
                    {
                        "text": "記憶が曖昧になってしまったので、ノートを確認した。",
                        "translation": "记忆变得模糊了，所以我翻看了一下笔记。",
                    },
                ],
            }
        ],
    },
    {
        "word": "木漏れ日",
        "pos": "名",
        "sounds": [{"ipa": "こもれび [0]"}],
        "senses": [
            {
                "pos": "名",
                "translation": "透过树叶缝隙洒下的阳光",
                "glosses": ["樹木の葉の間から漏れて差し込む日光"],
                "examples": [
                    {
                        "text": "静かな公園で、木漏れ日を浴びながら本を読んだ。",
                        "translation": "在安静的公园里，沐浴着透过树叶洒下的阳光读书。",
                    }
                ],
            }
        ],
    },
    {
        "word": "余韻",
        "pos": "名",
        "sounds": [{"ipa": "よいん [0]"}],
        "senses": [
            {
                "pos": "名",
                "translation": "余韵；回味",
                "glosses": ["鐘の音などが鳴り終わったあとに残る響き；心に長く残る趣"],
                "examples": [
                    {
                        "text": "映画を見終えたあとも、深い余韻が心に残った。",
                        "translation": "看完电影后，心头依然留有深深的余韵。",
                    }
                ],
            }
        ],
    },
    {
        "word": "繊細",
        "pos": "名・形動",
        "sounds": [{"ipa": "せんさい [0]"}],
        "senses": [
            {
                "pos": "形動",
                "translation": "细腻的；纤细精致的",
                "glosses": ["細やかで美しいさま；感情が細やかに動くさま"],
                "examples": [
                    {
                        "text": "この作家は人物の心理を繊細に描くことで知られている。",
                        "translation": "这位作家以细腻刻画人物心理而闻名。",
                    }
                ],
            }
        ],
    },
    {
        "word": "斬新",
        "pos": "名・形動",
        "sounds": [{"ipa": "ざんしん [0]"}],
        "senses": [
            {
                "pos": "形動",
                "translation": "新颖的；独辟蹊径的",
                "glosses": ["これまでにないほど新しく工夫に富んでいるさま"],
                "examples": [
                    {
                        "text": "その展示は斬新な発想で多くの来場者を驚かせた。",
                        "translation": "那场展览以新颖的构思令众多参观者惊叹不已。",
                    }
                ],
            }
        ],
    },
    {
        "word": "本質",
        "pos": "名",
        "sounds": [{"ipa": "ほんしつ [0]"}],
        "senses": [
            {
                "pos": "名",
                "translation": "本质；核心要义",
                "glosses": ["そのものを成り立たせている最も大切な性質"],
                "examples": [
                    {
                        "text": "表面的な現象だけでなく、問題の本質を見極めたい。",
                        "translation": "不只看表面现象，更想看清问题的本质。",
                    }
                ],
            }
        ],
    },
    {
        "word": "調和",
        "pos": "名・自サ",
        "sounds": [{"ipa": "ちょうわ [0]"}],
        "senses": [
            {
                "pos": "名・自サ",
                "translation": "调和；和谐统一",
                "glosses": ["全体がよく釣り合って整っていること"],
                "examples": [
                    {
                        "text": "古い町並みと新しい建築が見事に調和している。",
                        "translation": "古老的街景与新建筑达到了绝妙的和谐统一。",
                    }
                ],
            }
        ],
    },
)


def _write_entries_to_l1_sqlite(
    entries: tuple[dict[str, Any], ...],
    out_sqlite: Path,
    *,
    dict_title: str,
) -> int:
    out_sqlite.parent.mkdir(parents=True, exist_ok=True)
    if out_sqlite.exists():
        out_sqlite.unlink()

    rows: list[tuple[str, str, str]] = []
    for item in entries:
        key = str(item.get("word") or "").strip()
        if not key:
            continue
        payload = json.dumps(item, ensure_ascii=False)
        rows.append((key, key.lower(), payload))

    with open_sqlite_sync(out_sqlite, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        conn.executemany(
            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
            rows,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [
                ("dict_title", dict_title),
                ("format", "L1_JSON"),
                ("entry_count", str(len(rows))),
                ("built_at", utc_now_iso()),
            ],
        )
        conn.commit()
    return len(rows)


def build_demo_dictionaries(dicts_out_dir: Path) -> list[DemoDictSpec]:
    """Build built-in copyright-free EN & JA L1 demo dictionaries for zero-dict onboarding."""
    dicts_out_dir.mkdir(parents=True, exist_ok=True)

    en_path = dicts_out_dir / "demo_en.sqlite"
    en_count = _write_entries_to_l1_sqlite(
        DEMO_EN_ENTRIES,
        en_path,
        dict_title="AnkiLoom 示例词典 (EN)",
    )

    ja_path = dicts_out_dir / "demo_ja.sqlite"
    ja_count = _write_entries_to_l1_sqlite(
        DEMO_JA_ENTRIES,
        ja_path,
        dict_title="AnkiLoom 示例词典 (JA)",
    )

    return [
        DemoDictSpec(
            id="demo_en",
            lang="en",
            label="AnkiLoom 示例词典 (EN)",
            sqlite_path=en_path,
            entry_count=en_count,
            sample_words=tuple(str(item["word"]) for item in DEMO_EN_ENTRIES),
        ),
        DemoDictSpec(
            id="demo_ja",
            lang="ja",
            label="AnkiLoom 示例词典 (JA)",
            sqlite_path=ja_path,
            entry_count=ja_count,
            sample_words=tuple(str(item["word"]) for item in DEMO_JA_ENTRIES),
        ),
    ]
