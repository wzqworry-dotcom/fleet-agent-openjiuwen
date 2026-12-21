"""仅供 --local 联调。模拟 Chat Completions 的工具调用协议，不进行大模型推理。"""
import json
import secrets
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

from .local_parse import local_intent, parse


def _history(messages):
    """从最近一个有工具回传的调用恢复参数，保留此后尚未补全的追问。"""
    completed = set()
    users = []
    for message in reversed(messages):
        if message["role"] == "user":
            users.append(message["content"])
        elif message["role"] == "tool" and message.get("tool_call_id"):
            completed.add(message["tool_call_id"])
        elif message["role"] == "assistant":
            for call in message.get("tool_calls") or []:
                func = call["function"]
                if (call.get("id") in completed
                        and func["name"] in ("fleet_monthly_comparison", "fleet_network_benchmark", "fleet_diagnosis")):
                    return users[::-1], func["name"], json.loads(func["arguments"])
    return users[::-1], "", {}


def respond(body, today):
    messages = body["messages"]
    last = messages[-1]
    if last["role"] == "tool":
        # 可验证工具回传确实发生，数值分析由本地报告模块从原始汇总计算。
        if "fleet-direct" in last["content"]:
            answer = "诊断数据已核验。"
        elif "metric" in last["content"] and "monthList" in last["content"]:
            answer = "已收到全网对标结果。"
        else:
            answer = "已收到分组汇总。" if "processedRecords" in last["content"] else "未取得完整汇总。"
        return {"role": "assistant", "content": answer}
    if last["role"] != "user":
        raise ValueError("缺少用户消息")
    users, previous_tool, previous = _history(messages)
    if previous and any(p in users[-1] for p in ("整个查询期间", "刚才那几个月", "原始查询范围")):
        for m in messages:
            if m["role"] == "system" and "原始查询范围 " in m["content"]:
                scope = m["content"].split("原始查询范围 ", 1)[1].split("。", 1)[0]
                previous["monthList"] = scope.split(",")
                break
    params, question = parse(users, today, previous=previous)
    if params is None:
        return {"role": "assistant", "content": question}
    name, metric = local_intent(users, previous_tool, previous.get("metric", "all"))
    if metric:
        params["metric"] = metric
    tool = next(t["function"] for t in body["tools"] if t["function"]["name"] == name)
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": "call_" + uuid4().hex, "type": "function",
        "function": {"name": tool["name"], "arguments": json.dumps(params, ensure_ascii=False)},
    }]}


@contextmanager
def local_endpoint(today, trace):
    """仅绑定本机随机端口，使用一次性占位令牌，禁止携带在线密钥。"""
    token = secrets.token_hex(20)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/chat/completions" or self.headers.get("Authorization") != "Bearer " + token:
                self.send_error(403)
                return
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 4_000_000:
                    raise ValueError()
                body = json.loads(self.rfile.read(size))
                message = respond(body, today)
                reason = "tool_calls" if message.get("tool_calls") else "stop"
                trace("local_model", {"role": body["messages"][-1]["role"], "response": reason,
                                      "thinking": body.get("thinking", {}).get("type", "unset")})
            except (KeyError, TypeError, ValueError, StopIteration, IndexError):
                self.send_error(400, "Invalid tool chat request")
                return
            data = json.dumps({
                "id": "chatcmpl-" + uuid4().hex, "object": "chat.completion",
                "created": int(time.time()), "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": reason}],
            }, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", token
        finally:
            server.shutdown()
            thread.join()
