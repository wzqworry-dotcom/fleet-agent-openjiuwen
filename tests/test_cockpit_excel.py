"""在内存内验证驾驶舱工作表的统计口径、脱敏和 Excel 字符串写入。"""
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fleet_agent.benchmark import compare_network, snapshot
from fleet_agent.cockpit import build_cockpit
from fleet_agent.demo import DemoSource
from fleet_agent.excel_report import create_report
from fleet_agent.skill_analysis import analyze
from fleet_agent.summary import summarize


def dataset(empty=False):
    months = ["202509", "202510", "202511"]
    demo = DemoSource()
    demo.page_size = 30
    rows = [] if empty else demo.fetch("示例车队", months, 1)["rows"]
    n = len(rows)
    payload = dict(teamName="示例车队", rows=rows, monthList=months, complete=True,
                   expectedCount=n, actualCount=n, totalRecords=n)
    summary = summarize(payload)
    analysis, _ = analyze(payload, "示例车队", months)
    network = compare_network(snapshot(summary), months)
    positions = [
        dict(vin="demo-0", status="ok", city="长沙市", province="湖南省", district="芙蓉区",
             address="具体路123号", time="2025-10-11 10:11:12", lng=112.991234, lat=28.123456),
        dict(vin="demo-1", status="error"),
    ]
    cities = [
        dict(vin="demo-0", month="202510", status="ok", routeType="固定路线",
             cities=["武汉市", "武汉市"]),
        dict(vin="demo-1", month="202510", status="missing"),
    ]
    with patch("fleet_agent.cockpit._position_cutoff", return_value="2025-11-01 00:00:00"):
        cockpit = build_cockpit(summary, rows, positions, cities, month="202510")
    return analysis, network, cockpit


def export(analysis, network, cockpit):
    output = BytesIO()
    create_report(output, analysis, network, [], cockpit=cockpit)
    return ZipFile(output)


def read_cells(book, sheet):
    strings = ET.fromstring(book.read("xl/sharedStrings.xml"))
    labels = ["".join(s.itertext()) for s in strings.findall("{*}si")]
    rows = ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml"))
    result = {}
    for cell in rows.findall(".//{*}c"):
        content = cell.findtext("{*}v")
        result[cell.get("r")] = labels[int(content)] if cell.get("t") == "s" else content
    return result


class CockpitExcelTests(TestCase):
    def test_city_totals_and_actionable_alerts_without_private_locations(self):
        with export(*dataset()) as book:
            names = ET.fromstring(book.read("xl/workbook.xml")).findall(".//{*}sheet")
            self.assertEqual(len(names), 11)
            self.assertEqual([s.get("name") for s in names[-2:]], ["10-经营异常核查", "11-车辆城市分布"])
            overview = book.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn("10-经营异常核查", overview)
            self.assertIn("11-车辆城市分布", overview)
            alerts = read_cells(book, 10)
            self.assertIn("车队", alerts.values())
            self.assertIn("单车", alerts.values())
            self.assertIn("优先核查", alerts.values())
            self.assertIn("末次定位距查询时超过 24 小时。", alerts.values())
            self.assertIn("同月末次定位城市未在该车固定路线的常跑城市中出现。", alerts.values())
            self.assertIn("扩大 20 公里", "".join(s for s in alerts.values() if s))
            cities = read_cells(book, 11)
            self.assertEqual([cities[k] for k in ("A5", "B5", "C5")], ["长沙市", "1", "0"])
            self.assertEqual([cities[k] for k in ("A6", "B6", "C6")], ["武汉市", "0", "1"])
            self.assertEqual([cities[k] for k in ("A10", "D10", "E10", "F10", "G10", "H10", "I10", "J10")],
                             ["车辆001", "长沙市", "固定路线", "武汉市", "8", "180", "26", "3"])
            self.assertEqual([cities[k] for k in ("D11", "F11", "D12")], ["查询失败", "暂无数据", "未查询"])
            xml = "".join(book.read(path).decode() for path in book.namelist() if path.endswith((".xml", ".rels")))
            for secret in ("demo-", "2025-10-11", "10:11:12", "112.991234", "28.123456",
                           "具体路123号", "湖南省", "芙蓉区", 'TargetMode="External"'):
                self.assertNotIn(secret, xml)

    def test_no_formulas_and_only_vehicle_aliases(self):
        analysis, network, cockpit = dataset()
        cockpit["fleet"][0].update(id="TSTFLEET000000001", car="=1+1")
        cockpit["alerts"][0].update(id="TSTFLEET000000001", advice="=2+2")
        with export(analysis, network, cockpit) as book:
            for sheet, value in [(10, "=2+2"), (11, "=1+1")]:
                page = ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml"))
                self.assertIsNone(page.find(".//{*}f"))
                self.assertIn(value, read_cells(book, sheet).values())
            self.assertNotIn("TSTFLEET000000001", book.read("xl/sharedStrings.xml").decode())

    def test_invalid_city_is_not_exported_or_counted_as_zero(self):
        analysis, network, cockpit = dataset()
        cockpit["fleet"][0]["position"]["city"] = "芙蓉区具体路三号"
        cockpit["fleet"][0]["cities"].extend(["112.991234,28.123456", "TSTFLEET000000001"])
        with export(analysis, network, cockpit) as book:
            cells = read_cells(book, 11)
            self.assertEqual([cells[k] for k in ("A5", "B5", "C5")], ["武汉市", None, "1"])
            self.assertIn("城市未知", cells.values())
            for value in ("芙蓉区", "112.991234", "TSTFLEET000000001"):
                self.assertNotIn(value, book.read("xl/sharedStrings.xml").decode())

    def test_empty_and_inconsistent_cockpit(self):
        analysis, network, cockpit = dataset(empty=True)
        with export(analysis, network, cockpit) as book:
            self.assertIn("本月没有车辆记录，无法判断运营情况。", read_cells(book, 10).values())
            self.assertIn("本月没有车辆记录。", read_cells(book, 11).values())
        for difference in [dict(month="202512"), dict(records=1), dict(months=["202510"])]:
            with self.assertRaises(ValueError):
                create_report(BytesIO(), analysis, network, [], cockpit={**cockpit, **difference})
