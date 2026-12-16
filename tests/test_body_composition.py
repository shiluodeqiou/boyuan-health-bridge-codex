from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from app.body_composition import get_body_composition_history

DAY = date(2026, 11, 21)
TZ = timezone(timedelta(hours=8))
MEASURED_AT = int(datetime(2026, 11, 21, 8, 31, tzinfo=TZ).timestamp())


class FakeClient:
    def __init__(self, pages: list[dict]):
        self.pages = list(pages)
        self.calls: list[tuple[str, str, dict]] = []

    async def _request(self, method: str, path: str, *, params: dict):
        self.calls.append((method, path, params))
        return self.pages.pop(0)


def _row(
    sid: str,
    *,
    deleted: bool = False,
    body_fat_rate: float = 21.3,
) -> dict:
    value = {
        "time": MEASURED_AT,
        "weight": 74.85,
        "bmi": 24.4,
        "body_fat_rate": body_fat_rate,
        "fat_mass": 15.95,
        "muscle_mass": 31.8,
        "muscle_rate": 42.5,
        "skeletal_muscle_mass": 18.6,
        "bone_mass": 2.8,
        "protein_mass": 10.2,
        "protein_rate": 13.6,
        "body_moisture_mass": 42.1,
        "moisture_rate": 56.3,
        "basal_metabolism": 1640,
        "visceral_fat": 8,
        "body_age": 23,
        "body_score": 78,
        "bpm": 68,
        "left_upper_limb_fat_mass": 1.2,
        "trunk_fat_mass": 7.3,
        "fat_control": 1.0,
        "whr": 0.85,
        "vendor_extension": "preserve-me",
        "data": json.dumps({"segmental": {"left_arm": 2.1}}),
    }
    return {
        "sid": sid,
        "time": MEASURED_AT,
        "zone_offset": 28800,
        "deleted": deleted,
        "value": json.dumps(value),
    }


async def test_reads_raw_body_composition_fields_and_units() -> None:
    client = FakeClient([
        {"code": 0, "result": {"data_list": [_row("blt.scale-row-1")], "has_more": False}}
    ])

    result = await get_body_composition_history(client, "2026-11-21", days=1)

    assert result["count"] == 1
    assert result["composition_available"] is True
    assert result["data"][0]["weight"] == 74.85
    assert result["data"][0]["body_fat_rate"] == 21.3
    assert result["data"][0]["muscle_mass"] == 31.8
    assert result["data"][0]["skeletal_muscle_mass"] == 18.6
    assert result["data"][0]["visceral_fat"] == 8
    assert result["data"][0]["left_upper_limb_fat_mass"] == 1.2
    assert result["data"][0]["trunk_fat_mass"] == 7.3
    assert result["data"][0]["fat_control"] == 1.0
    assert result["data"][0]["whr"] == 0.85
    assert result["data"][0]["raw_fields"]["vendor_extension"] == "preserve-me"
    assert result["data"][0]["additional_data"] == {
        "segmental": {"left_arm": 2.1}
    }
    assert result["units"]["body_fat_rate"] == "%"
    assert result["units"]["muscle_mass"] == "kg"
    method, path, params = client.calls[0]
    assert method == "GET"
    assert path == "/app/v1/data/get_fitness_data_by_time"
    assert params["key"] == "weight"
    assert params["reverse"] is True
    assert params["startTime"] < params["endTime"]
    assert params["endTime"] - params["startTime"] == 86_400_000
    assert "relative_uid" not in params
    assert "limit" not in params
    assert result["pages_fetched"] == 1
    assert result["history_complete"] is True


async def test_paginates_deduplicates_and_skips_deleted_scale_rows() -> None:
    client = FakeClient([
        {
            "code": 0,
            "result": {
                "data_list": [_row("blt.scale-row-1"), _row("blt.deleted", deleted=True)],
                "has_more": True,
                "next_key": "cursor-1",
            },
        },
        {
            "code": 0,
            "result": {
                "data_list": [_row("blt.scale-row-1"), _row("blt.scale-row-2", body_fat_rate=20.9)],
                "has_more": False,
            },
        },
    ])

    result = await get_body_composition_history(client, "2026-11-21", days=1)

    assert result["count"] == 1
    assert result["data"][0]["body_fat_rate"] == 20.9
    assert result["fetched_count"] == 3
    assert len(client.calls) == 2
    assert client.calls[1][2]["next_key"] == "cursor-1"
    assert client.calls[1][2]["startTime"] == client.calls[0][2]["startTime"]
    assert result["pages_fetched"] == 2
    assert result["history_complete"] is True


async def test_same_device_sid_keeps_distinct_daily_measurements() -> None:
    first = _row("blt.same-device")
    second = _row("blt.same-device", body_fat_rate=20.7)
    second_time = MEASURED_AT - 86_400
    second["time"] = second_time
    second_value = json.loads(second["value"])
    second_value["time"] = second_time
    second_value["weight"] = 75.1
    second["value"] = json.dumps(second_value)
    client = FakeClient([
        {"code": 0, "result": {"data_list": [first, second], "has_more": False}}
    ])

    result = await get_body_composition_history(client, "2026-11-21", days=2)

    assert result["count"] == 2
    assert {row["weight"] for row in result["data"]} == {74.85, 75.1}


async def test_preserves_missing_composition_as_unavailable_not_zero() -> None:
    row = {
        "sid": "blt.weight-only",
        "time": MEASURED_AT,
        "zone_offset": 28800,
        "value": json.dumps({"weight": 74.85, "bmi": 24.4}),
    }
    client = FakeClient([
        {"code": 0, "result": {"data_list": [row], "has_more": False}}
    ])

    result = await get_body_composition_history(client, "2026-11-21", days=1)

    assert result["composition_available"] is False
    assert "body_fat_rate" not in result["data"][0]
    assert "muscle_mass" not in result["data"][0]


async def test_last_scale_wins_even_with_later_manual_composition_or_earlier_full_reading() -> None:
    early = _row("blt.scale")
    manual = {**_row("xiaomiwear_app_manually"), "time": MEASURED_AT + 300}
    final = {
        "sid": "blt.other", "time": MEASURED_AT + 60,
        "value": json.dumps({"weight": 70.5}),
    }
    client = FakeClient([{"code": 0, "result": {
        "data_list": [manual, final, early], "has_more": False,
    }}])
    result = await get_body_composition_history(client, DAY.isoformat(), days=1)
    assert result["count"] == 1
    assert result["data"][0]["weight"] == 70.5
    assert result["available_fields"] == ["weight"]
    assert result["records_with_composition"] == 0


async def test_no_scale_no_measurement() -> None:
    rows = [_row("xiaomiwear_app_manually"), _row(""), _row("unknown")]
    client = FakeClient([{"code": 0, "result": {"data_list": rows, "has_more": False}}])
    result = await get_body_composition_history(client, DAY.isoformat(), days=1)
    assert result["data"] == []
    assert result["history_complete"] is True


async def test_daily_boundary_is_beijing_even_with_utc_offset() -> None:
    midnight = int(datetime(2026, 11, 21, tzinfo=TZ).timestamp())
    rows = [{**_row("blt.device"), "time": t, "zone_offset": 0}
            for t in [midnight - 1, midnight, midnight + 10]]
    client = FakeClient([{"code": 0, "result": {"data_list": rows, "has_more": False}}])
    result = await get_body_composition_history(client, DAY.isoformat(), days=2)
    assert [r["time"] for r in result["data"]] == [midnight + 10, midnight - 1]
