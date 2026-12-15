"""Exercise the local A1/A2/B1/B2 chat fixture without displaying credentials."""
import argparse
import asyncio
import json
import re
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

import aiohttp


class CheckError(Exception):
    pass


def require(ok, label):
    if not ok:
        raise CheckError(label)


async def watch(ws, cursor, group, expected, user):
    missing = set(expected)
    async with asyncio.timeout(15):
        while True:
            try:
                frame = await ws.receive(timeout=10 if missing else 0.5)
            except TimeoutError:
                require(not missing, f"{user} 未收到全部组内事件")
                return
            require(frame.type == aiohttp.WSMsgType.TEXT, f"{user} WebSocket 已关闭或帧类型异常")
            event = json.loads(frame.data)
            if event["type"] != "message.created":
                continue
            require(event["groupId"] == group, f"{user} 收到了其他组的消息事件")
            require(event["sequence"] > cursor, f"{user} 事件序号异常")
            cursor = event["sequence"]
            message_id = json.loads(event["payload"])["message_id"]
            if message_id in expected:
                require(message_id in missing, f"{user} 收到了重复的消息事件")
                missing.remove(message_id)


async def run(args):
    require(re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", args.origin)
            and int(args.origin.rsplit(":", 1)[1]) <= 65535, "预期本地回环测试服务")
    users = json.loads(args.credentials.read_text(encoding="utf-8-sig"))["users"]
    labels = ("A1", "A2", "B1", "B2")
    require([u["group"] for u in users] == ["A", "A", "B", "B"]
            and len({u["email"].casefold() for u in users}) == 4, "需要依次提供 A1、A2、B1、B2 四个账号")
    api = args.origin + "/api/v1/"
    run_id = uuid4().hex[:10]
    auth, group, streams = {}, {}, {}
    expected = {"A": {}, "B": {}}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                                     cookie_jar=aiohttp.DummyCookieJar(), trust_env=False) as client, \
            AsyncExitStack() as stack:
        def headers(user):
            return {"Authorization": "Bearer " + auth[user]["accessToken"]}

        async def request(user, path, body=None, *, error=None):
            method = "POST" if body is not None else "GET"
            step = f"{user} {method} {path.split('/')[-1]}"
            async with client.request(method, api + path, json=body, allow_redirects=False,
                                      headers=None if path.startswith("auth/") else headers(user)) as response:
                require(response.status == (error[0] if error else 200), f"{step} HTTP {response.status}")
                data = await response.json()
                if error:
                    require(data.get("error", {}).get("code") == error[1] and "data" not in data,
                            f"{step} 拒绝响应不符")
                    return
                return data["data"]

        async def logout(user):
            result = await request(user, "auth/logout", {"accessToken": auth[user]["accessToken"]})
            require(result["loggedOut"] is True, f"{user} 未确认退出")
            await request(user, "groups", error=(401, "ACCESS_TOKEN_INVALID"))

        for method, path in (("GET", "/actuator/health"), ("GET", "/internal/voice/v1/authorize"),
                             ("GET", "/api/v1/ws?access_token=invalid"), ("POST", "/api/v1/auth/register"),
                             ("POST", "/api/v1/groups"), ("GET", "/join/index.html")):
            async with client.request(method, args.origin + path, allow_redirects=False) as response:
                require(response.status == 404, "公开范围超出聊天试用所需")
        for label, user in zip(labels, users):
            auth[label] = await request(label, "auth/login", {
                "email": user["email"], "password": user["password"], "deviceId": f"chat-{run_id}-{label}"})
            stack.push_async_callback(logout, label)
            memberships = await request(label, "groups")
            require(len(memberships) == 1, f"{label} 应只加入一个测试组")
            group[label] = memberships[0]["id"]
            for path in ("friends", f"groups/{group[label]}/rooms", f"groups/{group[label]}/members"):
                require(isinstance(await request(label, path), list), f"{label} 大厅同步失败")
            require((await request(label, "presence/heartbeat", {}))["recorded"], f"{label} 在线心跳失败")
        for key in ("userId", "sessionId", "accessToken"):
            require(len({x[key] for x in auth.values()}) == 4, "四人身份或会话未分离")
        require(group["A1"] == group["A2"] != group["B1"] == group["B2"], "组成员分配错误")
        print("通过 · 四人分别登录，A、B 两组各两人", flush=True)

        for label in labels:
            cursor = (await request(label, "sync/cursor"))["cursor"]
            ws = await stack.enter_async_context(client.ws_connect(
                api.replace("http://", "ws://", 1) + f"ws?cursor={cursor}", headers=headers(label)))
            streams[label] = ws, cursor
        for label in ("A1", "B1", "A2", "B2"):
            text = f"聊天验证 {run_id} {label}，已连接"
            message = await request(label, f"groups/{group[label]}/messages", {"body": text})
            author = auth[label]["userId"]
            require(message["body"] == text and message["authorId"] == author
                    and message["groupId"] == group[label], f"{label} 发送结果不符")
            expected[label[0]][message["id"]] = (author, text)
        require(len(set(expected["A"]) | set(expected["B"])) == 4, "消息 ID 异常")
        async with asyncio.TaskGroup() as tasks:
            for label in labels:
                tasks.create_task(watch(*streams[label], group[label], expected[label[0]], label))
        print("通过 · 四人各发一条消息，WebSocket 收到 8 次组内通知，未见跨组事件", flush=True)

        for label in labels:
            history = await request(label, f"groups/{group[label]}/messages")
            actual = {m["id"]: (m["authorId"], m["body"]) for m in history}
            require(all(m["groupId"] == group[label] for m in history)
                    and expected[label[0]].items() <= actual.items(), f"{label} 消息历史不符")
            other = "B1" if label[0] == "A" else "A1"
            path = f"groups/{group[other]}/messages"
            for body in (None, {"body": f"隔离检查 {run_id}"}):
                await request(label, path, body, error=(404, "RESOURCE_NOT_AVAILABLE"))
        print("通过 · 双向消息内容与作者一致，跨组 4 次读取和 4 次写入均被拒绝", flush=True)
    print("通过 · 四个会话均已退出，旧令牌均被拒绝")


def reason(exc):
    if isinstance(exc, BaseExceptionGroup):
        return "，".join(reason(sub) for sub in exc.exceptions)
    return str(exc) if isinstance(exc, CheckError) else type(exc).__name__


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--credentials", required=True, type=Path)
    try:
        asyncio.run(run(parser.parse_args()))
    except Exception as exc:
        print("验证失败 · " + reason(exc), file=sys.stderr)
        sys.exit(1)
