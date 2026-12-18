"""Server-side Polar product catalog.

Prices and product ids come from ``POLAR_PRODUCT_MAP_JSON``. The client may
name a pack id. It never supplies a price.
"""

import json
from dataclasses import dataclass

from app.billing.secrets import is_configured_secret

DEFAULT_PACKS: dict[str, dict[str, object]] = {
    "pack_5": {
        "kind": "credits",
        "label": "$5",
        "microusd": 5_000_000,
        "product_id": "",
        "plan": "free",
    },
    "pack_15": {
        "kind": "credits",
        "label": "$15",
        "microusd": 15_000_000,
        "product_id": "",
        "plan": "free",
    },
    "managed": {
        "kind": "subscription",
        "label": "Managed",
        "microusd": 0,
        "product_id": "",
        "plan": "managed",
    },
}


@dataclass(frozen=True, slots=True)
class CatalogItem:
    pack_id: str
    kind: str
    label: str
    microusd: int
    product_id: str
    plan: str

    @property
    def checkout_ready(self) -> bool:
        return bool(self.product_id)


class Catalog:
    def __init__(self, items: dict[str, CatalogItem]) -> None:
        self.items = items

    def get(self, pack_id: str) -> CatalogItem | None:
        return self.items.get(pack_id)

    def by_product_id(self, product_id: str) -> CatalogItem | None:
        if not product_id:
            return None
        for item in self.items.values():
            if item.product_id and item.product_id == product_id:
                return item
        return None

    def credits(self) -> list[CatalogItem]:
        return [item for item in self.items.values() if item.kind == "credits"]

    def subscriptions(self) -> list[CatalogItem]:
        return [item for item in self.items.values() if item.kind == "subscription"]


def _as_int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_catalog(raw: str | None) -> Catalog:
    """Merge a JSON map onto the default $5 / $15 / Managed catalog.

    ``replace-me`` (the Terraform placeholder) and invalid JSON yield the
    defaults with empty product ids, so checkout stays closed.
    """

    merged: dict[str, dict[str, object]] = {key: dict(value) for key, value in DEFAULT_PACKS.items()}
    text = (raw or "").strip()
    if is_configured_secret(text):
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if not isinstance(key, str) or not isinstance(value, dict):
                    continue
                base = dict(merged.get(key) or {})
                kind = str(value.get("kind") or base.get("kind") or "credits").strip().lower()
                if kind not in {"credits", "subscription"}:
                    kind = "credits"
                base.update(
                    {
                        "kind": kind,
                        "label": str(value.get("label") or base.get("label") or key),
                        "microusd": max(0, _as_int(value.get("microusd", base.get("microusd")), 0)),
                        "product_id": str(value.get("product_id") or value.get("product") or "").strip(),
                        "plan": str(value.get("plan") or base.get("plan") or "managed").strip().lower(),
                    }
                )
                merged[key] = base
    items = {
        key: CatalogItem(
            pack_id=key,
            kind=str(value["kind"]),
            label=str(value["label"]),
            microusd=int(value["microusd"]),  # type: ignore[arg-type]
            product_id=str(value["product_id"]),
            plan=str(value["plan"]),
        )
        for key, value in merged.items()
    }
    return Catalog(items)
