#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
B站主播开播监控 -> WxPusher SPT 微信推送脚本
默认监控：阿梓从小就很可爱 (UID: 7706705, 房间号: 510)
支持扩展多个主播，通过 state.json 记录开播时间戳避免重复推送。
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ==================== 配置区 ====================
# 可在列表中继续添加其他 B 站主播的 UID（整数）
TARGET_UIDS = [
    7706705,  # 阿梓从小就很可爱 (live.bilibili.com/510)
]

# 状态文件路径（用于记录已推送过的开播场次，避免重复提醒）
STATE_FILE = Path(__file__).resolve().parent / "state.json"

# 北京时间 (UTC+8)
CN_TZ = timezone(timedelta(hours=8))

BILI_API = "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids"
WXPUSHER_SPT_API = "https://wxpusher.zjiecode.com/api/send/message/simple-push"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Content-Type": "application/json",
    "Referer": "https://live.bilibili.com/",
}


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_live_status(uids: list[int]) -> dict:
    payload = json.dumps({"uids": uids}).encode("utf-8")
    req = urllib.request.Request(BILI_API, data=payload, headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("code") != 0:
        raise RuntimeError(f"B站接口返回异常: {data}")
    return data.get("data") or {}


def send_wxpusher(spt: str, summary: str, content: str, url: str) -> dict:
    payload = json.dumps(
        {
            "spt": spt,
            "summary": summary[:100],
            "content": content,
            "contentType": 3,  # 3 = Markdown
            "url": url,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        WXPUSHER_SPT_API,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    if res.get("code") != 1000:
        raise RuntimeError(f"WxPusher 推送失败: {res}")
    return res


def format_time(ts: int) -> str:
    if not ts:
        return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return datetime.fromtimestamp(ts, CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    parser = argparse.ArgumentParser(description="B站开播监控 + WxPusher SPT 推送")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅查询开播状态并打印，不发送推送、不修改 state.json",
    )
    parser.add_argument(
        "--force-test",
        action="store_true",
        help="忽略状态记录，强制发一条测试推送（用于验证 SPT 是否生效）",
    )
    args = parser.parse_args()

    spt = os.environ.get("WXPUSHER_SPT", "").strip()
    if not args.dry_run and not spt:
        print("错误：未检测到环境变量 WXPUSHER_SPT。", file=sys.stderr)
        return 1

    # 允许通过环境变量 TARGET_UIDS 覆盖（逗号分隔，如 "7706705,12345"）
    env_uids = os.environ.get("TARGET_UIDS", "").strip()
    uids = [int(x.strip()) for x in env_uids.split(",") if x.strip().isdigit()] if env_uids else TARGET_UIDS

    state = load_state()
    rooms = fetch_live_status(uids)
    state_changed = False

    for uid in uids:
        uid_str = str(uid)
        info = rooms.get(uid_str)
        if not info:
            print(f"[警告] 未获取到 UID={uid_str} 的直播间信息")
            continue

        uname = info.get("uname", f"UID_{uid_str}")
        title = info.get("title", "无标题")
        live_status = int(info.get("live_status", 0))  # 1=开播, 0=未开播, 2=轮播
        live_time = int(info.get("live_time", 0))
        short_id = info.get("short_id") or info.get("room_id")
        area = info.get("area_v2_name") or info.get("area_name") or "未知分区"
        cover = info.get("cover_from_user") or info.get("keyframe") or ""
        room_url = f"https://live.bilibili.com/{short_id}"

        prev = state.get(uid_str, {})
        prev_status = int(prev.get("live_status", 0))
        prev_live_time = int(prev.get("live_time", 0))

        status_text = {0: "未开播", 1: "直播中", 2: "轮播中"}.get(live_status, str(live_status))
        print(f"[{format_time(0)}] {uname} ({room_url}) | 状态: {status_text} | 分区: {area} | 标题: {title}")

        # 触发推送条件：当前直播中，且（上次不是直播中 OR 开播时间戳变化了）
        is_new_live = (live_status == 1) and (prev_status != 1 or (live_time > 0 and live_time != prev_live_time))

        if args.dry_run:
            if is_new_live:
                print(f"  -> [dry-run] 检测到新开播，正式运行将触发 WxPusher 推送。")
            else:
                print(f"  -> [dry-run] 无需推送。")
            continue

        if is_new_live or args.force_test:
            tag = "【测试】" if args.force_test and not is_new_live else ""
            summary = f"{tag}{uname} 开播啦：{title}"
            cover_md = f"\n![直播间封面]({cover})\n" if cover else ""
            content = (
                f"### {tag}🔴 {uname} 开播提醒\n\n"
                f"- **直播标题**：{title}\n"
                f"- **当前分区**：{area}\n"
                f"- **开播时间**：{format_time(live_time)}\n"
                f"- **直播间**：[点击进入直播间 ({short_id})]({room_url})\n"
                f"{cover_md}"
            )
            res = send_wxpusher(spt=spt, summary=summary, content=content, url=room_url)
            print(f"  -> 推送成功: {res.get('msg')}")

        # 更新状态（仅在有变化时写入，避免无意义的 git commit）
        new_record = {
            "uname": uname,
            "live_status": live_status,
            "live_time": live_time,
            "title": title,
            "updated_at": format_time(0),
        }
        if prev.get("live_status") != live_status or prev.get("live_time") != live_time:
            state[uid_str] = new_record
            state_changed = True

    if not args.dry_run and state_changed:
        save_state(state)
        print(f"状态已更新至 {STATE_FILE.name}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
