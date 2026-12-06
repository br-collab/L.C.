"""Night operator questions must use pinned engine outputs or show their absence."""

import json
from pathlib import Path

from cop_fakes import GOOD_ENV, Rig, login

from cop.night import load_night_pack


def test_night_panel_names_the_missing_source() -> None:
    rig = Rig()
    rig.refresher.refresh_once()
    client = rig.app_client(GOOD_ENV)
    login(client)
    body = client.get("/section/trades").get_data(as_text=True)
    assert "Night operations" in body and "ATREIDES_NIGHT_PACK_FILE is not set" in body, (
        "NIGHT_COP_SOURCE_ABSENCE"
    )


PACK = Path(__file__).parents[2] / "cop/vendor/atreides-night/evidence-pack.json"


def test_night_operator_questions_are_answered_from_real_engine_pack() -> None:
    rig = Rig()
    rig.refresher.refresh_once()
    client = rig.app_client({**GOOD_ENV, "ATREIDES_NIGHT_PACK_FILE": str(PACK)})
    login(client)
    body = client.get("/section/trades").get_data(as_text=True)
    assert "Trade date 2026-12-07" in body and "OVERNIGHT: 5 trades" in body, "NIGHT_COP_TRADE_DATE"
    assert "Open overnight breaks: 0" in body and "Exposure: USD 0.00" in body, (
        "NIGHT_COP_CURRENT_EXPOSURE"
    )
    assert (
        "Resolved overnight breaks: 1" in body
        and "RELATIONSHIP_ESTABLISHED_AND_RESUBMITTED" in body
    ), "NIGHT_COP_RESOLUTION"
    assert (
        "TO_VERIFY_AGAINST_PRIMARY_TEXT" in body
        and "Amount unavailable; do not read this as zero" in body
    ), "NIGHT_COP_MARGIN_UNKNOWN"
    assert "000000000: 25 shares" in body and "SYNTHETIC_CLEARING_RISK" in body, (
        "NIGHT_COP_MARGIN_BOOKS_OWNER"
    )
    assert "not a validated start-of-day margin base" in body, "NIGHT_COP_MARGIN_CUTOFF"
    assert "SYNTHETIC-SENDER: closed 2026-12-04, next processing date 2026-12-07" in body, (
        "NIGHT_COP_MESSAGE_STATUS"
    )
    assert "Scenario h_2300: SYNTHETIC-SENDER" in body, "NIGHT_COP_MESSAGE_SCENARIO"
    assert "Exposure USD 1000" in body and "SYNTHETIC_CLEARING_OPERATIONS" in body, (
        "NIGHT_COP_BREAK_TRACE"
    )


def test_night_pack_tamper_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "evidence-pack.json"
    path.write_bytes(PACK.read_bytes() + b" ")
    path.with_name("source.json").write_bytes(PACK.with_name("source.json").read_bytes())
    loaded = load_night_pack(path)
    assert loaded.value is None and "NIGHT_PACK_CHECKSUM" in (loaded.reason or ""), (
        "NIGHT_COP_CHECKSUM"
    )


def test_night_source_never_substitutes_demo_numbers() -> None:
    loaded = load_night_pack(PACK)
    assert loaded.value is not None
    original = json.loads(PACK.read_bytes())
    assert loaded.value["trade_dates"] == original["trade_dates"], "NIGHT_COP_ENGINE_READ_THROUGH"
