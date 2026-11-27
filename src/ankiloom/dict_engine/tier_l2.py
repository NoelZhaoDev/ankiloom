from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from ankiloom.config import DictionarySourceConfig, FieldTransformConfig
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


def _apply_transform_text(value: str, transform: FieldTransformConfig | None) -> str:
    """Apply declarative YAML regex_rules sequentially to extracted plain text."""
    text = value.strip()
    if not text or transform is None or not transform.regex_rules:
        return text
    for rule in transform.regex_rules:
        text = re.sub(rule.pattern, rule.replace, text)
    return " ".join(text.replace("\xa0", " ").split())


def _extract_pronunciations_from_scope(
    dict_id: str,
    scope: Tag,
    ipa_sel: str | None,
    word_audio_sel: str | None,
    *,
    ipa_transform: FieldTransformConfig | None = None,
    inherited_ipa: str = "",
) -> tuple[list[PronunciationCandidate], str]:
    raw_ipa_values: list[str] = []
    if ipa_sel:
        for node in scope.select(ipa_sel):
            val = _clean_text(node)
            if val and val not in raw_ipa_values:
                raw_ipa_values.append(val)

    ipa_values: list[str] = []
    if raw_ipa_values:
        if ipa_transform is not None and ipa_transform.multi_match == "join":
            joined = ipa_transform.join_with.join(raw_ipa_values)
            transformed = _apply_transform_text(joined, ipa_transform)
            if transformed:
                ipa_values.append(transformed)
        else:
            for val in raw_ipa_values:
                transformed = _apply_transform_text(val, ipa_transform)
                if transformed and transformed not in ipa_values:
                    ipa_values.append(transformed)

    word_audio_uris: list[str] = []
    if word_audio_sel:
        for a_node in scope.select(word_audio_sel):
            href = a_node.get("href") or a_node.get("src")
            uri = sound_href_to_mdd_uri(dict_id, str(href) if href else None)
            if uri and uri not in word_audio_uris:
                word_audio_uris.append(uri)

    latest_ipa = ipa_values[0] if ipa_values else inherited_ipa
    out: list[PronunciationCandidate] = []

    if word_audio_uris:
        if ipa_values:
            if len(ipa_values) == len(word_audio_uris):
                # 1-to-1 positional pairing when a scope holds distinct IPAs per accent/audio
                for ipa_val, uri in zip(ipa_values, word_audio_uris, strict=True):
                    out.append(
                        PronunciationCandidate(
                            system="ipa",
                            variant=_infer_variant(uri),
                            value=ipa_val,
                            audio_uri=uri,
                            source=dict_id,
                        )
                    )
            else:
                default_ipa = ipa_values[0]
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
            fallback_ipa = (
                inherited_ipa
                if (ipa_transform is not None and ipa_transform.inherit_previous)
                else ""
            )
            for uri in word_audio_uris:
                out.append(
                    PronunciationCandidate(
                        system="ipa",
                        variant=_infer_variant(uri),
                        value=fallback_ipa,
                        audio_uri=uri,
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
    return out, latest_ipa


class L2CssParser:
    """L2 YAML-driven CSS selector parser with generic declarative field_transforms."""

    def parse(
        self, source: DictionarySourceConfig, resolved_key: str, raw_html: str
    ) -> ParsedDictEntry:
        soup = BeautifulSoup(raw_html, "lxml")
        sel = source.selectors
        transforms = source.field_transforms

        ipa_transform = transforms.get("ipa")
        def_transform = transforms.get("definition")
        ex_text_transform = transforms.get("example_text")
        ex_trans_transform = transforms.get("example_translation")

        pronunciations: list[PronunciationCandidate] = []
        definitions: list[str] = []
        examples: list[ExampleCandidate] = []

        # 1. Pronunciations (scoped per entry_head when configured so homographs pair cleanly)
        head_scopes = soup.select(sel["entry_head"]) if sel.get("entry_head") else [soup]
        seen_pron_keys: set[tuple[str, str | None]] = set()
        last_valid_ipa = ""
        for scope in head_scopes:
            cands, last_valid_ipa = _extract_pronunciations_from_scope(
                source.id,
                scope,
                sel.get("ipa"),
                sel.get("word_audio"),
                ipa_transform=ipa_transform,
                inherited_ipa=last_valid_ipa,
            )
            for cand in cands:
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
                if def_transform is not None and def_transform.multi_match == "join" and def_nodes:
                    d_joined = def_transform.join_with.join(
                        t for n in def_nodes if (t := _clean_text(n))
                    )
                    t_joined = def_transform.join_with.join(
                        t for n in trans_nodes if (t := _clean_text(n))
                    )
                    d_text = _apply_transform_text(d_joined, def_transform)
                    t_text = _apply_transform_text(t_joined, def_transform) if t_joined else ""
                    combined = f"{t_text} — {d_text}" if (d_text and t_text) else (t_text or d_text)
                    if combined and combined not in definitions:
                        definitions.append(combined)
                else:
                    for idx, d_node in enumerate(def_nodes):
                        d_text = _apply_transform_text(_clean_text(d_node), def_transform)
                        t_text = (
                            _apply_transform_text(_clean_text(trans_nodes[idx]), def_transform)
                            if idx < len(trans_nodes)
                            else ""
                        )
                        if d_text and t_text:
                            combined_def = f"{t_text} — {d_text}"
                        else:
                            combined_def = t_text or d_text
                        if combined_def and combined_def not in definitions:
                            definitions.append(combined_def)
            elif def_trans_sel:
                for t_node in block.select(def_trans_sel):
                    t_text = _apply_transform_text(_clean_text(t_node), def_transform)
                    if t_text and t_text not in definitions:
                        definitions.append(t_text)

            if ex_block_sel:
                for ex_node in block.select(ex_block_sel):
                    ex_audio = _extract_audio_from_node(source.id, ex_node, ex_audio_sel)

                    trans_text: str | None = None
                    if ex_trans_sel:
                        t_node = ex_node.select_one(ex_trans_sel)
                        if t_node is not None:
                            cleaned_t = _apply_transform_text(
                                _clean_text(t_node), ex_trans_transform
                            )
                            trans_text = cleaned_t or None

                    if ex_text_sel:
                        txt_node = ex_node.select_one(ex_text_sel)
                        raw_ex = (
                            _clean_text(
                                txt_node,
                                exclude_selectors=[ex_audio_sel] if ex_audio_sel else None,
                            )
                            if txt_node is not None
                            else ""
                        )
                        ex_text = _apply_transform_text(raw_ex, ex_text_transform)
                    else:
                        excludes = [s for s in (ex_audio_sel, ex_trans_sel) if s]
                        ex_text = _apply_transform_text(
                            _clean_text(ex_node, exclude_selectors=excludes),
                            ex_text_transform,
                        )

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
