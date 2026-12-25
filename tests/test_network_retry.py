import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.lianlian import _get_training_records_request, _TRAINING_RECORDS_HTTP_CLIENT
from app.network_retry import read_with_retry, report_retries
from app.sports import get_sport_records


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sleep = self.enterContext(patch("app.network_retry.asyncio.sleep", new_callable=AsyncMock))

    async def test_second_page_recovers_without_replaying_first(self):
        client = AsyncMock()
        client._request.side_effect = [
            dict(sport_records=[], has_more=True, next_key="two"),
            httpx.ConnectTimeout("test"), httpx.ConnectTimeout("test"),
            dict(sport_records=[], has_more=False),
        ]
        result = await report_retries(get_sport_records)(client)
        self.assertTrue(result["pagination_complete"])
        self.assertEqual(result["pages_fetched"], 2)
        self.assertEqual(result["network_retry"], dict(retries=2, recovered=1, exhausted=0))
        self.assertEqual([call.kwargs["params"].get("next_key")
                          for call in client._request.await_args_list], [None, "two", "two", "two"])
        self.assertEqual(self.sleep.await_count, 2)

    async def test_lianlian(self):
        client = AsyncMock()
        client.get.side_effect = [httpx.ConnectTimeout("test"), "ok"]
        token = _TRAINING_RECORDS_HTTP_CLIENT.set(client)
        try:
            response = await _get_training_records_request(
                "test", start_date="20261101", end_date="20261130", page=2,
                page_size=50, skill_version="1.33.0",
            )
            self.assertEqual(response, "ok")
            self.assertEqual(client.get.await_count, 2)
        finally:
            _TRAINING_RECORDS_HTTP_CLIENT.reset(token)

    async def test_limit(self):
        op = AsyncMock(side_effect=httpx.ConnectTimeout("test"))
        with self.assertRaises(httpx.ConnectTimeout):
            await read_with_retry(op)
        self.assertEqual(op.await_count, 3)
        self.assertEqual(self.sleep.await_count, 2)

    async def test_other_errors(self):
        for exc in [asyncio.CancelledError(), httpx.ReadTimeout("test"), ValueError("test")]:
            op = AsyncMock(side_effect=exc)
            with self.assertRaises(type(exc)):
                await read_with_retry(op)
            self.assertEqual(op.await_count, 1)
        self.sleep.assert_not_awaited()
