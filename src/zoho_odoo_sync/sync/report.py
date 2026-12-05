"""What a sync run did, record by record."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Issue:
    zoho_id: str
    name: str
    kind: str  # "vat" | "mapping" | "error"
    message: str


@dataclass
class SyncReport:
    model: str
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Issue]:
        return [i for i in self.issues if i.kind == kind]

    @property
    def failed(self) -> list[Issue]:
        return self.of_kind("error")

    def summary(self) -> str:
        lines = [
            f"{self.model}: {len(self.created)} created, {len(self.updated)} updated, "
            f"{len(self.failed)} failed, {len(self.issues) - len(self.failed)} warnings"
        ]
        headings = {
            "error": "Failed (not synced)",
            "vat": "VAT number rejected by Odoo's check (synced as-is; fix in Zoho)",
            "mapping": "Mapping warnings (synced; field left empty)",
        }
        for kind, heading in headings.items():
            items = self.of_kind(kind)
            if items:
                lines.append(f"\n{heading}:")
                lines += [f"  - {i.zoho_id} {i.name}: {i.message}" for i in items]
        return "\n".join(lines)
