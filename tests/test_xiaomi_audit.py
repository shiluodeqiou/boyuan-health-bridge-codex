import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from app.fitness_db import CN_TZ, DAILY_METRICS
from app.fitness_sync import sync_xiaomi_to_database, _check_sports
from app.sports import get_sport_records


def batch(*times):
    return dict(count=len(times), records=[dict(workout_time=t) for t in times],
                pagination_complete=True, notes=[])


class AuditTests(unittest.IsolatedAsyncioTestCase):
    async def test_paging(self):
        client = AsyncMock()
        first = dict(sport_records=[], has_more=True, next_key="a")
        for last, status in [(first, False), (dict(sport_records=[], has_more=False), True),
                             (dict(sport_records=[]), None)]:
            client._request.side_effect = [first, last]
            result = await get_sport_records(client)
            self.assertIs(result["pagination_complete"], status)
            self.assertEqual(result["pages_fetched"], 2)

    async def test_compare(self):
        bridge = AsyncMock()
        for retry, status in [(batch(2, 1), "passed"), (batch(3, 1), "mismatch")]:
            bridge.sport_records.side_effect = [batch(2), batch(1), retry, batch(2), batch(1)]
            result = await _check_sports(bridge, batch(3, 1), datetime.now(CN_TZ).date(), 8)
            self.assertEqual(result["audit"]["cross_check"], status)
            self.assertEqual(bool(result["notes"]), status != "passed")

    async def test_daily(self):
        for recover in [True, False]:
            bridge, db = AsyncMock(), AsyncMock()
            db.store_xiaomi.return_value = {}
            bridge.body_composition_history.return_value = {"history_complete": True}
            bridge.sport_records.side_effect = [batch(), batch(), batch()]
            seen = set()

            async def history(_, metric, end, days):
                yesterday = datetime.fromisoformat(end).replace(tzinfo=CN_TZ) - timedelta(days=1)
                if metric == "steps" and (metric not in seen or not recover):
                    seen.add(metric)
                    return {"data": []}
                return {"data": [{"time": int(yesterday.timestamp())}]}

            bridge.history.side_effect = history
            result = await sync_xiaomi_to_database(bridge, db, days=2)
            self.assertEqual(result["status"], "success" if recover else "partial")
            self.assertEqual(result["health_coverage"]["pending_today"], list(DAILY_METRICS))
            self.assertEqual(bool(result["health_coverage"]["missing_history"]), not recover)
