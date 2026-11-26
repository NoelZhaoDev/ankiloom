from __future__ import annotations

from bs4 import BeautifulSoup, Tag

from ankiloom.config import DictionarySourceConfig
from ankiloom.dict_engine.raw_index import normalize_media_path
from ankiloom.dict_engine.tier_l1 import ParsedDictEntry
from ankiloom.models import (
    ExampleCandidate,
    ParserTier,
    PronunciationCandidate,
    RawHtmlRef,
)


def sound_href_to_mdd_uri(dict_id: str, href: str | None) -> str | None:
    if not href:
        return None
    cleaned = href.strip()
    if cleaned.lower().startswith("sound://"):
        rel = normalize_media_path(cleaned[len("sound://") :])
        if rel:
            return f"mdd://{dict_id}/{rel}"
    if cleaned.lower().startswith("mdd://"):
        return cleaned
    return None


def _extract_audio_from_node(dict_id: str, node: Tag, selector: str | None) -> str | None:
    if not selector:
        return None
    el = node.select_one(selector)
    if el is None:
        return None
    href = el.get("href") or el.get("src") or el.get("data-sound")
    if isinstance(href, list):
        href = href[0] if href else None
    return sound_href_to_mdd_uri(dict_id, str(href) if href else None)


class L2CssParser:
    """L2 YAML-driven CSS selector parser for mainstream commercial MDX dictionaries."""

    def parse(
        self, source: DictionarySourceConfig, resolved_key: str, raw_html: str
    ) -> ParsedDictEntry:
        soup = BeautifulSoup(raw_html, "lxml")
        sel = source.selectors

        pronunciations: list[PronunciationCandidate] = []
        definitions: list[str] = []
        examples: list[ExampleCandidate] = []

        # 1. Pronunciations (IPA + word audio)
        ipa_nodes = soup.select(sel["ipa"]) if sel.get("ipa") else []
        word_audio_nodes = soup.select(sel["word_audio"]) if sel.get("word_audio") else []
        word_audio_uris: list[str] = []
        for a_node in word_audio_nodes:
            href = a_node.get("href") or a_node.get("src")
            uri = sound_href_to_mdd_uri(source.id, str(href) if href else None)
            if uri and uri not in word_audio_uris:
                word_audio_uris.append(uri)

        if ipa_nodes:
            for idx, node in enumerate(ipa_nodes):
                val = " ".join(node.get_text(" ", strip=True).split())
                if not val:
                    continue
                audio_uri = (
                    word_audio_uris[idx]
                    if idx < len(word_audio_uris)
                    else (word_audio_uris[0] if word_audio_uris else None)
                )
                pronunciations.append(
                    PronunciationCandidate(
                        system="ipa",
                        variant=None,
                        value=val,
                        audio_uri=audio_uri,
                        source=source.id,
                    )
                )
        elif word_audio_uris:
            for uri in word_audio_uris:
                pronunciations.append(
                    PronunciationCandidate(
                        system="ipa",
                        variant=None,
                        value="",
                        audio_uri=uri,
                        source=source.id,
                    )
                )

        # 2. Senses -> definitions & examples
        sense_blocks = soup.select(sel["sense_block"]) if sel.get("sense_block") else [soup]
        def_sel = sel.get("definition")
        ex_block_sel = sel.get("example_block")
        ex_text_sel = sel.get("example_text")
        ex_trans_sel = sel.get("example_translation")
        ex_audio_sel = sel.get("example_audio")

        ex_counter = 1
        seen_example_texts: set[str] = set()

        for block in sense_blocks:
            if def_sel:
                for d_node in block.select(def_sel):
                    d_text = " ".join(d_node.get_text(" ", strip=True).split())
                    if d_text and d_text not in definitions:
                        definitions.append(d_text)

            if ex_block_sel:
                for ex_node in block.select(ex_block_sel):
                    ex_audio = _extract_audio_from_node(source.id, ex_node, ex_audio_sel)

                    trans_text: str | None = None
                    if ex_trans_sel:
                        t_node = ex_node.select_one(ex_trans_sel)
                        if t_node is not None:
                            trans_text = " ".join(t_node.get_text(" ", strip=True).split()) or None

                    if ex_text_sel:
                        txt_node = ex_node.select_one(ex_text_sel)
                        ex_text = (
                            " ".join(txt_node.get_text(" ", strip=True).split())
                            if txt_node is not None
                            else ""
                        )
                    else:
                        # Clone via BeautifulSoup to exclude speaker/translation children cleanly
                        clone = BeautifulSoup(str(ex_node), "lxml")
                        if ex_audio_sel:
                            for rem in clone.select(ex_audio_sel):
                                rem.decompose()
                        if ex_trans_sel:
                            for rem in clone.select(ex_trans_sel):
                                rem.decompose()
                        ex_text = " ".join(clone.get_text(" ", strip=True).split())

                    if ex_text and ex_text not in seen_example_texts:
                        seen_example_texts.add(ex_text)
                        examples.append(
                            ExampleCandidate(
                                id=f"{source.id}_ex_{ex_counter}",
                                text=ex_text,
                                translation=trans_text,
                                audio_uri=ex_audio,
                                source=source.id,
                            )
                        )
                        ex_counter += 1

        return ParsedDictEntry(
            dict_id=source.id,
            tier=ParserTier.L2_CSS,
            resolved_key=resolved_key,
            pronunciations=pronunciations,
            definitions=definitions,
            examples=examples,
            raw_html_ref=RawHtmlRef(dict_id=source.id, entry_key=resolved_key),
        )
