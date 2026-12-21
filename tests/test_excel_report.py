"""在内存中核验迁移后的九页 Excel，确保公式缓存、图表和脱敏规则有效。"""
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fleet_agent.benchmark import compare_network, snapshot
from fleet_agent.excel_report import create_report
from fleet_agent.skill_analysis import analyze
from fleet_agent.summary import summarize


def fixture(empty=False):
    months = ["202509", "202510", "202511"]
    rows = [] if empty else [
        dict(mt=month, vin="PRIVATE_VIN", teamId="PRIVATE_ID", dealerCode="PRIVATE_DEALER",
             carType="牵引", energyType="燃油", vehicleAvgMileage1d=km, vehicleOperationDayCnt1m=15,
             avgMileage1d=202, lowOperationRatioPct=10, teamAvgMileage1d=km, teamAvgMileage12m=4500,
             teamLowOperationRatioPct=rate, teamLowOperationChangePp=2, teamOperationDayAvg1m=15,
             teamEnergy100km1m=26.5, teamEnergy100km12m=28, teamMileageMomPct=3, teamOperationDaysMomPct=-2)
        for month, km, rate in zip(months, [200, 180], [15, 0])
    ]
    n = len(rows)
    payload = dict(teamName="示例车队", monthList=months, rows=rows, complete=True,
                   expectedCount=n, actualCount=n, totalRecords=n)
    analysis, _ = analyze(payload, "示例车队", months)
    return analysis, compare_network(snapshot(summarize(payload)), months)


def cell(book, sheet, address):
    xml = ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml"))
    return xml.find(f".//{{*}}c[@r='{address}']")


class ExcelReportTests(unittest.TestCase):
    def test_native_charts_cached_formulas_and_aliases(self):
        buffer = BytesIO()
        create_report(buffer, *fixture(), ["核对维修记录。", "=2+2"])
        with ZipFile(buffer) as book:
            self.assertIsNone(book.testzip())
            root = ET.fromstring(book.read("xl/workbook.xml"))
            sheets = [s.attrib["name"] for s in root.findall(".//{*}sheet")]
            self.assertEqual(len(sheets), 9)
            self.assertEqual(sheets[6:8], ["07-全网对标", "08-诊断建议"])
            charts = [p for p in book.namelist() if p.startswith("xl/charts/chart")]
            self.assertEqual(len(charts), 7)
            for chart in charts:
                self.assertIsNotNone(ET.fromstring(book.read(chart)).find(".//{*}numCache"))
            xml = "".join(book.read(p).decode() for p in book.namelist() if p.endswith((".xml", ".rels")))
            for token in ("PRIVATE_", 'TargetMode="External"', "#REF!", "#DIV/0!", "<f>2+2</f>"):
                self.assertNotIn(token, xml)
            for token in ("分组01", "核对维修记录。", "202511", "整月无记录", "=2+2"):
                self.assertIn(token, xml)
            # 末月缺数，月均值排除空白，保留 0% 的有效占比。H8 的差值为百分点。
            for sheet, address, expected in [(1, "F6", 190), (1, "L6", 0.075), (2, "C9", 190),
                                             (7, "H5", -2), (7, "H8", 5), (7, "H12", -10)]:
                with self.subTest(sheet=sheet, address=address):
                    c = cell(book, sheet, address)
                    self.assertIsNotNone(c.find("{*}f"))
                    self.assertAlmostEqual(float(c.findtext("{*}v")), expected)
            self.assertIsNone(cell(book, 2, "C8").find("{*}v"))
            self.assertIsNone(cell(book, 7, "H6").find("{*}v"))

    def test_empty_and_mismatched_data(self):
        analysis, network = fixture(empty=True)
        buffer = BytesIO()
        create_report(buffer, analysis, network, [])
        with ZipFile(buffer) as book:
            self.assertFalse(any(p.startswith("xl/charts/") for p in book.namelist()))
            self.assertIn("未查到可对标分组", book.read("xl/sharedStrings.xml").decode())
        with self.assertRaises(ValueError):
            create_report(BytesIO(), analysis, dict(network, monthList=["202509"]), [])
