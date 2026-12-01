import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from twikit import Client

STATE_FILE = Path(__file__).parent / "state.json"
AVATARS_DIR = Path(__file__).parent / "avatars"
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

    # Strip any example path/query segments copied from Bark app
    # e.g. https://api.day.app/<KEY>/这里改成你自己的推送内容 -> https://api.day.app/<KEY>
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]
    if path_parts:
        clean_path = f"/{path_parts[0]}"
        url = f"{parsed.scheme}://{parsed.netloc}{clean_path}"
    return url


def load_accounts() -> list[dict[str, str]]:
    """Load X accounts from environment variables (X_AUTH_TOKEN/X_CT0, _2, _3, ...)."""
    accounts: list[dict[str, str]] = []

    t1 = os.getenv("X_AUTH_TOKEN", "").strip()
    c1 = os.getenv("X_CT0", "").strip()
    if t1 and c1:
        accounts.append({"name": "账号1", "auth_token": t1, "ct0": c1})

    for idx in range(2, 11):
        tk = os.getenv(f"X_AUTH_TOKEN_{idx}", "").strip()
        ct = os.getenv(f"X_CT0_{idx}", "").strip()
        if tk and ct:
            accounts.append({"name": f"账号{idx}", "auth_token": tk, "ct0": ct})

    return accounts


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

    custom_title = os.getenv("NOTIFICATION_TITLE", "").strip()
    if custom_title:
        base_title = custom_title
    elif username.lower() == "saiki_supadari":
        base_title = "佐伯イッテツ"
    else:
        base_title = f"@{username}"

    retweeted = getattr(tweet, "retweeted_tweet", None)
    quoted = getattr(tweet, "quote", None)
    is_retweet = retweeted is not None or text.startswith("RT @")
    is_quote = quoted is not None
    is_reply = bool(getattr(tweet, "in_reply_to", None)) and not is_retweet

    if is_retweet:
        title = f"{base_title}（转推）"
        if retweeted is not None:
            rt_user = getattr(getattr(retweeted, "user", None), "screen_name", None)
            rt_text = (
                getattr(retweeted, "full_text", None)
                or getattr(retweeted, "text", "")
                or ""
            ).strip()
            if rt_user and rt_text:
                body = f"RT @{rt_user}: {rt_text}"
            else:
                body = rt_text or text or "[媒体推文 / 无文字内容]"
        else:
            body = text or "[媒体推文 / 无文字内容]"
    elif is_quote:
        title = f"{base_title}（引用转发）"
        q_user = getattr(getattr(quoted, "user", None), "screen_name", None)
        q_text = (
            getattr(quoted, "full_text", None)
            or getattr(quoted, "text", "")
            or ""
        ).strip()
        body = text or "[无评论文字]"
        if q_text:
            q_prefix = f"@{q_user}: " if q_user else ""
            body = f"{body}\n\n引用 {q_prefix}{q_text}"
    elif is_reply:
        title = f"{base_title}（回复）"
        body = text if text else "[媒体回复 / 无文字内容]"
    else:
        title = base_title
        body = text if text else "[媒体推文 / 无文字内容]"

    if len(body) > 500:
        body = body[:497] + "..."

    return title, body, tweet_url


async def sync_avatar_mirror(username: str, source_url: str | None, state: dict[str, Any]) -> tuple[str | None, bool]:
    """Download avatar into repo avatars/ folder and return a China-accessible CDN URL."""
    custom_icon = os.getenv("CUSTOM_ICON_URL", "").strip()
    if custom_icon:
        return custom_icon, False

    if not source_url:
        return None, False

    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    if not repo:
        return source_url, False

    avatars_state = state.setdefault("avatars", {})
    cached = avatars_state.get(username, {})
    avatar_file = AVATARS_DIR / f"{username}.jpg"
    url_hash = hashlib.md5(source_url.encode("utf-8")).hexdigest()[:8]
    cdn_url = f"https://fastly.jsdelivr.net/gh/{repo}@main/avatars/{username}.jpg?v={url_hash}"

    if cached.get("source_url") == source_url and avatar_file.exists():
        return cdn_url, False

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as http:
            resp = await http.get(source_url)
            if resp.status_code == 200 and resp.content:
                AVATARS_DIR.mkdir(parents=True, exist_ok=True)
                avatar_file.write_bytes(resp.content)
                avatars_state[username] = {
                    "source_url": source_url,
                    "cdn_url": cdn_url,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                print(f"@{username}: Mirrored avatar to {avatar_file.name}")
                return cdn_url, True
    except Exception as exc:
        print(f"@{username}: Avatar mirror failed ({exc}), falling back to source URL.")

    return source_url, False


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
    # "Replies" endpoint (UserTweetsAndReplies) returns original tweets, retweets, quotes, and replies
    tweets = await user.get_tweets("Replies", count=15)

    source_avatar = getattr(user, "profile_image_url", None)
    if isinstance(source_avatar, str):
        source_avatar = source_avatar.replace("_normal", "_400x400")
    avatar_url, avatar_changed = await sync_avatar_mirror(username, source_avatar, state)

    valid_tweets = []
    for t in tweets:
        if not getattr(t, "id", None):
            continue
        t_user = getattr(t, "user", None)
        t_screen = getattr(t_user, "screen_name", None) if t_user is not None else None
        # Exclude other users' parent tweets that X includes in reply threads
        if t_screen and t_screen.lower() != username.lower():
            continue
        valid_tweets.append(t)
    if not valid_tweets:
        print(f"@{username}: No tweets fetched.")
        return avatar_changed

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
                title=title,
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
                title=title,
                body=body,
                url=tweet_url,
                group=f"X-{username}",
                icon=avatar_url,
            )
            print(f"@{username}: Sent latest tweet {latest_tweet.id} as preview.")
        return avatar_changed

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


def is_auth_error(exc: Exception) -> bool:
    """Return True only when the error is likely a real Cookie/auth/lock issue, not a transient 5xx/network blip."""
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    # Transient server/network/rate-limit errors should silently failover without Cookie alerts
    transient_markers = (
        "servererror",
        "status: 500",
        "status: 502",
        "status: 503",
        "status: 504",
        "status: 429",
        "toomanyrequests",
        "timeout",
        "timed out",
        "connecterror",
        "readerror",
        "remoteprotocolerror",
        "upstream connect error",
        "reset before headers",
    )
    if any(m in name or m in msg for m in transient_markers):
        return False

    auth_markers = (
        "unauthorized",
        "forbidden",
        "accountlocked",
        "accountsuspended",
        "status: 401",
        "status: 403",
        "could not authenticate",
        "bad authentication",
        "invalid or expired token",
    )
    return any(m in name or m in msg for m in auth_markers)


def build_clients(accounts: list[dict[str, str]]) -> list[tuple[str, Client]]:
    clients: list[tuple[str, Client]] = []
    for acc in accounts:
        client = Client("zh-CN")
        client.set_cookies({"auth_token": acc["auth_token"], "ct0": acc["ct0"]})
        clients.append((acc["name"], client))
    return clients


async def main() -> None:
    bark_url_raw = os.getenv("BARK_URL", "").strip()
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
    verify_all_accounts = os.getenv("VERIFY_ALL_ACCOUNTS", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    loop_seconds = int(os.getenv("LOOP_SECONDS", "0").strip() or "0")
    poll_interval = max(30, int(os.getenv("POLL_INTERVAL", "60").strip() or "60"))

    if not bark_url_raw:
        print("Error: BARK_URL environment variable is required.", file=sys.stderr)
        sys.exit(1)

    accounts = load_accounts()
    if not accounts:
        print("Error: At least X_AUTH_TOKEN and X_CT0 are required.", file=sys.stderr)
        sys.exit(1)

    print(f"Loaded {len(accounts)} X account(s): {', '.join(a['name'] for a in accounts)}")

    bark_url = normalize_bark_url(bark_url_raw)
    usernames = [u.strip().lstrip("@") for u in targets_raw.split(",") if u.strip()]
    if not usernames:
        usernames = [DEFAULT_TARGET]

    state = load_state()
    state_changed = False
    account_errors: dict[str, bool] = state.setdefault("account_errors", {})
    account_auth_strikes: dict[str, int] = state.setdefault("account_auth_strikes", {})
    all_fail_strikes = int(state.get("all_fail_strikes", 0))

    clients = build_clients(accounts)

    if verify_all_accounts:
        print("=== Verifying all configured accounts ===")
        results: list[str] = []
        any_failed = False
        for name, client in clients:
            try:
                user = await client.get_user_by_screen_name(usernames[0])
                print(f"[{name}] OK -> fetched @{user.screen_name} (ID: {user.id})")
                results.append(f"✅ {name}：正常")
                if account_errors.get(name):
                    account_errors[name] = False
                    state_changed = True
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                print(f"[{name}] FAILED -> {err_msg}", file=sys.stderr)
                results.append(f"❌ {name}：失败 ({err_msg[:80]})")
                any_failed = True

        await send_bark(
            bark_url=bark_url,
            title=f"🔍 X 双号轮询自检（共 {len(clients)} 个账号）",
            body="\n".join(results) + "\n轮询间隔：每 1 分钟交替检查一次。",
            group="X-Monitor-Alert",
        )
        if state_changed:
            save_state(state)
        if any_failed:
            sys.exit(1)
        return

    next_idx = int(state.get("next_account_idx", 0)) % len(clients)
    start_time = time.monotonic()
    round_num = 0

    while True:
        round_num += 1
        print(f"--- Poll round {round_num} ---")

        round_succeeded = False
        last_err_msg = ""

        # Try starting from next_idx, failing over through remaining accounts if needed
        for attempt in range(len(clients)):
            idx = (next_idx + attempt) % len(clients)
            acc_name, client = clients[idx]
            try:
                print(f"Using [{acc_name}] for poll round {round_num}...")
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

                # Success: clear error flags & strikes for this account, advance rotation pointer
                if account_errors.get(acc_name):
                    account_errors[acc_name] = False
                    state_changed = True
                if account_auth_strikes.get(acc_name, 0) > 0:
                    account_auth_strikes[acc_name] = 0
                    state_changed = True
                if all_fail_strikes > 0:
                    all_fail_strikes = 0
                    state["all_fail_strikes"] = 0
                    state_changed = True
                if state.get("auth_error_notified"):
                    state["auth_error_notified"] = False
                    state_changed = True

                next_idx = (idx + 1) % len(clients)
                state["next_account_idx"] = next_idx
                state_changed = True
                round_succeeded = True
                break

            except Exception as exc:
                last_err_msg = f"{type(exc).__name__}: {exc}"
                auth_fail = is_auth_error(exc)
                print(f"[{acc_name}] {'auth' if auth_fail else 'transient'} error: {last_err_msg}", file=sys.stderr)

                if auth_fail:
                    strikes = int(account_auth_strikes.get(acc_name, 0)) + 1
                    account_auth_strikes[acc_name] = strikes
                    state_changed = True
                    # Require 2 consecutive auth failures before alerting to avoid false alarms
                    if strikes >= 2 and not account_errors.get(acc_name):
                        has_backup = len(clients) > 1
                        backup_note = "已自动切换备用账号继续监控。" if has_backup else "暂无备用账号。"
                        await send_bark(
                            bark_url=bark_url,
                            title=f"⚠️ X {acc_name} Cookie 已失效",
                            body=f"{backup_note}\n请更新 GitHub Secrets 中对应的 Cookie。\n详情：{last_err_msg[:180]}",
                            group="X-Monitor-Alert",
                        )
                        account_errors[acc_name] = True
                        state_changed = True

        if not round_succeeded:
            all_fail_strikes += 1
            state["all_fail_strikes"] = all_fail_strikes
            state_changed = True
            # Only alert if all accounts fail 3 rounds in a row (ignore brief X 503 blips)
            if all_fail_strikes >= 3 and not state.get("auth_error_notified"):
                await send_bark(
                    bark_url=bark_url,
                    title="🚨 所有 X 监控小号连续抓取失败",
                    body=f"全部 {len(clients)} 个账号已连续 {all_fail_strikes} 轮失败，请检查 Cookie 或 X 服务状态：\n{last_err_msg[:180]}",
                    group="X-Monitor-Alert",
                )
                state["auth_error_notified"] = True
                state_changed = True
            if state_changed:
                save_state(state)
            # Do not abort the whole 14-min loop on a single transient 503 round
            if all_fail_strikes >= 3:
                sys.exit(1)

        if state_changed:
            save_state(state)

        elapsed = time.monotonic() - start_time
        if loop_seconds <= 0 or (elapsed + poll_interval) > loop_seconds + 15:
            break

        print(f"Sleeping {poll_interval}s before next check...")
        await asyncio.sleep(poll_interval)


if __name__ == "__main__":
    asyncio.run(main())
