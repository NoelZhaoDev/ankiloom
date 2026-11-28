from __future__ import annotations

from dataclasses import dataclass, field

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.config import AnkiConfig

ANKILOOM_BASIC_MODEL = "AnkiLoom_Basic"
ANKILOOM_BASIC_MODEL_ID = 1719842601

ANKILOOM_BASIC_FIELDS: list[str] = [
    "Word",
    "IPA",
    "WordAudio",
    "POS",
    "Meaning",
    "Sentence",
    "SentenceTrans",
    "SentenceAudio",
    "Notes",
    "Extra",
    "ID",
]

ANKILOOM_BASIC_CSS = """
.card {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans", sans-serif;
  font-size: 17px;
  line-height: 1.6;
  color: #1c1917;
  background-color: #fafaf9;
  text-align: left;
  max-width: 640px;
  margin: 0 auto;
  padding: 24px 20px;
}
.nightMode .card, .card.nightMode {
  color: #e7e5e4;
  background-color: #1c1917;
}
.al-word {
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.02em;
  margin-bottom: 6px;
}
.al-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #57534e;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 14px;
  margin-bottom: 16px;
}
.nightMode .al-meta { color: #a8a29e; }
.al-divider {
  border: 0;
  border-top: 1px solid #e7e5e4;
  margin: 18px 0;
}
.nightMode .al-divider { border-top-color: #44403c; }
.al-pos {
  display: inline-block;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  font-weight: 600;
  color: #44403c;
  background: #f5f5f4;
  border: 1px solid #d6d3d1;
  border-radius: 999px;
  padding: 1px 9px;
  margin-bottom: 8px;
}
.nightMode .al-pos {
  color: #d6d3d1;
  background: #292524;
  border-color: #57534e;
}
.al-meaning {
  font-size: 18px;
  font-weight: 500;
  margin-bottom: 16px;
  white-space: pre-wrap;
}
.al-sentence-box {
  background: #ffffff;
  border: 1px solid #e7e5e4;
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.nightMode .al-sentence-box {
  background: #292524;
  border-color: #44403c;
}
.al-sentence { font-size: 16px; margin-bottom: 4px; }
.al-trans { font-size: 14px; color: #57534e; }
.nightMode .al-trans { color: #a8a29e; }
.al-notes {
  font-size: 14px;
  color: #78716c;
  border-left: 3px solid #d6d3d1;
  padding-left: 10px;
  margin-top: 12px;
  white-space: pre-wrap;
}
.nightMode .al-notes { color: #a8a29e; border-left-color: #57534e; }
.al-extra {
  font-size: 13px;
  color: #57534e;
  background: #f5f5f4;
  border: 1px dashed #d6d3d1;
  border-radius: 8px;
  padding: 10px 12px;
  margin-top: 10px;
  white-space: pre-wrap;
}
.nightMode .al-extra {
  color: #a8a29e;
  background: #292524;
  border-color: #57534e;
}
""".strip()

ANKILOOM_BASIC_TEMPLATES: list[dict[str, str]] = [
    {
        "Name": "Recognition",
        "Front": (
            '<div class="al-word">{{Word}}</div>\n'
            '<div class="al-meta">'
            "{{#IPA}}<span>{{IPA}}</span>{{/IPA}}"
            "{{#WordAudio}}<span>{{WordAudio}}</span>{{/WordAudio}}"
            "</div>"
        ),
        "Back": (
            "{{FrontSide}}\n"
            '<hr class="al-divider" />\n'
            '{{#POS}}<div class="al-pos">{{POS}}</div>{{/POS}}\n'
            '<div class="al-meaning">{{Meaning}}</div>\n'
            "{{#Sentence}}\n"
            '<div class="al-sentence-box">\n'
            '  <div class="al-sentence">{{Sentence}} {{SentenceAudio}}</div>\n'
            '  {{#SentenceTrans}}<div class="al-trans">{{SentenceTrans}}</div>{{/SentenceTrans}}\n'
            "</div>\n"
            "{{/Sentence}}\n"
            "{{#Notes}}\n"
            '<div class="al-notes">{{Notes}}</div>\n'
            "{{/Notes}}\n"
            "{{#Extra}}\n"
            '<div class="al-extra">{{Extra}}</div>\n'
            "{{/Extra}}"
        ),
    }
]


@dataclass
class ProvisionResult:
    created_decks: list[str] = field(default_factory=list)
    skipped_decks: list[str] = field(default_factory=list)
    created_models: list[str] = field(default_factory=list)
    skipped_models: list[str] = field(default_factory=list)


class AnkiProvisioner:
    """Zero-config idempotent Anki deck & AnkiLoom_Basic note-type initializer.

    Guarantee (AGENTS.md §4): if a deck or model already exists, strictly skip it
    and NEVER overwrite user-customized templates or CSS.
    """

    def __init__(self, config: AnkiConfig, client: AnkiConnectClient) -> None:
        self.config = config
        self.client = client

    async def ensure_ready(self, langs: list[str] | None = None) -> ProvisionResult:
        result = ProvisionResult()
        target_langs = list(langs) if langs else list(self.config.mappings.keys()) or ["en", "ja"]
        mappings = [self.config.mapping_for_lang(lang) for lang in target_langs]

        existing_decks = set(await self.client.deck_names())
        seen_decks: set[str] = set()
        for m in mappings:
            if m.deck in seen_decks:
                continue
            seen_decks.add(m.deck)
            if m.deck in existing_decks:
                result.skipped_decks.append(m.deck)
            else:
                await self.client.create_deck(m.deck)
                existing_decks.add(m.deck)
                result.created_decks.append(m.deck)

        existing_models = set(await self.client.model_names())
        seen_models: set[str] = set()
        for m in mappings:
            if m.note_type in seen_models:
                continue
            seen_models.add(m.note_type)
            if m.note_type in existing_models:
                result.skipped_models.append(m.note_type)
            elif m.note_type == ANKILOOM_BASIC_MODEL:
                await self.client.create_model(
                    model_name=ANKILOOM_BASIC_MODEL,
                    in_order_fields=ANKILOOM_BASIC_FIELDS,
                    css=ANKILOOM_BASIC_CSS,
                    card_templates=ANKILOOM_BASIC_TEMPLATES,
                )
                existing_models.add(m.note_type)
                result.created_models.append(m.note_type)
            else:
                # Non-built-in custom note type: preserve fields defined in mapping if missing
                custom_fields = list(m.fields.keys()) or ANKILOOM_BASIC_FIELDS
                await self.client.create_model(
                    model_name=m.note_type,
                    in_order_fields=custom_fields,
                    css=ANKILOOM_BASIC_CSS,
                    card_templates=ANKILOOM_BASIC_TEMPLATES,
                )
                existing_models.add(m.note_type)
                result.created_models.append(m.note_type)

        return result
