"""真实 openJiuwen 节点与合成响应，测试不访问外网。"""
import asyncio
import json
import logging
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

logging.disable(logging.INFO)

from fleet_agent.demo import DemoSource
from fleet_agent.geo_workflows import DEMO_VINS, GATEWAY, LOCATION, REGEO, _post, query_cities, query_positions
from fleet_agent.source import FleetError, Source


FLEET_URI = "/al/flc/driveAgg/getVehicleOperationByUserAndMonth"
ROUTE_URI = "/al/flc/driveAgg/getVehicleOperationRouteByVinAndMonth"
SOP_GATEWAY = GATEWAY.removesuffix("/http/forward") + "/sop/forward"
VIN = "SYNTH000000000001"
MT = "202509"


def encoded(data):
    return json.dumps({"body": json.dumps({"code": 200, "data": data})}).encode()


class GeoWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.opener = self.enterContext(patch("fleet_agent.source.build_opener")).return_value
        self.response = self.opener.open.return_value.__enter__.return_value
        self.response.status = 200
        self.source = Source(GATEWAY, 30, FLEET_URI)
        self.events = []

    def trace(self, key, data):
        self.events.append((key, data))

    def body(self, call, gateway):
        request = call.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, gateway)
        self.assertGreater(call.kwargs["timeout"], 0)
        return json.loads(request.data)

    async def test_city_contract_including_unknown_and_zero_seconds(self):
        stays = [{"city": "杭州市", "stayDurationSeconds": 0},
                 {"city": "苏州市", "stayDurationSeconds": None},
                 {"city": "杭州市", "stayDurationSeconds": 0}]
        route = {"routeType": "非固定路线", "cities": ["杭州市", "苏州市", "杭州市"], "cityStays": stays}
        self.response.read.return_value = encoded(dict(route, token="PRIVATE"))
        result = await query_cities(self.source, [VIN, VIN], MT, self.trace)
        self.assertEqual(result, [dict(route, vin=VIN, month=MT, status="ok", error=None)])
        self.opener.open.assert_called_once()
        body = self.body(self.opener.open.call_args, GATEWAY)
        self.assertEqual(set(body), {"uri", "method", "params"})
        self.assertEqual((body["uri"], body["method"]), (ROUTE_URI, "POST"))
        self.assertEqual(json.loads(body["params"]), {"mt": MT, "vin": VIN})
        self.assertNotIn(VIN, str(self.events))
        self.assertNotIn("杭州市", str(self.events))
        self.assertNotIn("PRIVATE", str(result))

    async def test_city_http_empty_success_and_not_found_do_not_retry_sop(self):
        self.response.read.return_value = b'{"code":200,"data":{}}'
        row, = await query_cities(self.source, [VIN], MT)
        self.assertEqual((row["status"], row["error"]), ("missing", None))
        self.opener.open.side_effect = HTTPError(GATEWAY, 404, "Not Found", {}, None)
        row, = await query_cities(self.source, [VIN], MT)
        self.assertEqual((row["status"], row["error"]), ("error", "HTTP_404"))
        self.assertEqual(self.opener.open.call_count, 2)
        for call in self.opener.open.call_args_list:
            self.assertEqual(self.body(call, GATEWAY)["uri"], ROUTE_URI)

    async def test_city_missing_data_differs_from_error(self):
        route = {"routeType": "固定路线", "cities": ["南京市"]}
        for data, status in [
            ({}, "missing"), (None, "error"), ([], "error"),
            (dict(route, mt="202508"), "error"), (dict(route, vin="OTHER"), "error"),
            (dict(route, routeType=1), "error"), (dict(route, cities=["null"]), "error"),
            (dict(route, cityStays=[{"city": "杭州市"}]), "error"),
            (dict(route, cityStays=[{"city": "南京市", "stayDurationSeconds": -1}]), "error"),
        ]:
            self.response.read.return_value = encoded(data)
            with self.subTest(data=data):
                row, = await query_cities(self.source, [VIN], MT)
                self.assertEqual(row["status"], status)
                self.assertEqual(row["cities"], [])
        self.response.read.return_value = encoded(route)
        row, = await query_cities(self.source, [VIN], MT)
        self.assertEqual(row["cityStays"], [{"city": "南京市", "stayDurationSeconds": None}])

    async def test_invalid_inputs_and_incompatible_gateway(self):
        for month in (202509, "", "2025-09", "999912", "202513", "000001", None):
            with self.subTest(month=month), self.assertRaises(FleetError):
                await query_cities(self.source, [VIN], month)
        for vins in ("abc", [None]):
            with self.subTest(vins=vins), self.assertRaises(FleetError):
                await query_positions(self.source, vins)
        row, = await query_cities(Source("http://localhost/other"), [VIN], MT)
        self.assertEqual(row["status"], "error")
        for path in (FLEET_URI, ROUTE_URI + "?extra=1", LOCATION + "/other", "https://example.org"):
            with self.subTest(path=path), self.assertRaises(FleetError):
                _post(self.source, path, {})
        self.assertEqual(await query_positions(self.source, []), [])
        self.opener.open.assert_not_called()

    async def test_sanitized_errors_and_no_retry(self):
        for error, code in [(URLError(TimeoutError("PRIVATE")), "TIMEOUT"),
                            (HTTPError("http://localhost", 302, "PRIVATE", {}, None), "HTTP_302")]:
            self.opener.open.side_effect = error
            result = await query_cities(self.source, [VIN], MT, self.trace)
            self.assertEqual(result[0]["status"], "error")
            self.assertEqual(result[0]["error"], code)
            self.assertNotIn("PRIVATE", str(self.events) + str(result))
        self.assertEqual(self.opener.open.call_count, 2)
        self.opener.open.side_effect = None
        self.response.read.return_value = json.dumps({"code": 500, "message": "PRIVATE"}).encode()
        result = await query_cities(self.source, [VIN], MT)
        self.assertEqual(result[0]["error"], "API_ERROR_500")
        self.assertNotIn("PRIVATE", str(result))

    async def test_locations_latest_gps_and_regeo_matching(self):
        requested = [*DEMO_VINS[:5], "INVALID", DEMO_VINS[0]]
        a, b, c, d, e = DEMO_VINS[:5]
        first = {"vin": a, "lng02": 121260000, "lat02": 31360000, "gpsTimeStamp": 1735689600}
        last = {"vin": a, "lng02": 120380000, "lat02": 30310000, "gpsTimeStamp": "1735689601000",
                "gpsSpeed": "33.7", "acc": "1", "secret": "PRIVATE"}
        locations = [last, first, dict(first, vin=b), dict(last, vin=c), dict(first, vin=d, lng02=0, lat02=0),
                     dict(first, vin=VIN)]
        places = [{"lonlat": "121.2600,31.36", "ad": {"prov": "上海市", "city": "上海市", "dist": "嘉定区"},
                   "roads": [{"rnm": "示例路", "dir": "东", "dis": 18}]},
                  {"lonlat": "120380000,30310000", "ad": {"city": "杭州市"}, "faddr": "杭州合成地址"}]
        self.response.read.side_effect = [
            json.dumps({"resultCode": "200", "data": json.dumps(locations)}).encode(),
            encoded(places),
        ]
        rows = await query_positions(self.source, requested, self.trace)
        self.assertEqual([r["vin"] for r in rows], requested[:-1])
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "ok", "error", "missing", "error"])
        self.assertEqual([r["error"] for r in rows[3:]], ["INVALID_COORDINATES", None, "INVALID_VIN"])
        self.assertEqual((rows[0]["lng"], rows[0]["lat"]), (120.38, 30.31))
        self.assertEqual(rows[0]["time"], "2025-01-01 08:00:01")
        self.assertEqual(rows[1]["time"], "2025-01-01 08:00:00")
        self.assertEqual((rows[0]["speed"], rows[0]["acc"]), (33.7, 1))
        self.assertIsNone(rows[1]["speed"])
        self.assertEqual([r["address"] for r in rows[:3]], ["杭州合成地址", "上海市嘉定区示例路东18米", "杭州合成地址"])
        self.assertNotIn("PRIVATE", str(rows))
        self.assertNotIn(a, str(self.events))
        self.assertNotIn("120.38", str(self.events))
        self.assertEqual(self.events[-1], ("geo_result", dict(name="vehicle_last_positions", ok=3, missing=1, error=2)))
        loc, regeo = [self.body(call, SOP_GATEWAY) for call in self.opener.open.call_args_list]
        self.assertEqual(set(loc), {"url", "method", "params"})
        self.assertEqual(set(regeo), {"url", "method", "params"})
        self.assertEqual((loc["url"], loc["method"]), (LOCATION, "POST"))
        self.assertEqual((regeo["url"], regeo["method"]), (REGEO, "GET"))
        self.assertEqual(json.loads(loc["params"]), {
            "batchVinRequests": [{"vin": v, "terminalType": 1} for v in (a, b, c, d, e)],
            "fields": ["lng02", "lat02", "gpsTimeStamp", "gpsSpeed", "acc"],
            "latest0200Type": "LATEST_0200_INFO",
        })
        self.assertEqual(json.loads(regeo["params"]), {
            "lonlats": "120.380000,30.310000;121.260000,31.360000", "road": "true",
        })

    async def test_near_origin_placeholder_is_never_reverse_geocoded(self):
        self.response.read.return_value = encoded([
            {"vin": VIN, "lng02": 170000, "lat02": 4321, "gpsTimeStamp": 1735689600},
        ])
        row, = await query_positions(self.source, [VIN], self.trace)
        self.assertEqual((row["status"], row["error"]), ("error", "INVALID_COORDINATES"))
        self.assertIsNone(row["lat"])
        self.assertIsNone(row["lng"])
        self.opener.open.assert_called_once()
        self.assertEqual(self.events[-1][1]["ok"], 0)

    async def test_regeo_does_not_pair_partial_or_mixed_responses_by_index(self):
        loc = encoded([{"vin": v, "lng02": 120000000 + i, "lat02": 30111111}
                       for i, v in enumerate(DEMO_VINS[:2])])
        for reply, expected in [
            (encoded([{"faddr": "甲"}, {"faddr": "乙"}]), ["甲", "乙"]),
            (encoded([{"faddr": "乙"}]), [None, None]),
            (encoded([{"faddr": "甲"}, {"faddr": "乙", "lonlat": "120,30.111111"}]), ["乙", None]),
            (encoded([{"faddr": "坏点", "lonlat": "x,y"}, {"faddr": "乙"}]), [None, None]),
            (URLError("PRIVATE"), [None, None]),
            (b"bad-reply", [None, None]),
        ]:
            self.response.read.side_effect = [loc, reply]
            rows = await query_positions(self.source, list(DEMO_VINS[:2]))
            self.assertEqual([r["address"] for r in rows], expected)
            self.assertTrue(all(r["status"] == "ok" and r["lng"] for r in rows))

    async def test_batch_boundaries_and_per_vehicle_errors(self):
        vins = [f"SYNTH{i:012d}" for i in range(101)]

        def post(source, path, params):
            if path == LOCATION:
                batch = params["batchVinRequests"]
                if len(batch) == 1:
                    raise FleetError("TIMEOUT", "PRIVATE")
                return [{"vin": q["vin"], "lng02": 120000000 + i % 11, "lat02": 30000000}
                        for i, q in enumerate(batch)]
            return [{"lonlat": p, "faddr": "合成地址"} for p in params["lonlats"].split(";")]

        with patch("fleet_agent.geo_workflows._post", side_effect=post) as mock:
            rows = await query_positions(self.source, vins)
            sizes = [c.args[2] for c in mock.call_args_list]
            self.assertEqual(sorted(len(p["batchVinRequests"]) for p in sizes if "batchVinRequests" in p), [1, 100])
            self.assertEqual(sorted(len(p["lonlats"].split(";")) for p in sizes if "lonlats" in p), [1, 10])
        self.assertEqual([r["vin"] for r in rows], vins)
        self.assertTrue(all(r["address"] == "合成地址" for r in rows[:-1]))
        self.assertEqual(rows[-1]["error"], "TIMEOUT")
        self.assertNotIn("PRIVATE", str(rows))

    async def test_demo_aliases_never_access_network(self):
        demo = DemoSource()
        vins = [f"demo-{i}" for i in range(6)]
        cities = await query_cities(demo, vins, MT)
        traditional = await query_positions(demo, vins)
        aliases = await query_positions(demo, list(DEMO_VINS))
        self.assertEqual([r["city"] for r in traditional], [r["city"] for r in aliases])
        self.assertTrue(all(r["status"] == "ok" and r["cities"] for r in cities))
        unavailable, = await query_cities(demo, [vins[0]], "202401")
        self.assertEqual(unavailable["status"], "missing")
        self.opener.open.assert_not_called()

    async def test_parallel_workflows_share_limit_and_preserve_order(self):
        in_flight, peak = 0, 0
        lock = threading.Lock()
        vins = list(DEMO_VINS)

        def post(source, path, params):
            nonlocal in_flight, peak
            with lock:
                in_flight += 1
                peak = max(peak, in_flight)
            try:
                time.sleep(0.02)
                if path == LOCATION:
                    return []
                if params["vin"] == vins[2]:
                    raise FleetError("TIMEOUT", "PRIVATE")
                return {"routeType": "固定路线", "cities": ["南京市"]}
            finally:
                with lock:
                    in_flight -= 1

        with patch("fleet_agent.geo_workflows._post", side_effect=post):
            locations, a, b = await asyncio.gather(
                query_positions(self.source, vins), query_cities(self.source, vins, MT),
                query_cities(self.source, vins[::-1], MT))
        self.assertLessEqual(peak, 4)
        self.assertTrue(all(item["status"] == "missing" for item in locations))
        self.assertEqual([r["vin"] for r in a], vins)
        self.assertEqual(a, b[::-1])
        self.assertEqual(a[2]["error"], "TIMEOUT")
        self.assertEqual(sum(r["status"] == "ok" for r in a), 5)
