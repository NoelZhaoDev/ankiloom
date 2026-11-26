from __future__ import annotations

import re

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

_VARIANT_UK_RE = re.compile(r"(?:^|[/_.-])(bre|gb|uk)(?:[/_.-]|$)", re.IGNORECASE)
_VARIANT_US_RE = re.compile(r"(?:^|[/_.-])(ame|us)(?:[/_.-]|$)", re.IGNORECASE)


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


def _infer_variant(uri: str | None) -> str | None:
    if not uri:
        return None
    if _VARIANT_UK_RE.search(uri):
        return "uk"
    if _VARIANT_US_RE.search(uri):
        return "us"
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


def _clean_text(node: Tag, *, exclude_selectors: list[str] | None = None) -> str:
    """Extract clean text without inserting artificial spaces inside inline tags (e.g. <i>ə</i>)."""
    if exclude_selectors:
        clone = BeautifulSoup(str(node), "lxml")
        for sel in exclude_selectors:
            if sel:
                for rem in clone.select(sel):
                    rem.decompose()
        raw = clone.get_text("", strip=False)
    else:
        raw = node.get_text("", strip=False)
    return " ".join(raw.replace("\xa0", " ").split())


def _extract_pronunciations_from_scope(
    dict_id: str,
    scope: Tag,
    ipa_sel: str | None,
    word_audio_sel: str | None,
) -> list[PronunciationCandidate]:
    ipa_values: list[str] = []
    if ipa_sel:
        for node in scope.select(ipa_sel):
            val = _clean_text(node)
            if val and val not in ipa_values:
                ipa_values.append(val)

    word_audio_uris: list[str] = []
    if word_audio_sel:
        for a_node in scope.select(word_audio_sel):
            href = a_node.get("href") or a_node.get("src")
            uri = sound_href_to_mdd_uri(dict_id, str(href) if href else None)
            if uri and uri not in word_audio_uris:
                word_audio_uris.append(uri)

    out: list[PronunciationCandidate] = []
    if word_audio_uris:
        default_ipa = ipa_values[0] if ipa_values else ""
        for uri in word_audio_uris:
            out.append(
                PronunciationCandidate(
                    system="ipa",
                    variant=_infer_variant(uri),
                    value=default_ipa,
                    audio_uri=uri,
                    source=dict_id,
                )
            )
        for extra_ipa in ipa_values[1:]:
            out.append(
                PronunciationCandidate(
                    system="ipa",
                    variant=None,
                    value=extra_ipa,
                    audio_uri=None,
                    source=dict_id,
                )
            )
    else:
        for ipa_val in ipa_values:
            out.append(
                PronunciationCandidate(
                    system="ipa",
                    variant=None,
                    value=ipa_val,
                    audio_uri=None,
                    source=dict_id,
                )
            )
    return out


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

        # 1. Pronunciations (scoped per entry_head when configured so homographs pair cleanly)
        head_scopes = soup.select(sel["entry_head"]) if sel.get("entry_head") else [soup]
        seen_pron_keys: set[tuple[str, str | None]] = set()
        for scope in head_scopes:
            for cand in _extract_pronunciations_from_scope(
                source.id, scope, sel.get("ipa"), sel.get("word_audio")
            ):
                key = (cand.value, cand.audio_uri)
                if key not in seen_pron_keys:
                    seen_pron_keys.add(key)
                    pronunciations.append(cand)

        # 2. Senses -> definitions (with optional bilingual translation) & examples
        sense_blocks = soup.select(sel["sense_block"]) if sel.get("sense_block") else [soup]
        def_sel = sel.get("definition")
        def_trans_sel = sel.get("definition_translation")
        ex_block_sel = sel.get("example_block")
        ex_text_sel = sel.get("example_text")
        ex_trans_sel = sel.get("example_translation")
        ex_audio_sel = sel.get("example_audio")

        ex_counter = 1
        seen_example_texts: set[str] = set()

        for block in sense_blocks:
            if def_sel:
                def_nodes = block.select(def_sel)
                trans_nodes = block.select(def_trans_sel) if def_trans_sel else []
                for idx, d_node in enumerate(def_nodes):
                    d_text = _clean_text(d_node)
                    t_text = _clean_text(trans_nodes[idx]) if idx < len(trans_nodes) else ""
                    if d_text and t_text:
                        combined_def = f"{t_text} — {d_text}"
                    else:
                        combined_def = t_text or d_text
                    if combined_def and combined_def not in definitions:
                        definitions.append(combined_def)
            elif def_trans_sel:
                for t_node in block.select(def_trans_sel):
                    t_text = _clean_text(t_node)
                    if t_text and t_text not in definitions:
                        definitions.append(t_text)

            if ex_block_sel:
                for ex_node in block.select(ex_block_sel):
                    ex_audio = _extract_audio_from_node(source.id, ex_node, ex_audio_sel)

                    trans_text: str | None = None
                    if ex_trans_sel:
                        t_node = ex_node.select_one(ex_trans_sel)
                        if t_node is not None:
                            trans_text = _clean_text(t_node) or None

                    if ex_text_sel:
                        txt_node = ex_node.select_one(ex_text_sel)
                        ex_text = (
                            _clean_text(
                                txt_node,
                                exclude_selectors=[ex_audio_sel] if ex_audio_sel else None,
                            )
                            if txt_node is not None
                            else ""
                        )
                    else:
                        excludes = [s for s in (ex_audio_sel, ex_trans_sel) if s]
                        ex_text = _clean_text(ex_node, exclude_selectors=excludes)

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
