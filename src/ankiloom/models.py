from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def normalize_headword(headword: str) -> str:
    return " ".join(headword.strip().split()).casefold()


class ProposalMode(StrEnum):
    CREATE = "create"
    RELOOM = "reloom"


class ProposalDomain(StrEnum):
    LEXICAL = "lexical"
    GENERAL = "general"


class ProposalStatus(StrEnum):
    PENDING = "PENDING"
    ENRICHED = "ENRICHED"
    APPROVED = "APPROVED"
    SYNCED = "SYNCED"
    SKIPPED = "SKIPPED"
    ERROR = "ERROR"


class ParserTier(StrEnum):
    L1_JSON = "L1_JSON"
    L2_CSS = "L2_CSS"
    L3_LLM = "L3_LLM"
    MANUAL = "MANUAL"


class ErrorCode(StrEnum):
    E_INTAKE_DUP = "E-INTAKE-DUP"
    E_MDX_LINK = "E-MDX-LINK"
    E_MDD_MISS = "E-MDD-MISS"
    E_LLM_FMT = "E-LLM-FMT"
    E_LLM_URI = "E-LLM-URI"
    E_ANKI_OFF = "E-ANKI-OFF"
    E_ANKI_404 = "E-ANKI-404"
    E_ANKI_DUP = "E-ANKI-DUP"
    E_MODE_UNSUPPORTED = "E-MODE-UNSUPPORTED"
    E_AUTH_REQ = "E-AUTH-REQ"


class PronunciationCandidate(BaseModel):
    system: str = "ipa"  # ipa | pitch_accent | kana | pinyin | other
    variant: str | None = None
    value: str
    audio_uri: str | None = None
    source: str = ""
    source_dict: str = ""
    source_label: str = ""

    @model_validator(mode="after")
    def _sync_source_fields(self) -> PronunciationCandidate:
        dict_id = (self.source_dict or self.source).strip()
        self.source_dict = dict_id
        self.source = dict_id
        if not self.source_label.strip():
            self.source_label = dict_id
        else:
            self.source_label = self.source_label.strip()
        return self


class ExampleCandidate(BaseModel):
    id: str
    text: str
    translation: str | None = None
    audio_uri: str | None = None
    sense_key: str | None = None
    source: str = ""
    source_dict: str = ""
    source_label: str = ""

    @model_validator(mode="after")
    def _sync_source_fields(self) -> ExampleCandidate:
        dict_id = (self.source_dict or self.source).strip()
        self.source_dict = dict_id
        self.source = dict_id
        if not self.source_label.strip():
            self.source_label = dict_id
        else:
            self.source_label = self.source_label.strip()
        if self.sense_key is not None:
            self.sense_key = self.sense_key.strip() or None
        return self


class DefinitionCandidate(BaseModel):
    id: str = ""
    text: str
    pos: str | None = None
    original_text: str | None = None
    translation: str | None = None
    sense_key: str | None = None
    source: str = ""
    source_dict: str = ""
    source_label: str = ""

    @model_validator(mode="after")
    def _sync_source_fields(self) -> DefinitionCandidate:
        dict_id = (self.source_dict or self.source).strip()
        self.source_dict = dict_id
        self.source = dict_id
        if not self.source_label.strip():
            self.source_label = dict_id
        else:
            self.source_label = self.source_label.strip()
        if self.pos is not None:
            self.pos = self.pos.strip() or None
        if self.original_text is not None:
            self.original_text = self.original_text.strip() or None
        if self.translation is not None:
            self.translation = self.translation.strip() or None
        if self.sense_key is not None:
            self.sense_key = self.sense_key.strip() or None
        return self


class CandidatePool(BaseModel):
    pronunciations: list[PronunciationCandidate] = Field(default_factory=list)
    examples: list[ExampleCandidate] = Field(default_factory=list)
    definitions: list[str] = Field(default_factory=list)
    definition_items: list[DefinitionCandidate] = Field(default_factory=list)


class SelectedFields(BaseModel):
    headword: str
    ipa: str = ""
    word_audio_uri: str | None = None
    pos: str = ""
    definition: str = ""
    example_text: str = ""
    example_translation: str = ""
    example_audio_uri: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class RawHtmlRef(BaseModel):
    dict_id: str
    entry_key: str


class OnDemandDictInfo(BaseModel):
    id: str
    label: str
    tier: str
    triggered: bool = False


class ParserTrace(BaseModel):
    tier_used: str | None = None
    cache_hit: bool = False
    warnings: list[str] = Field(default_factory=list)
    open_raw_html: bool = False
    sources_used: list[str] = Field(default_factory=list)
    pending_l3_dicts: list[str] = Field(default_factory=list)
    on_demand_fields: dict[str, list[str]] = Field(default_factory=dict)
    on_demand_available_fields: dict[str, list[str]] = Field(default_factory=dict)


class CardProposal(BaseModel):
    proposal_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    mode: ProposalMode = ProposalMode.CREATE
    domain: ProposalDomain = ProposalDomain.LEXICAL
    lang: str = "en"
    context_hint: str | None = None
    status: ProposalStatus = ProposalStatus.PENDING
    anki_note_id: int | None = None
    anki_card_ids: list[int] = Field(default_factory=list)
    raw_row: dict[str, Any] = Field(default_factory=dict)
    selected_fields: SelectedFields
    candidates: CandidatePool = Field(default_factory=CandidatePool)
    raw_html_refs: list[RawHtmlRef] = Field(default_factory=list)
    available_on_demand_dicts: list[OnDemandDictInfo] = Field(default_factory=list)
    parser_trace: ParserTrace = Field(default_factory=ParserTrace)
    existing_anki_count: int = 0
    allow_duplicate_push: bool = False
    error_code: str | None = None
    error_message: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class OnDemandEnrichResult(BaseModel):
    proposal: CardProposal
    dict_id: str
    dict_label: str
    added_pronunciations: list[PronunciationCandidate] = Field(default_factory=list)
    added_definitions: list[str] = Field(default_factory=list)
    added_examples: list[ExampleCandidate] = Field(default_factory=list)
    added_count: int = 0


class IntakeItem(BaseModel):
    headword: str
    lang: str | None = None
    context_hint: str | None = None
    raw_row: dict[str, Any] = Field(default_factory=dict)


class IntakeSummary(BaseModel):
    imported_count: int = 0
    skipped_duplicate_count: int = 0
    skipped_empty_count: int = 0
    skipped_duplicates: list[str] = Field(default_factory=list)
    duplicate_warning_count: int = 0
    duplicate_warnings: list[str] = Field(default_factory=list)
    proposal_ids: list[str] = Field(default_factory=list)
    error_code: str | None = None
    message: str = ""


class DictLookupResult(BaseModel):
    dict_id: str
    query: str
    resolved_key: str | None = None
    html: str | None = None
    hops: list[str] = Field(default_factory=list)
    error_code: str | None = None
    suggestions: list[str] = Field(default_factory=list)


class ApkgExportBatch(BaseModel):
    batch_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    filename: str
    file_path: str
    card_count: int = 0
    media_count: int = 0
    decks: list[str] = Field(default_factory=list)
    proposal_ids: list[str] = Field(default_factory=list)
    headwords: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    file_exists: bool = True
    download_url: str = ""


class ApkgExportSummary(BaseModel):
    batch_id: str | None = None
    filename: str | None = None
    card_count: int = 0
    media_count: int = 0
    decks: list[str] = Field(default_factory=list)
    skipped_reloom_count: int = 0
    download_url: str | None = None
    message: str = ""
