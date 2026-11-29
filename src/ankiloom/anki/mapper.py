from __future__ import annotations

from jinja2.sandbox import SandboxedEnvironment

from ankiloom.config import AnkiMappingConfig
from ankiloom.models import CardProposal


class AnkiFieldMapper:
    """Declarative YAML Jinja2 template mapper with strict reloom whitelist enforcement."""

    def render_fields(
        self,
        proposal: CardProposal,
        mapping: AnkiMappingConfig,
        *,
        media_filename_map: dict[str, str] | None = None,
    ) -> dict[str, str]:
        filename_map = media_filename_map or {}

        def _to_anki_sound(uri: str | None) -> str:
            if not uri:
                return ""
            cleaned = str(uri).strip()
            if not cleaned:
                return ""
            filename = filename_map.get(cleaned)
            if not filename:
                return ""
            return f"[sound:{filename}]"

        env = SandboxedEnvironment(autoescape=False)
        env.filters["to_anki_sound"] = _to_anki_sound

        context = {
            "selected_fields": proposal.selected_fields.model_dump(),
            "raw_row": proposal.raw_row,
            "proposal": proposal.model_dump(),
        }

        rendered: dict[str, str] = {}
        for field_name, template_str in mapping.fields.items():
            tmpl = env.from_string(template_str)
            val = tmpl.render(**context)
            rendered[field_name] = val.strip()
        return rendered

    @staticmethod
    def filter_reloom_fields(
        rendered_fields: dict[str, str], mapping: AnkiMappingConfig
    ) -> dict[str, str]:
        """AGENTS.md §1 Anti-Overwrite Iron Rule: ONLY allow reloom_updatable_fields.

        Also skips fields whose mapping template is blank (`""`) so accidental empty mappings
        can never wipe existing Anki note content during Re-loom.
        """
        allowed = set(mapping.reloom_updatable_fields)
        return {
            k: v
            for k, v in rendered_fields.items()
            if k in allowed and str(mapping.fields.get(k, "")).strip()
        }
