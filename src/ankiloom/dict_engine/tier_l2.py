from __future__ import annotations

import re
from collections.abc import Iterable

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from ankiloom.config import DictionarySourceConfig, FieldTransformConfig
from ankiloom.dict_engine.raw_index import normalize_media_path
from ankiloom.dict_engine.tier_l1 import ParsedDictEntry
from ankiloom.models import (
    DefinitionCandidate,
    ExampleCandidate,
    ParserTier,
    PronunciationCandidate,
    RawHtmlRef,
)

_VARIANT_UK_RE = re.compile(r"(?:^|[/_.-])(bre|gb|uk)(?:[/_.-]|$)", re.IGNORECASE)
_VARIANT_US_RE = re.compile(r"(?:^|[/_.-])(ame|name|us)(?:[/_.-]|$)", re.IGNORECASE)
_ENTRY_SEP_RE = re.compile(r"""<hr\s+class=["']ankiloom-entry-sep["']\s*/?>""", re.IGNORECASE)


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


def _infer_variant_from_node(node: Tag, uri: str | None) -> str | None:
    """Infer uk/us accent from audio URI first, falling back to audio tag attributes/child img hints."""
    direct = _infer_variant(uri)
    if direct:
        return direct

    candidates: list[str] = []
    for attr in ("class", "title", "alt", "data-accent", "data-variant"):
        val = node.get(attr)
        if isinstance(val, list):
            candidates.extend(str(x) for x in val)
        elif val:
            candidates.append(str(val))
    for img in node.find_all("img"):
        for attr in ("src", "alt", "title", "class"):
            val = img.get(attr)
            if isinstance(val, list):
                candidates.extend(str(x) for x in val)
            elif val:
                candidates.append(str(val))
    node_txt = node.get_text(" ", strip=True)
    if node_txt:
        candidates.append(node_txt)

    for token in candidates:
        inferred = _infer_variant(token)
        if inferred:
            return inferred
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


def _clean_text_excluding_tags(node: Tag, excluded_ids: set[int]) -> str:
    """Extract clean text skipping descendant Tag instances in `excluded_ids` without mutating soup."""
    parts: list[str] = []

    def _walk(cur: Tag) -> None:
        for child in cur.children:
            if isinstance(child, Tag):
                if id(child) in excluded_ids:
                    continue
                _walk(child)
            elif isinstance(child, NavigableString) and not isinstance(child, Comment):
                parts.append(str(child))

    _walk(node)
    return " ".join("".join(parts).replace("\xa0", " ").split())


def _collect_excluded_ids(
    scope: Tag,
    *,
    base_nodes: Iterable[Tag] = (),
    exclude_selectors: list[str] | None = None,
) -> set[int]:
    excluded: set[int] = {id(n) for n in base_nodes}
    if exclude_selectors:
        for sel in exclude_selectors:
            if sel:
                for matched in scope.select(sel):
                    excluded.add(id(matched))
    return excluded


def _clean_text(
    node: Tag,
    *,
    exclude_selectors: list[str] | None = None,
    excluded_ids: set[int] | None = None,
) -> str:
    """Extract clean text without inserting artificial spaces inside inline tags (e.g. <i>ə</i>)."""
    if excluded_ids or exclude_selectors:
        all_excluded = set(excluded_ids or ())
        if exclude_selectors:
            for sel in exclude_selectors:
                if sel:
                    for rem in node.select(sel):
                        all_excluded.add(id(rem))
        return _clean_text_excluding_tags(node, all_excluded)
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


def _is_node_excluded(node: Tag, excluded_ids: set[int]) -> bool:
    if not excluded_ids:
        return False
    cur: Tag | None = node
    while cur is not None:
        if id(cur) in excluded_ids:
            return True
        parent = cur.parent
        cur = parent if isinstance(parent, Tag) else None
    return False


def _ancestors_within(node: Tag, stop_at: Tag) -> list[Tag]:
    chain: list[Tag] = []
    cur: Tag | None = node
    while cur is not None:
        chain.append(cur)
        if cur is stop_at:
            break
        parent = cur.parent
        cur = parent if isinstance(parent, Tag) else None
    return chain


def _extract_pronunciations_from_scope(
    dict_id: str,
    scope: Tag,
    ipa_sel: str | None,
    word_audio_sel: str | None,
    *,
    ipa_transform: FieldTransformConfig | None = None,
    word_audio_transform: FieldTransformConfig | None = None,
    inherited_ipa: str = "",
) -> tuple[list[PronunciationCandidate], str]:
    ipa_excluded_ids = _collect_excluded_ids(
        scope,
        exclude_selectors=ipa_transform.exclude_selectors if ipa_transform else None,
    )
    audio_excluded_ids = _collect_excluded_ids(
        scope,
        exclude_selectors=(
            word_audio_transform.exclude_selectors
            if word_audio_transform
            else (ipa_transform.exclude_selectors if ipa_transform else None)
        ),
    )

    ipa_node_entries: list[tuple[Tag, str]] = []
    raw_ipa_values: list[str] = []
    if ipa_sel:
        for node in scope.select(ipa_sel):
            if _is_node_excluded(node, ipa_excluded_ids):
                continue
            val = _clean_text(node, excluded_ids=ipa_excluded_ids)
            if val:
                if val not in raw_ipa_values:
                    raw_ipa_values.append(val)
                if ipa_transform is None or ipa_transform.multi_match != "join":
                    transformed = _apply_transform_text(val, ipa_transform)
                    if transformed:
                        ipa_node_entries.append((node, transformed))

    ipa_values: list[str] = []
    if raw_ipa_values:
        if ipa_transform is not None and ipa_transform.multi_match == "join":
            joined = ipa_transform.join_with.join(raw_ipa_values)
            transformed = _apply_transform_text(joined, ipa_transform)
            if transformed:
                ipa_values.append(transformed)
        else:
            for _, transformed in ipa_node_entries:
                if transformed not in ipa_values:
                    ipa_values.append(transformed)

    word_audio_nodes: list[tuple[Tag, str, str | None]] = []
    seen_audio_uris: set[str] = set()
    if word_audio_sel:
        for a_node in scope.select(word_audio_sel):
            if _is_node_excluded(a_node, audio_excluded_ids):
                continue
            href = a_node.get("href") or a_node.get("src")
            uri = sound_href_to_mdd_uri(dict_id, str(href) if href else None)
            if uri and uri not in seen_audio_uris:
                seen_audio_uris.add(uri)
                word_audio_nodes.append((a_node, uri, _infer_variant_from_node(a_node, uri)))

    latest_ipa = ipa_values[0] if ipa_values else inherited_ipa
    out: list[PronunciationCandidate] = []

    if word_audio_nodes:
        if ipa_values:
            # Generic DOM-structure aware pairing for `multi_match != "join"` when multiple IPAs exist:
            # 1) Direct parent/child containment (`<a><phon>...</phon></a>` or `<phon><a/></phon>`)
            # 2) Tightest shared ancestor inside `scope` (excluding `scope` itself) that holds one distinct IPA
            # This prevents deduplicating repeated IPAs (e.g. UK/US sharing an IPA in a verb table)
            # from breaking 1:1 pairing and dumping every audio onto ipa_values[0].
            dom_paired: list[tuple[str, str, str | None]] = []
            if (
                len(ipa_values) > 1
                and ipa_node_entries
                and (ipa_transform is None or ipa_transform.multi_match != "join")
            ):
                ipa_by_id = {id(n): val for n, val in ipa_node_entries}
                ipa_ancestors_map: dict[int, list[str]] = {}
                for i_node, i_val in ipa_node_entries:
                    for anc in _ancestors_within(i_node, scope):
                        if anc is scope:
                            continue
                        bucket = ipa_ancestors_map.setdefault(id(anc), [])
                        if i_val not in bucket:
                            bucket.append(i_val)

                matched_any = False
                for a_node, uri, variant in word_audio_nodes:
                    paired_val: str | None = None
                    # Pass 1a: audio node contains an IPA node
                    contained_vals: list[str] = []
                    for desc in a_node.descendants:
                        if isinstance(desc, Tag) and id(desc) in ipa_by_id:
                            v = ipa_by_id[id(desc)]
                            if v not in contained_vals:
                                contained_vals.append(v)
                    if len(contained_vals) == 1:
                        paired_val = contained_vals[0]
                    # Pass 1b: IPA node contains the audio node
                    if paired_val is None:
                        for anc in _ancestors_within(a_node, scope):
                            if id(anc) in ipa_by_id:
                                paired_val = ipa_by_id[id(anc)]
                                break
                    # Pass 2: nearest common ancestor strictly inside `scope` with a single distinct IPA
                    if paired_val is None:
                        for anc in _ancestors_within(a_node, scope):
                            if anc is scope:
                                break
                            vals = ipa_ancestors_map.get(id(anc))
                            if vals:
                                if len(vals) == 1:
                                    paired_val = vals[0]
                                break
                    if paired_val is not None:
                        matched_any = True
                    dom_paired.append((paired_val or "", uri, variant))

                if matched_any:
                    emitted_ipas: set[str] = set()
                    for paired_val, uri, variant in dom_paired:
                        resolved_val = paired_val or ipa_values[0]
                        emitted_ipas.add(resolved_val)
                        out.append(
                            PronunciationCandidate(
                                system="ipa",
                                variant=variant,
                                value=resolved_val,
                                audio_uri=uri,
                                source=dict_id,
                            )
                        )
                    for extra_ipa in ipa_values:
                        if extra_ipa not in emitted_ipas:
                            out.append(
                                PronunciationCandidate(
                                    system="ipa",
                                    variant=None,
                                    value=extra_ipa,
                                    audio_uri=None,
                                    source=dict_id,
                                )
                            )
                    return out, latest_ipa

            # Fallback positional pairing (uses pre-dedup raw IPA count first, then unique IPA count)
            if (
                ipa_node_entries
                and len(ipa_node_entries) == len(word_audio_nodes)
                and (ipa_transform is None or ipa_transform.multi_match != "join")
            ):
                for (_, ipa_val), (_, uri, variant) in zip(
                    ipa_node_entries, word_audio_nodes, strict=True
                ):
                    out.append(
                        PronunciationCandidate(
                            system="ipa",
                            variant=variant,
                            value=ipa_val,
                            audio_uri=uri,
                            source=dict_id,
                        )
                    )
            elif len(ipa_values) == len(word_audio_nodes):
                for ipa_val, (_, uri, variant) in zip(ipa_values, word_audio_nodes, strict=True):
                    out.append(
                        PronunciationCandidate(
                            system="ipa",
                            variant=variant,
                            value=ipa_val,
                            audio_uri=uri,
                            source=dict_id,
                        )
                    )
            else:
                default_ipa = ipa_values[0]
                for _, uri, variant in word_audio_nodes:
                    out.append(
                        PronunciationCandidate(
                            system="ipa",
                            variant=variant,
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
            for _, uri, variant in word_audio_nodes:
                out.append(
                    PronunciationCandidate(
                        system="ipa",
                        variant=variant,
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


def _extract_pos_text(
    nodes: list[Tag],
    pos_transform: FieldTransformConfig | None,
) -> str | None:
    raw_vals: list[str] = []
    for n in nodes:
        val = _clean_text(n)
        if val and val not in raw_vals:
            raw_vals.append(val)
    if not raw_vals:
        return None
    if pos_transform is not None and pos_transform.multi_match == "join":
        joined = pos_transform.join_with.join(raw_vals)
        cleaned = _apply_transform_text(joined, pos_transform)
        return cleaned or None
    cleaned = _apply_transform_text(raw_vals[0], pos_transform)
    return cleaned or None


def _build_preorder_index(soup: BeautifulSoup) -> dict[int, int]:
    idx_map: dict[int, int] = {}
    for pos_idx, node in enumerate(soup.descendants):
        if isinstance(node, Tag):
            idx_map[id(node)] = pos_idx
    return idx_map


class L2CssParser:
    """L2 YAML-driven CSS selector parser with generic declarative field_transforms."""

    def parse(
        self, source: DictionarySourceConfig, resolved_key: str, raw_html: str
    ) -> ParsedDictEntry:
        sel = source.selectors
        transforms = source.field_transforms

        ipa_transform = transforms.get("ipa")
        word_audio_transform = transforms.get("word_audio")
        pos_transform = transforms.get("pos")
        def_transform = transforms.get("definition")
        def_trans_transform = transforms.get("definition_translation") or def_transform
        ex_text_transform = transforms.get("example_text")
        ex_trans_transform = transforms.get("example_translation")

        pronunciations: list[PronunciationCandidate] = []
        definitions: list[str] = []
        definition_items: list[DefinitionCandidate] = []
        examples: list[ExampleCandidate] = []

        seen_pron_keys: set[tuple[str, str | None]] = set()
        seen_example_texts: set[str] = set()
        ex_counter = 1

        def _record_definition(
            *,
            d_text: str,
            t_text: str,
            pos_val: str | None,
            sense_key: str | None = None,
        ) -> None:
            if d_text and t_text:
                combined_def = f"{t_text} — {d_text}"
            else:
                combined_def = t_text or d_text
            if not combined_def or combined_def in definitions:
                return
            definitions.append(combined_def)
            definition_items.append(
                DefinitionCandidate(
                    text=combined_def,
                    pos=pos_val,
                    original_text=d_text or None,
                    translation=t_text or None,
                    sense_key=sense_key,
                    source=source.id,
                )
            )

        # Split merged homograph entries by `<hr class="ankiloom-entry-sep"/>` so POS/IPA never leaks across entries
        chunks = [c for c in _ENTRY_SEP_RE.split(raw_html) if c.strip()] or [raw_html]

        has_sense_blocks = bool(sel.get("sense_block"))
        pos_sel = sel.get("pos")
        def_sel = sel.get("definition")
        def_trans_sel = sel.get("definition_translation")
        ex_block_sel = sel.get("example_block")
        ex_text_sel = sel.get("example_text")
        ex_trans_sel = sel.get("example_translation")
        ex_audio_sel = sel.get("example_audio")

        def_exclude_sels = def_transform.exclude_selectors if def_transform else []
        def_trans_exclude_sels = (
            def_trans_transform.exclude_selectors if def_trans_transform else []
        )
        ex_text_exclude_sels = ex_text_transform.exclude_selectors if ex_text_transform else []
        ex_trans_exclude_sels = ex_trans_transform.exclude_selectors if ex_trans_transform else []

        for chunk_idx, chunk_html in enumerate(chunks, start=1):
            soup = BeautifulSoup(chunk_html, "lxml")

            # 1. Pronunciations (scoped per entry_head within this entry chunk)
            head_scopes = soup.select(sel["entry_head"]) if sel.get("entry_head") else [soup]
            last_valid_ipa = ""
            for scope in head_scopes:
                cands, last_valid_ipa = _extract_pronunciations_from_scope(
                    source.id,
                    scope,
                    sel.get("ipa"),
                    sel.get("word_audio"),
                    ipa_transform=ipa_transform,
                    word_audio_transform=word_audio_transform,
                    inherited_ipa=last_valid_ipa,
                )
                for cand in cands:
                    key = (cand.value, cand.audio_uri)
                    if key not in seen_pron_keys:
                        seen_pron_keys.add(key)
                        pronunciations.append(cand)

            # 2. Senses -> structured definitions (with isolated POS & descendant noise exclusion) & examples
            sense_blocks = soup.select(sel["sense_block"]) if has_sense_blocks else [soup]

            # Group document-order POS markers by immediate parent so sibling tags (e.g. pos + sub-pos)
            # combine cleanly under `multi_match: join` and never overwrite each other under `split`
            doc_pos_markers: list[tuple[int, str]] = []
            preorder_idx: dict[int, int] = {}
            chunk_pos_nodes: list[Tag] = []
            if pos_sel:
                preorder_idx = _build_preorder_index(soup)
                chunk_pos_nodes = soup.select(pos_sel)
                grouped_by_parent: dict[int, list[Tag]] = {}
                parent_order: list[int] = []
                for p_node in chunk_pos_nodes:
                    p_key = id(p_node.parent) if p_node.parent is not None else id(p_node)
                    if p_key not in grouped_by_parent:
                        grouped_by_parent[p_key] = []
                        parent_order.append(p_key)
                    grouped_by_parent[p_key].append(p_node)
                for p_key in parent_order:
                    group_nodes = grouped_by_parent[p_key]
                    p_text = _extract_pos_text(group_nodes, pos_transform)
                    first_order = preorder_idx.get(id(group_nodes[0]))
                    if p_text and first_order is not None:
                        doc_pos_markers.append((first_order, p_text))
                doc_pos_markers.sort(key=lambda pair: pair[0])

            def _resolve_block_pos(
                block: Tag,
                last_pos: str | None,
                *,
                local_pos_nodes: list[Tag],
            ) -> str | None:
                if not pos_sel:
                    return None
                if local_pos_nodes:
                    extracted = _extract_pos_text(local_pos_nodes, pos_transform)
                    if extracted:
                        return extracted
                if doc_pos_markers and block is not soup:
                    b_order = preorder_idx.get(id(block))
                    if b_order is not None:
                        nearest: str | None = None
                        for p_order, p_text in doc_pos_markers:
                            if p_order < b_order:
                                nearest = p_text
                            else:
                                break
                        if nearest:
                            return nearest
                if pos_transform is not None and pos_transform.inherit_previous:
                    return last_pos
                return None

            last_valid_pos: str | None = None
            chunk_pos_id_set = {id(n) for n in chunk_pos_nodes}

            for block_idx, block in enumerate(sense_blocks, start=1):
                block_sense_key = (
                    f"{source.id}:c{chunk_idx}:s{block_idx}" if has_sense_blocks else None
                )
                local_pos_nodes = block.select(pos_sel) if pos_sel else []
                block_pos = _resolve_block_pos(
                    block, last_valid_pos, local_pos_nodes=local_pos_nodes
                )
                if block_pos:
                    last_valid_pos = block_pos

                block_ex_nodes = block.select(ex_block_sel) if ex_block_sel else []

                if def_sel:
                    def_nodes = block.select(def_sel)
                    trans_nodes = block.select(def_trans_sel) if def_trans_sel else []

                    # Exclude nested translation, inline POS, and nested example tags from definition text
                    def_excl_ids = _collect_excluded_ids(
                        block,
                        base_nodes=[*trans_nodes, *local_pos_nodes, *block_ex_nodes],
                        exclude_selectors=def_exclude_sels,
                    )
                    def_excl_ids.update(chunk_pos_id_set)

                    if (
                        def_transform is not None
                        and def_transform.multi_match == "join"
                        and def_nodes
                    ):
                        d_joined = def_transform.join_with.join(
                            t
                            for n in def_nodes
                            if (t := _clean_text(n, excluded_ids=def_excl_ids))
                        )
                        t_joined = def_transform.join_with.join(
                            t
                            for n in trans_nodes
                            if (t := _clean_text(n, exclude_selectors=def_trans_exclude_sels))
                        )
                        d_text = _apply_transform_text(d_joined, def_transform)
                        t_text = (
                            _apply_transform_text(t_joined, def_trans_transform)
                            if t_joined
                            else ""
                        )
                        _record_definition(
                            d_text=d_text,
                            t_text=t_text,
                            pos_val=block_pos,
                            sense_key=block_sense_key,
                        )
                    else:
                        for idx, d_node in enumerate(def_nodes):
                            node_pos = block_pos
                            if not has_sense_blocks and doc_pos_markers:
                                d_order = preorder_idx.get(id(d_node))
                                if d_order is not None:
                                    nearest_for_def: str | None = None
                                    for p_order, p_text in doc_pos_markers:
                                        if p_order < d_order:
                                            nearest_for_def = p_text
                                        else:
                                            break
                                    if nearest_for_def:
                                        node_pos = nearest_for_def
                            d_text = _apply_transform_text(
                                _clean_text(d_node, excluded_ids=def_excl_ids),
                                def_transform,
                            )
                            t_text = (
                                _apply_transform_text(
                                    _clean_text(
                                        trans_nodes[idx],
                                        exclude_selectors=def_trans_exclude_sels,
                                    ),
                                    def_trans_transform,
                                )
                                if idx < len(trans_nodes)
                                else ""
                            )
                            _record_definition(
                                d_text=d_text,
                                t_text=t_text,
                                pos_val=node_pos,
                                sense_key=block_sense_key,
                            )
                elif def_trans_sel:
                    for t_node in block.select(def_trans_sel):
                        t_text = _apply_transform_text(
                            _clean_text(t_node, exclude_selectors=def_trans_exclude_sels),
                            def_trans_transform,
                        )
                        _record_definition(
                            d_text="",
                            t_text=t_text,
                            pos_val=block_pos,
                            sense_key=block_sense_key,
                        )

                if block_ex_nodes:
                    for ex_node in block_ex_nodes:
                        ex_audio = _extract_audio_from_node(source.id, ex_node, ex_audio_sel)

                        ex_audio_nodes = ex_node.select(ex_audio_sel) if ex_audio_sel else []
                        ex_trans_nodes = ex_node.select(ex_trans_sel) if ex_trans_sel else []

                        trans_text: str | None = None
                        if ex_trans_nodes:
                            cleaned_t = _apply_transform_text(
                                _clean_text(
                                    ex_trans_nodes[0],
                                    exclude_selectors=ex_trans_exclude_sels,
                                ),
                                ex_trans_transform,
                            )
                            trans_text = cleaned_t or None

                        # Exclude matched audio & nested translation Tag instances from example text
                        ex_excl_ids = _collect_excluded_ids(
                            ex_node,
                            base_nodes=[*ex_audio_nodes, *ex_trans_nodes],
                            exclude_selectors=ex_text_exclude_sels,
                        )

                        if ex_text_sel:
                            txt_node = ex_node.select_one(ex_text_sel)
                            raw_ex = (
                                _clean_text(txt_node, excluded_ids=ex_excl_ids)
                                if txt_node is not None
                                else ""
                            )
                            ex_text = _apply_transform_text(raw_ex, ex_text_transform)
                        else:
                            ex_text = _apply_transform_text(
                                _clean_text(ex_node, excluded_ids=ex_excl_ids),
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
                                    sense_key=block_sense_key,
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
            definition_items=definition_items,
            examples=examples,
            raw_html_ref=RawHtmlRef(dict_id=source.id, entry_key=resolved_key),
        )
