import json
import unittest
from unittest.mock import patch

from fleet_agent.source import FleetError, Source, validate_page


TEAM = "示例车队"
MONTHS = ["202501", "202502"]
EMPTY = {"records": 0, "rows": [], "current": 1, "pages": 0, "size": 5, "hasNext": False}
ROW = {"mt": "202501", "teamName": TEAM, "vin": "TEST0", "vehicleAvgMileage1d": 120}
FIRST = {"records": 6, "rows": [dict(ROW, vin=f"TEST{i}") for i in range(5)],
         "current": 1, "pages": 2, "size": 5, "hasNext": True}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.opener = self.enterContext(patch("fleet_agent.source.build_opener")).return_value
        self.response = self.opener.open.return_value.__enter__.return_value
        self.response.status = 200

    def test_direct_and_forward(self):
        params = {"teamName": TEAM, "monthList": MONTHS, "pageNum": 1, "pageSize": 5}
        for uri in (None, "/operation", "https://example.invalid/operation"):
            with self.subTest(uri=uri):
                source = Source("http://localhost/query", 5, uri)
                reply = {"code": 200, "data": EMPTY}
                if uri:
                    reply = json.dumps({"code": "200", "data": json.dumps(EMPTY)})
                self.response.read.return_value = json.dumps(reply).encode()
                self.assertEqual(source.fetch(TEAM, MONTHS, 1), EMPTY)
                request = self.opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                body = json.loads(request.data)
                if uri:
                    key = "uri" if uri == "/operation" else "url"
                    self.assertEqual(set(body), {key, "method", "params"})
                    self.assertEqual(body[key], uri)
                    self.assertEqual(body["method"], "POST")
                    body = json.loads(body["params"])
                self.assertEqual(body, params)

    def test_wrapped_dingtalk_response(self):
        inner = json.dumps({"code": 200, "data": EMPTY})
        for key in ("body", "content", "rawContent"):
            self.response.read.return_value = json.dumps({key: inner}).encode()
            self.assertEqual(Source("http://localhost/query").fetch(TEAM, MONTHS, 1), EMPTY)

    def test_single_month_only_for_dingtalk_fleet_uri(self):
        self.response.read.return_value = json.dumps({"code": 200, "data": EMPTY}).encode()
        path = "/al/flc/driveAgg/getVehicleOperationByUserAndMonth"
        for uri in (None, "/operation", "https://example.invalid" + path, path):
            source = Source("http://localhost/query", 30, uri)
            for months in (MONTHS[:1], MONTHS, MONTHS[1:]):
                with self.subTest(uri=uri, months=months):
                    source.fetch(TEAM, months, 1)
                    body = json.loads(self.opener.open.call_args.args[0].data)
                    if uri:
                        self.assertEqual(body["uri" if uri.startswith("/") else "url"], uri)
                        self.assertEqual(body["method"], "POST")
                        body = json.loads(body["params"])
                    if uri == path and len(months) == 1:
                        self.assertEqual(body, {"teamName": TEAM, "mt": months[0], "pageNum": 1, "pageSize": 20})
                    else:
                        self.assertEqual(body, {"teamName": TEAM, "monthList": months, "pageNum": 1, "pageSize": 30})
                    self.assertEqual(source.page_size, 30)

    def test_missing_month_is_not_an_empty_result(self):
        self.response.read.return_value = json.dumps(
            {"code": 500, "message": "数据未处理完成，缺少月份：202502"}
        ).encode()
        with self.assertRaises(FleetError) as error:
            Source("http://localhost/query").fetch(TEAM, MONTHS, 1)
        self.assertEqual(error.exception.code, "DATA_NOT_READY")


class PageTests(unittest.TestCase):
    def test_empty_first_page(self):
        self.assertEqual(validate_page(EMPTY, TEAM, MONTHS, 1, 5, None, set()), (0, []))

    def test_reject_invalid_page_without_partially_updating_seen(self):
        for code, patch_data in (
            ("PAGE_INCOMPLETE", {"rows": FIRST["rows"][:-1]}),
            ("PAGE_MISMATCH", {"current": 2}),
            ("HAS_NEXT_MISMATCH", {"hasNext": False}),
            ("DUPLICATE_ROW", {"rows": FIRST["rows"][:-1] + [ROW]}),
            ("TEAM_MISMATCH", {"rows": FIRST["rows"][:-1] + [dict(ROW, teamName="其他车队")]}),
            ("INVALID_ROW", {"rows": FIRST["rows"][:-1] + [dict(ROW, mt="202503")]}),
        ):
            with self.subTest(code=code):
                seen = set()
                with self.assertRaises(FleetError) as error:
                    validate_page(FIRST | patch_data, TEAM, MONTHS, 1, 5, None, seen)
                self.assertEqual(error.exception.code, code)
                self.assertFalse(seen)

    def test_same_vin_only_allowed_in_distinct_months(self):
        seen = set()
        total, rows = validate_page(FIRST, TEAM, MONTHS, 1, 5, None, seen)
        last = dict(FIRST, current=2, hasNext=False, rows=[ROW])
        with self.assertRaises(FleetError) as error:
            validate_page(last, TEAM, MONTHS, 2, 5, total, seen)
        self.assertEqual(error.exception.code, "DUPLICATE_ROW")
        last["rows"] = [dict(ROW, mt=202502, teamId=7, extra="保留字段")]
        _, tail = validate_page(last, TEAM, MONTHS, 2, 5, total, seen)
        self.assertEqual(len(rows + tail), total)
        self.assertEqual(tail, [dict(ROW, mt="202502", teamId="7", extra="保留字段")])
