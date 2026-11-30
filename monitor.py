import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from twikit import Client

STATE_FILE = Path(__file__).parent / "state.json"
DEFAULT_TARGET = "Saiki_Supadari"


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("Warning: state.json is corrupted, starting fresh.")
    return {}


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def normalize_bark_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = f"https://api.day.app/{url}"
    return url


async def send_bark(
    bark_url: str,
    title: str,
    body: str,
    url: str | None = None,
    group: str = "TwitterMonitor",
    icon: str | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "title": title,
        "body": body,
        "group": group,
        "isArchive": 1,
    }
    if url:
        payload["url"] = url
    if icon:
        payload["icon"] = icon

    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.post(bark_url, json=payload)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("code") == 200:
                return True
        print(f"Bark push failed ({resp.status_code}): {resp.text}")
        return False


def format_tweet_notification(username: str, tweet: Any) -> tuple[str, str, str]:
    tweet_url = f"https://x.com/{username}/status/{tweet.id}"
    text = (getattr(tweet, "full_text", None) or getattr(tweet, "text", "") or "").strip()

    is_retweet = getattr(tweet, "retweeted_tweet", None) is not None or text.startswith("RT @")
    is_quote = getattr(tweet, "quote", None) is not None

    if is_retweet:
        title = f"🔁 @{username} 转发了推文"
    elif is_quote:
        title = f"💬 @{username} 引用了推文"
    else:
        title = f"🐦 @{username} 发布了新推文"

    body = text if text else "[媒体推文 / 无文字内容]"
    if len(body) > 500:
        body = body[:497] + "..."

    return title, body, tweet_url


async def monitor_user(
    client: Client,
    username: str,
    bark_url: str,
    state: dict[str, Any],
    include_retweets: bool,
    push_latest_test: bool = False,
) -> bool:
    """Monitor a single user. Returns True if state changed."""
    user = await client.get_user_by_screen_name(username)
    tweets = await user.get_tweets("Tweets", count=10)

    avatar_url = getattr(user, "profile_image_url", None)
    if isinstance(avatar_url, str):
        avatar_url = avatar_url.replace("_normal", "_400x400")

    valid_tweets = [t for t in tweets if getattr(t, "id", None)]
    if not valid_tweets:
        print(f"@{username}: No tweets fetched.")
        return False

    fetched_ids = [int(t.id) for t in valid_tweets]
    latest_tweet = max(valid_tweets, key=lambda t: int(t.id))

    users_state = state.setdefault("users", {})
    user_state = users_state.get(username)

    # First run initialization: record current tweets without spamming old ones
    if not user_state or "last_tweet_id" not in user_state:
        max_id = max(fetched_ids)
        users_state[username] = {
            "last_tweet_id": max_id,
            "seen_ids": [str(tid) for tid in sorted(fetched_ids)[-30:]],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        print(f"@{username}: Initialized baseline at tweet ID {max_id}.")
        if push_latest_test:
            title, body, tweet_url = format_tweet_notification(username, latest_tweet)
            await send_bark(
                bark_url=bark_url,
                title=f"[测试预览] {title}",
                body=body,
                url=tweet_url,
                group=f"X-{username}",
                icon=avatar_url,
            )
            print(f"@{username}: Sent latest tweet {latest_tweet.id} as preview.")
        else:
            await send_bark(
                bark_url=bark_url,
                title=f"✅ 已开始监控 @{username}",
                body=f"监控初始化成功，后续有新推文将第一时间推送（当前最新推文 ID: {max_id}）。",
                url=f"https://x.com/{username}",
                group=f"X-{username}",
                icon=avatar_url,
            )
        return True

    last_tweet_id = int(user_state["last_tweet_id"])
    seen_ids = set(user_state.get("seen_ids", []))

    new_tweets = []
    for tweet in valid_tweets:
        tid_str = str(tweet.id)
        tid_int = int(tweet.id)
        if tid_int > last_tweet_id and tid_str not in seen_ids:
            new_tweets.append(tweet)

    if not new_tweets:
        print(f"@{username}: No new tweets since {last_tweet_id}.")
        if push_latest_test:
            title, body, tweet_url = format_tweet_notification(username, latest_tweet)
            await send_bark(
                bark_url=bark_url,
                title=f"[测试预览] {title}",
                body=body,
                url=tweet_url,
                group=f"X-{username}",
                icon=avatar_url,
            )
            print(f"@{username}: Sent latest tweet {latest_tweet.id} as preview.")
        return False

    # Push in chronological order (oldest new tweet first)
    new_tweets.sort(key=lambda t: int(t.id))
    pushed_count = 0

    for tweet in new_tweets:
        tid_str = str(tweet.id)
        text = (getattr(tweet, "full_text", None) or getattr(tweet, "text", "") or "").strip()
        is_retweet = getattr(tweet, "retweeted_tweet", None) is not None or text.startswith("RT @")

        if is_retweet and not include_retweets:
            print(f"@{username}: Skipping retweet {tid_str}.")
        else:
            title, body, tweet_url = format_tweet_notification(username, tweet)
            ok = await send_bark(
                bark_url=bark_url,
                title=title,
                body=body,
                url=tweet_url,
                group=f"X-{username}",
                icon=avatar_url,
            )
            if ok:
                pushed_count += 1
                print(f"@{username}: Pushed tweet {tid_str}.")

        seen_ids.add(tid_str)
        last_tweet_id = max(last_tweet_id, int(tweet.id))

    users_state[username] = {
        "last_tweet_id": last_tweet_id,
        "seen_ids": sorted(seen_ids, key=int)[-50:],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    print(f"@{username}: Done. Pushed {pushed_count} new tweet(s).")
    return True


async def main() -> None:
    bark_url_raw = os.getenv("BARK_URL", "").strip()
    auth_token = os.getenv("X_AUTH_TOKEN", "").strip()
    ct0 = os.getenv("X_CT0", "").strip()
    targets_raw = os.getenv("TARGET_USERNAMES", DEFAULT_TARGET).strip()
    include_retweets = os.getenv("INCLUDE_RETWEETS", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    push_latest_test = os.getenv("PUSH_LATEST_TEST", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    loop_seconds = int(os.getenv("LOOP_SECONDS", "0").strip() or "0")
    poll_interval = max(30, int(os.getenv("POLL_INTERVAL", "120").strip() or "120"))

    if not bark_url_raw:
        print("Error: BARK_URL environment variable is required.", file=sys.stderr)
        sys.exit(1)
    if not auth_token or not ct0:
        print("Error: X_AUTH_TOKEN and X_CT0 environment variables are required.", file=sys.stderr)
        sys.exit(1)

    bark_url = normalize_bark_url(bark_url_raw)
    usernames = [u.strip().lstrip("@") for u in targets_raw.split(",") if u.strip()]
    if not usernames:
        usernames = [DEFAULT_TARGET]

    state = load_state()
    state_changed = False

    client = Client("zh-CN")
    client.set_cookies({"auth_token": auth_token, "ct0": ct0})

    start_time = time.monotonic()
    round_num = 0

    try:
        while True:
            round_num += 1
            print(f"--- Poll round {round_num} ---")
            for username in usernames:
                changed = await monitor_user(
                    client=client,
                    username=username,
                    bark_url=bark_url,
                    state=state,
                    include_retweets=include_retweets,
                    push_latest_test=(push_latest_test and round_num == 1),
                )
                state_changed = state_changed or changed

            # Clear previous error flag if run succeeded
            if state.get("auth_error_notified"):
                state["auth_error_notified"] = False
                state_changed = True

            if state_changed:
                save_state(state)

            elapsed = time.monotonic() - start_time
            if loop_seconds <= 0 or (elapsed + poll_interval) > loop_seconds + 15:
                break

            print(f"Sleeping {poll_interval}s before next check...")
            await asyncio.sleep(poll_interval)

    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        print(f"Monitor error: {err_msg}", file=sys.stderr)

        # Avoid spamming error alerts on every cron run
        if not state.get("auth_error_notified"):
            await send_bark(
                bark_url=bark_url,
                title="⚠️ X 推文监控异常",
                body=f"抓取失败，可能是 X Cookie (auth_token / ct0) 已过期或触发风控：\n{err_msg[:200]}",
                group="X-Monitor-Alert",
            )
            state["auth_error_notified"] = True
            state_changed = True

        if state_changed:
            save_state(state)
        sys.exit(1)

    if state_changed:
        save_state(state)


if __name__ == "__main__":
    asyncio.run(main())
