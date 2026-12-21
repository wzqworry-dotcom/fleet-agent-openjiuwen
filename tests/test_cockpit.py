"""驾驶舱使用合成样本，校验统计口径与异常依据。"""
import json
import unittest
from unittest.mock import patch

from fleet_agent.benchmark import compare_network, snapshot
from fleet_agent.cockpit import build_cockpit, build_vehicle_lookup
from fleet_agent.demo import DemoSource
from fleet_agent.source import FleetError
from fleet_agent.summary import summarize

MONTHS = ["202509", "202510", "202511"]


class CoverageTests(unittest.TestCase):
    def test_disjoint_sources_and_near_origin_are_not_a_matching_vehicle(self):
        vehicles = ["SYNTH000000000001", "SYNTH000000000002"]
        points = [dict(vin=vehicles[1], status="ok", lat=.003, lng=.1, city="占位",
                       time="2025-11-03 09:00:00"),
                  dict(vin=vehicles[0], status="ok", lat=30., lng=120., city="甲市",
                       time="2025-11-03 09:00:00")]
        routes = [dict(vin=vehicles[1], month="202511", status="ok", cities=["乙市"],
                       routeType="固定路线")]
        b = build_vehicle_lookup(vehicles, points, routes, "202511")
        a, c = b["fleet"]
        self.assertEqual((a["position"]["status"], a["cityStatus"]), ("ok", "unqueried"))
        self.assertEqual((c["position"]["status"], c["cityStatus"]), ("error", "ok"))
        self.assertIsNone(c["position"]["lng"])
        self.assertIsNone(c["position"]["lat"])
        self.assertEqual(c["alerts"], 0)
        self.assertNotIn("check_city", [i["code"] for i in b["alerts"]])


def rows(months=MONTHS):
    source = DemoSource()
    source.page_size = 30
    return source.fetch("测试车队", months, 1)["rows"]


def summary(records, months=MONTHS):
    n = len(records)
    return summarize(dict(teamName="测试车队", rows=records, monthList=months,
                          expectedCount=n, actualCount=n, totalRecords=n, complete=True))


class CockpitTests(unittest.TestCase):
    def test_totals_groups_aliases_and_gap_change(self):
        records = rows()
        data = summary(records)
        result = build_cockpit(data, list(reversed(records)), month="202510")
        self.assertEqual((result["month"], result["records"], result["vehicles"]), ("202510", 18, 6))
        self.assertEqual(result["monthly"][1], dict(month="202510", vehicles=6, days=10.5, dailyKm=182.5,
                                                    short=2, unknown=0))
        self.assertEqual([g["metrics"] for g in result["groups"]],
                         [g["metrics"] for g in compare_network(snapshot(data), MONTHS)["groups"]])
        self.assertEqual([v["id"] for v in result["fleet"]], [f"车辆{i:03d}" for i in range(1, 7)])
        self.assertEqual(len(result["alerts"]), 4)
        self.assertEqual([a["level"] for a in result["alerts"]], ["high", "high", "medium", "medium"])
        self.assertTrue(all(a["month"] == "202510" and a["advice"] for a in result["alerts"]))
        fleet = [a for a in result["alerts"] if a["scope"] == "fleet"]
        self.assertTrue(all(a["id"] is None for a in fleet))
        self.assertIn("扩大 20 公里", fleet[0]["evidence"])
        self.assertIn("自然上月未出现同向偏差", fleet[1]["evidence"])
        self.assertEqual(sum(v["alerts"] for v in result["fleet"]), 2)
        self.assertEqual([a["code"] for a in build_cockpit(data, records)["alerts"]], ["short_days"] * 2)

    def test_first_or_nonconsecutive_months_no_persistence(self):
        months = ["202509", "202511"]
        records = rows(months)
        for r in records:
            r["avgMileage1d"] = 250
        for month in months:
            result = build_cockpit(summary(records, months), records, month=month)
            self.assertTrue(result["alerts"])
            for a in result["alerts"]:
                self.assertEqual(a["level"], "medium")
                self.assertNotIn("上月", a["evidence"])
                self.assertNotIn("连续", a["evidence"])

    def test_cross_year_recurrence(self):
        records = rows()[:3]
        new = [dict(r, mt="202601", avgMileage1d=216) for r in records]
        old = [dict(r, mt="202512", avgMileage1d=220) for r in records]
        result = build_cockpit(summary(old + new, ["202512", "202601"]), old + new)
        self.assertEqual([a["level"] for a in result["alerts"]], ["high"] * 3)
        self.assertIn("缩小 4 公里", result["alerts"][0]["evidence"])

    def test_empty_and_incomplete_input(self):
        for records in ([], rows()[:6]):
            result = build_cockpit(summary(records), records)
            self.assertFalse(result["alerts"])
            self.assertFalse(result["fleet"])
            self.assertIsNone(result["monthly"][-1]["dailyKm"])
        records, data = rows(), summary(rows())
        for partial in [records[:2], records + records[:1], [dict(records[0], teamName="未知车队"), *records[1:]]]:
            with self.assertRaises(FleetError):
                build_cockpit(data, partial)
        with self.assertRaises(FleetError):
            build_cockpit(data, records, month="202512")

    def test_zero_unknown_and_different_sample_weights(self):
        records = rows()[:4]
        records[0].update(vehicleOperationDayCnt1m=0, vehicleAvgMileage1d=None)
        records[1].update(vehicleOperationDayCnt1m=None, vehicleAvgMileage1d=0)
        records[2].update(vehicleOperationDayCnt1m=10, vehicleAvgMileage1d=40)
        records[3].update(vehicleOperationDayCnt1m=11, vehicleAvgMileage1d=80)
        result = build_cockpit(summary(records), records, month="202509")
        self.assertEqual(result["monthly"][0], dict(month="202509", vehicles=4, days=7, dailyKm=40,
                                                   short=1, unknown=1))
        self.assertEqual(result["fleet"][0]["alerts"], 1)
        self.assertEqual(result["fleet"][1]["alerts"], 0)
        self.assertEqual(result["alerts"][0]["level"], "high")
        self.assertEqual(result["alerts"][0]["id"], "车辆001")

    def test_metric_boundaries_and_conflicting_values(self):
        records = rows()[:3]
        for row in records:
            row.update(avgMileage1d=206, operationDayAvg1m=9.5, lowOperationRatioPct=13,
                       energy100km1m=20, vehicleEnergy100km1m=21)
        def network_codes():
            result = build_cockpit(summary(records), records, month="202509")
            return {a["code"] for a in result["alerts"] if a["scope"] == "fleet"}
        self.assertEqual(network_codes(), {"network_dailyKm", "network_days", "network_lowPct", "network_energy1m"})
        records[0].update(avgMileage1d=250, operationDayAvg1m=12, teamLowOperationRatioPct=80)
        for row in records:
            row.update(energy100km1m=0)
        self.assertEqual(network_codes(), set())

    def test_peer_baselines_minimum_samples_and_no_cross_energy_pooling(self):
        records = rows()[:3]
        for row in records:
            row.update(vehicleAvgMileage1d=200, vehicleEnergy100km1m=20)
        records[0].update(vehicleAvgMileage1d=160, vehicleEnergy100km1m=23)
        def checks():
            result = build_cockpit(summary(records), records, month="202509")
            return [a for a in result["alerts"] if a["code"].startswith("peer_")]
        alerts = checks()
        self.assertEqual([a["code"] for a in alerts], ["peer_dailyKm", "peer_energy1m"])
        self.assertTrue(all(a["id"] == "车辆001" for a in alerts))
        self.assertIn("中位数 20", alerts[1]["evidence"])
        records[2].update(energyType="纯电")
        self.assertFalse(checks())
        records[2].update(energyType="燃油", vehicleEnergy100km1m=None)
        self.assertEqual([a["code"] for a in checks()], ["peer_dailyKm"])

    def test_location_and_cities_whitelist_join(self):
        records = rows()
        instrument = dict(vin="demo-1", status="ok", city="长沙市", time="2025-11-17 09:00:00",
                          lng=112.9, lat=28.2, speed=0, acc=0, address="PRIVATE", token="SECRET")
        routes = dict(vin="DEMO-1", month="202511", status="ok", routeType="固定路线",
                      cities=["武汉市", "武汉市", "长沙县"], error="PRIVATE", cityStays=[
                          dict(city="武汉市", stayDurationSeconds=3600),
                          dict(city="武汉市", stayDurationSeconds=3600),
                          dict(city="长沙县", stayDurationSeconds=None)])
        result = build_cockpit(summary(records), records, [instrument], [routes])
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        for token in ("demo", "DEMO", "PRIVATE", "SECRET", "address", "dealer", "teamId", '"vin"'):
            self.assertNotIn(token, encoded)
        self.assertEqual(result["fleet"][0]["position"]["status"], "unqueried")
        self.assertEqual(result["fleet"][0]["cityStatus"], "unqueried")
        car = result["fleet"][1]
        self.assertEqual(car["cities"], ["武汉市", "长沙县"])
        self.assertEqual([s["stayDurationSeconds"] for s in car["cityStays"]], [3600, None])
        self.assertEqual(car["position"]["acc"], 0)
        self.assertEqual(car["position"]["time"], instrument["time"])
        self.assertIn("check_city", [a["code"] for a in result["alerts"]])
        self.assertIn("stale_position", [a["code"] for a in result["alerts"]])
        for args in (dict(routeType="非固定路线"), dict(month="202510"), dict(cities=["长沙"])):
            data = build_cockpit(summary(records), records, [instrument], [dict(routes, **args)])
            self.assertNotIn("check_city", [a["code"] for a in data["alerts"]])
        data = build_cockpit(summary(records), records, [dict(instrument, time="2025-12-01 00:00:00")], [routes])
        self.assertNotIn("check_city", [a["code"] for a in data["alerts"]])

    def test_malformed_or_unavailable_geo_is_not_an_operational_alert(self):
        records = rows()
        pos = [dict(vin="demo-2", status="ok", lat=float("nan"), lng=90),
               dict(vin="demo-3", status="missing", lat=11, lng=22),
               dict(vin="demo-4", status="ok", lat=20, lng=91),
               dict(vin="demo-4", status="ok", lat=21, lng=91)]
        cities = [dict(vin="demo-3", status="error", month="202511", cities=["长沙"])]
        data = build_cockpit(summary(records), records, pos, cities)
        self.assertEqual([v["position"]["status"] for v in data["fleet"][2:]],
                         ["error", "missing", "error", "unqueried"])
        self.assertTrue(all(v["position"]["lat"] is None for v in data["fleet"]))
        self.assertEqual(data["fleet"][3]["cityStatus"], "error")
        self.assertEqual([v["alerts"] for v in data["fleet"][2:]], [0, 0, 0, 0])
        json.dumps(data, allow_nan=False)

    @patch("fleet_agent.cockpit._position_cutoff", return_value="2025-11-30 10:00:00")
    def test_lookup_order_dedup_no_operations_and_cutoff(self, _):
        vins = ["TSTFLEET000000003", "tstfleet000000002", "TSTFLEET000000002", "TSTFLEET000000001"]
        position = dict(vin=vins[1], status="ok", city="广州", time="2025-11-30 09:59:59", lat=23, lng=113)
        other = dict(position, vin=vins[0], time="2025-11-30 10:00:00", city="武汉")
        dashboard = build_vehicle_lookup(vins, [position, other], None, "")
        self.assertEqual((dashboard["records"], dashboard["vehicles"]), (0, 3))
        self.assertEqual((dashboard["months"], dashboard["monthly"], dashboard["groups"]), ([], [], []))
        self.assertEqual([a["code"] for a in dashboard["alerts"]], ["stale_position"])
        self.assertEqual(dashboard["alerts"][0]["id"], "车辆002")
        self.assertEqual([r["position"]["city"] for r in dashboard["fleet"]], ["武汉", "广州", None])
        for row in dashboard["fleet"]:
            self.assertTrue(all(row[field] is None for field in ("car", "energy", "dailyKm", "days", "energy1m")))
        self.assertNotIn("TSTFLEET", json.dumps(dashboard).upper())

    def test_manual_city_lookup_without_positions(self):
        routes = [dict(vin="demo-0", month="202511", status="ok", routeType="固定路线",
                       cities=["长沙", "长沙"])]
        dashboard = build_vehicle_lookup(["demo-0"], None, routes, "202511")
        self.assertEqual(dashboard["months"], ["202511"])
        self.assertEqual(dashboard["fleet"][0]["cities"], ["长沙"])
        self.assertEqual(dashboard["fleet"][0]["position"]["status"], "unqueried")
        self.assertFalse(dashboard["alerts"])
        self.assertNotIn("24 小时", "".join(dashboard["rules"]))
