"""运行 python -m fleet_agent --help 查看用法。"""
import argparse
import asyncio
import json
import logging
import re
import sys
from datetime import datetime
from io import BytesIO
from pathlib import Path

from .source import FleetError, Source

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "fleet.local.json"


def load_source(path: Path) -> Source:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        return Source(config["url"], config.get("pageSize", 30), config.get("forwardUri"))
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        raise FleetError("CONFIG_INVALID", "请检查 fleet.local.json，或用 --demo 运行离线示例。") from None


def show(summary):
    print(f"{summary['teamName']}  ·  {', '.join(summary['monthList'])}")
    print(f"共 {summary['processedRecords']} 条车辆月记录，去重 {summary['distinctVins']} 台，"
          f"{summary['groupCount']} 个分组。")
    print("月份 | 车型 | 能源 | 车辆数 | 日均里程(km) | 车均运营天数 | 百公里能耗 | 车队低运营占比 | 日均里程较上月差(km)")
    # 仅在组内只有一个车队且全部车辆已映射时，显示对应的上游车队指标。
    rates = {(b["mt"], b["carType"], b["energyType"]): b["metrics"].get("lowPct")
             for b in summary["teamBenchmarks"]}
    for monthly in summary["monthly"]:
        if not monthly["vinCount"]:
            print(monthly["mt"], "本次查询无匹配记录")
    for group in summary["groups"]:
        means = group["sampleMean"]
        delta = group["sampleDeltaVsPrevious"]
        rate = rates.get((group["mt"], group["carType"], group["energyType"]))
        low = (f"{rate:g}%" if group["teamIdCount"] == 1 and group["unmappedVins"] == 0
               and rate is not None and 0 <= rate <= 100 else "—")
        print(" | ".join(map(str, [
            group["mt"], group["carType"], group["energyType"], group["vinCount"],
            means.get("dailyKm", "—"), means.get("days", "—"), means.get("energy1m", "—"),
            low, delta.get("dailyKm", "—"),
        ])))
    print("低运营占比取自车队基准，里程、天数、能耗为样本均值。— 表示无法有效比较或取值。详见 --json。")


def save_reports(answer, workbook, path):
    """CLI 管理文件位置，模型及工具只产生本轮内容。永不覆盖已有文件。"""
    excel_path = path.with_suffix(".xlsx")
    if workbook and excel_path.exists():
        raise FleetError("REPORT_WRITE", "同名 Excel 已存在，本轮未写入文件。请更换报告名称。")
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("x", encoding="utf-8") as fp:
            fp.write(answer)
    except OSError:
        raise FleetError("REPORT_WRITE", "报告已显示。文件已存在或目录不可写，未另存。") from None
    print(f"报告已保存至 {path}", file=sys.stderr)
    if workbook:
        try:
            from .excel_report import create_report
            with BytesIO() as stream:
                create_report(stream, *workbook)
                with excel_path.open("xb") as fp:
                    fp.write(stream.getbuffer())
        except Exception as exc:
            raise FleetError("EXCEL_WRITE", f"已保留 Markdown，Excel 写入失败（{type(exc).__name__}）。") from None
        print(f"Excel 已保存至 {excel_path}", file=sys.stderr)


async def run_dialogue(args, source, trace):
    from .agent import conversation

    async with conversation(source, local=args.local, demo=args.demo, trace=trace) as dialog:
        if args.chat:
            name = "本地规则联调" if args.local else "DeepSeek"
            print(f"车队运营分析 · {name} · 可追问“跟全网比呢？”或“生成综合诊断报告” · /reset 清空会话 · /exit 退出", file=sys.stderr)
        suppress_files = args.no_save
        while True:
            if args.chat:
                try:
                    query = input("你 > ").strip()
                except EOFError:
                    return
                if query in ("/exit", "/quit", "退出"):
                    return
                if not query:
                    continue
            else:
                query = args.ask
            try:
                if args.chat and query == "/reset":
                    await dialog.reset()
                    suppress_files = args.no_save
                    print("已清空对话和对标缓存。请重新提供车队和月份。", file=sys.stderr)
                    continue
                # 缺条件时将本次“不保存”要求保留到补问结束。
                suppress_files |= bool(re.search(r"只看结论|只要结论|仅看结论|不(?:用|要|必)?保存|无需保存|不生成文件", query))
                answer = await dialog.ask(query)
                print(answer)
                if dialog.summary is not None and not suppress_files:
                    folder = DEFAULT_CONFIG.parent / "outputs"
                    path = args.report or folder / datetime.now().strftime("fleet-%Y%m%d-%H%M%S-%f.md")
                    save_reports(answer, dialog.workbook, path)
                if dialog.selected:
                    suppress_files = args.no_save
            except FleetError as exc:
                suppress_files = args.no_save
                if not args.chat:
                    raise
                print(f"[{exc.code}] {exc}", file=sys.stderr)
            if not args.chat:
                return


def main():
    parser = argparse.ArgumentParser(description="用 openJiuwen 运行车队单月及多月运营分析、全网对标和综合诊断")
    parser.add_argument("--team-name", "--team_name", help="完整车队名称")
    period = parser.add_mutually_exclusive_group()
    period.add_argument("--months", "--monthList", help="已结束月份，例如 202609,202610,202611")
    period.add_argument("--mt", help="单个已结束月份，例如 202609")
    parser.add_argument("--dealer-code", default="", help="可选，单独提取该经销商的基准")
    parser.add_argument("--config", type=Path, help="本地服务配置路径")
    parser.add_argument("--demo", action="store_true", help="改用合成车队数据，配合 --local 可完全离线联调")
    parser.add_argument("--trace", action="store_true", help="在标准错误中显示节点进度，省略车辆明细")
    parser.add_argument("--json", action="store_true", help="按钉钉结束节点格式输出完整 JSON")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ask", metavar="问题", help="一次自然语言查询并生成 Markdown 分析报告")
    mode.add_argument("--chat", action="store_true", help="多轮对话，支持补充月份或车队")
    parser.add_argument("--local", action="store_true", help="使用本地规则模拟模型接口，不访问 DeepSeek")
    save = parser.add_mutually_exclusive_group()
    save.add_argument("--report", type=Path, help="单次提问的 Markdown 路径，综合诊断同时生成同名 .xlsx")
    save.add_argument("--no-save", action="store_true", help="仅显示分析结果，不生成报告文件")
    args = parser.parse_args()
    if args.mt is not None:
        if not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", args.mt):
            parser.error("--mt 只接受单个 YYYYMM 月份。多月请使用 --months。")
        args.months = args.mt
    natural = args.ask is not None or args.chat
    if args.report and (args.ask is None or args.report.suffix.lower() != ".md" or args.report.exists()):
        parser.error("--report 仅用于 --ask，需要一个不存在的 .md 文件路径。")
    if args.local and not natural:
        parser.error("--local 请配合 --ask 或 --chat 使用。")
    if natural and (args.json or args.team_name or args.months or args.dealer_code):
        parser.error("自然语言模式请在问题中提供查询条件，不能同时使用结构化参数。")
    if args.demo and any(x is not None for x in (args.config, args.team_name, args.months)):
        parser.error("--demo 使用固定示例，请勿同时指定接口或车队月份。")
    if not natural and not args.demo and not (args.team_name and args.months):
        parser.error("请提供 --team-name 和月份（--mt 或 --months），或使用 --demo。")

    def progress(event, data):
        print(f"[{event}] " + " ".join(f"{k}={v}" for k, v in data.items()), file=sys.stderr)

    try:
        if args.demo:
            from .demo import DemoSource
            source = DemoSource()
            team, months = "离线示例车队", "202509,202510,202511"
        else:
            source = load_source(args.config or DEFAULT_CONFIG)
            team, months = args.team_name, args.months

        # 仅在本 CLI 进程降低 SDK 日志级别，保证标准输出可直接解析。
        logging.disable(logging.CRITICAL if natural else logging.INFO)
        from openjiuwen.core.common.logging.log_config import configure_log_config
        configure_log_config({"level": "WARNING", "output": ["console"],
                              "interface_output": ["console"], "performance_output": ["console"]})
        if natural:
            asyncio.run(run_dialogue(args, source, progress if args.trace else (lambda *_: None)))
            return 0
        from .workflow import compare

        result = asyncio.run(compare(source, team, months, dealer_code=args.dealer_code,
                                     trace=progress if args.trace else None))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            show(result["车辆运营汇总"])
        return 0
    except FleetError as exc:
        print(f"[{exc.code}] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
