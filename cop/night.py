"""Read-only night operations from a checksum-pinned Atreides engine publication."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class NightPack:
    value: dict[str, Any] | None
    reason: str | None


def load_night_pack(path: Path | None) -> NightPack:
    if path is None:
        return NightPack(None, "ATREIDES_NIGHT_PACK_FILE is not set")
    try:
        raw = path.read_bytes()
        pin = json.loads(path.with_name("source.json").read_bytes())
        if sha256(raw).hexdigest() != pin["sha256"]:
            raise ValueError("NIGHT_PACK_CHECKSUM")
        document = json.loads(raw)
        if document["schema_version"] != "atreides.night/1" or document["synthetic"] is not True:
            raise ValueError("NIGHT_PACK_SCHEMA")
        for day in document["trade_dates"].values():
            required = {
                "trades_by_session",
                "open_overnight_break_count",
                "open_overnight_exposure",
                "resolved_overnight_break_count",
                "messages",
            }
            if not required <= day.keys():
                raise ValueError("NIGHT_PACK_ENGINE_FIELDS_MISSING")
        return NightPack(document, None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return NightPack(None, f"Night source unavailable: {exc}")
