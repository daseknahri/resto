"""Heavy26 C: duplicate SKU/barcode report - PREPARATION ONLY.

Whether duplicate codes inside one tenant are refused, warned about,
or allowed (e.g. same barcode across pack sizes) is an owner decision
that has NOT been taken. This module only reports duplicates so that
decision can be made on real data; nothing here blocks a save.
"""
from collections import defaultdict


def find_duplicate_codes(entries) -> list:
    """Group normalised sku/barcode values shared by 2+ sources.

    entries: iterable of {"source": str, "sku": ..., "barcode": ...}.
    Codes compare stripped + case-folded; blanks never collide.
    Returns [{field, code, sources}] sorted by (field, code), sources
    in first-seen order.
    """
    seen = defaultdict(list)
    for entry in entries or []:
        source = str(entry.get("source") or "")
        for field in ("sku", "barcode"):
            raw = entry.get(field)
            code = str(raw).strip().casefold() if raw is not None else ""
            if code:
                # Heavy31 C: entries are rows, not labels - two
                # same-named products/variants sharing a code are
                # a real duplicate the label-dedupe used to hide.
                seen[(field, code)].append(source)
    return [
        {"field": field, "code": code, "sources": sources}
        for (field, code), sources in sorted(seen.items())
        if len(sources) > 1
    ]
