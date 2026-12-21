"""完全离线的合成数据。仅替换 HTTP 取数，分页、核验和指标计算与联调共用同一张图。"""


class DemoSource:
    page_size = 5

    def fetch(self, team, months, page):
        rows = []
        for month, mileage in zip(("202509", "202510", "202511"), (200, 180, 220)):
            if month not in months:
                continue
            for i in range(6):
                rows.append({
                    "mt": month, "vin": f"demo-{i}", "teamName": team, "teamId": "demo",
                    "carType": "牵引" if i < 3 else "载货", "energyType": "燃油",
                    "vehicleAvgMileage1d": mileage + i, "vehicleOperationDayCnt1m": 8 + i,
                    "vehicleEnergy100km1m": 26 + i / 10, "vehicleAvgMileage12m": 4100 + i,
                    "vehicleEnergy100km12m": 27, "avgMileage1d": 202, "dealerCode": "D01",
                    "teamAvgMileage1d": mileage + (1 if i < 3 else 4),
                    "teamAvgMileage12m": 4100 if i < 3 else 4300,
                    "teamOperationDayAvg1m": 9 if i < 3 else 12,
                    "teamEnergy100km1m": 26.1 if i < 3 else 26.4,
                    "teamEnergy100km12m": 27,
                    "teamLowOperationRatioPct": 15 if i < 3 else 5,
                    "dealerAvgMileage1d": 210,
                })
        size = self.page_size
        pages = (len(rows) + size - 1) // size
        return {"records": len(rows), "pages": pages, "size": size, "hasNext": page < pages,
                "current": page, "rows": rows[(page - 1) * size:page * size]}
