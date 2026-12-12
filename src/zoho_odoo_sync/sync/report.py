"""What a sync run did, record by record."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Issue:
    zoho_id: str
    name: str
    kind: str  # "vat" | "mapping" | "person" | "stock" | "error"
    message: str


# Actions listed in the summary per kind of related record (default: DEFAULT_ACTIONS).
DEFAULT_ACTIONS = ("created", "updated", "archived")
RELATED_ACTIONS = {"stock levels": ("adjusted", "unchanged")}


@dataclass
class SyncReport:
    model: str
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    # Related records written alongside, e.g. {"contact persons": Counter(created=2, archived=1)}
    related: dict[str, Counter] = field(default_factory=dict)

    def count(self, what: str, action: str) -> None:
        self.related.setdefault(what, Counter())[action] += 1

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
        for what, counts in self.related.items():
            actions = RELATED_ACTIONS.get(what, DEFAULT_ACTIONS)
            lines.append(f"  {what}: " + ", ".join(f"{counts[a]} {a}" for a in actions))
        headings = {
            "error": "Failed (not synced)",
            "vat": "VAT number rejected by Odoo's check (synced as-is; fix in Zoho)",
            "mapping": "Mapping warnings (synced; field left empty)",
            "person": "Contact person problems (company synced; fix in Zoho)",
            "stock": "Stock not set (product synced)",
        }
        for kind, heading in headings.items():
            items = self.of_kind(kind)
            if items:
                lines.append(f"\n{heading}:")
                lines += [f"  - {i.zoho_id} {i.name}: {i.message}" for i in items]
        return "\n".join(lines)
