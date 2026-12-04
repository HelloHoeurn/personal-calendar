
import json
import os
import time
import urllib.request
import urllib.parse
import urllib.error

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


# ============================================================
# CONFIGURATION
# ============================================================

STATE_FILE = "reminder_state.json"

LOCAL_TZ = ZoneInfo("Asia/Phnom_Penh")

ALERT_LEAD_MINUTES = 5

# Allow delayed GitHub Actions execution.
ALERT_WINDOW_MINUTES = 10

# Daily overview delivery window.
OVERVIEW_START_HOUR = 6
OVERVIEW_END_HOUR = 12

ALERT_SKIP_TITLES = {"sleep"}

TELEGRAM_MAX_ATTEMPTS = 3
TELEGRAM_TIMEOUT = 20


# ============================================================
# CURRENT TIME
# ============================================================

now = datetime.now(LOCAL_TZ)

today = now.strftime("%A")
today_date = now.strftime("%Y-%m-%d")

is_manual_run = (
    os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
)

print(f"Current ICT time: {now.isoformat()}")
print(f"Today: {today}")


# ============================================================
# LOAD SCHEDULE
# ============================================================

with open("schedule.json", "r", encoding="utf-8") as f:
    schedule = json.load(f)


def get_events_for(day_name):

    for day_data in schedule:

        if day_data.get("day", "").lower() == day_name.lower():

            return day_data.get("events", [])

    return []


today_events = get_events_for(today)


# ============================================================
# LOAD DELIVERY STATE
# ============================================================

if os.path.exists(STATE_FILE):

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

else:

    state = {
        "overview_date": None,
        "alerts_sent": []
    }


state.setdefault("overview_date", None)
state.setdefault("alerts_sent", [])

state_changed = False


# ============================================================
# SAVE STATE
# ============================================================

def save_state():

    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:

        json.dump(state, f, indent=2, ensure_ascii=False)

    os.replace(temp_file, STATE_FILE)

    print("STATE_UPDATED=true")


# ============================================================
# TELEGRAM MESSAGE DELIVERY
# ============================================================

def send_telegram_message(message):

    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")

    if not bot_token or not chat_id:

        raise RuntimeError(
            "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID"
        )

    url = (
        f"https://api.telegram.org/bot"
        f"{bot_token}/sendMessage"
    )

    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode("utf-8")

    for attempt in range(1, TELEGRAM_MAX_ATTEMPTS + 1):

        try:

            request = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded"
                },
                method="POST"
            )

            with urllib.request.urlopen(
                request,
                timeout=TELEGRAM_TIMEOUT
            ) as response:

                result = json.loads(
                    response.read().decode("utf-8")
                )

            if result.get("ok") is not True:

                raise RuntimeError(
                    f"Telegram API rejected message: {result}"
                )

            message_id = (
                result.get("result", {}).get("message_id")
            )

            print(
                f"TELEGRAM_SENT=true message_id={message_id}"
            )

            return True

        except Exception as error:

            print(
                f"Telegram attempt {attempt}/"
                f"{TELEGRAM_MAX_ATTEMPTS} failed: {error}"
            )

            if attempt == TELEGRAM_MAX_ATTEMPTS:

                raise RuntimeError(
                    "Telegram delivery failed after all retries"
                ) from error

            time.sleep(attempt * 3)

    return False


# ============================================================
# MESSAGE BUILDERS
# ============================================================

def build_overview():

    lines = [
        f"🌅 Good Morning! Your full schedule for {today}:",
        ""
    ]

    for event in today_events:

        lines.append(
            f"• {event['time']}: {event['title']}"
        )

    if not today_events:

        lines.append("No activities scheduled today.")

    return "\n".join(lines)


def parse_start_time(time_str):

    start = time_str.split("-", 1)[0].strip()

    hh, mm = map(int, start.split(":"))

    return now.replace(
        hour=hh,
        minute=mm,
        second=0,
        microsecond=0
    )


# ============================================================
# 1. MANUAL TEST
# ============================================================

if is_manual_run:

    test_message = (
        "✅ Bot Test Successful!\n\n"
        f"Active for {today}.\n\n"
        "📋 Today's Full Schedule:\n\n"
        + build_overview()
    )

    send_telegram_message(test_message)

    print("MANUAL_TEST_COMPLETED=true")

    raise SystemExit(0)


# ============================================================
# 2. DAILY OVERVIEW
# ============================================================

overview_start = now.replace(
    hour=OVERVIEW_START_HOUR,
    minute=0,
    second=0,
    microsecond=0
)

overview_end = now.replace(
    hour=OVERVIEW_END_HOUR,
    minute=0,
    second=0,
    microsecond=0
)


if (
    overview_start <= now < overview_end
    and state["overview_date"] != today_date
):

    print("Sending daily overview...")

    # Save state only after Telegram confirms delivery.
    send_telegram_message(build_overview())

    state["overview_date"] = today_date

    state_changed = True

    save_state()

    print("OVERVIEW_SENT=true")


# ============================================================
# 3. ACTIVITY ALERTS
# ============================================================

for event in today_events:

    title = event.get("title", "").strip()

    event_time = event.get("time", "").strip()

    if not title or not event_time:

        print(f"Skipping invalid event: {event}")

        continue

    if title.casefold() in ALERT_SKIP_TITLES:

        continue

    try:

        start_dt = parse_start_time(event_time)

    except (ValueError, IndexError):

        print(f"Invalid event time: {event_time}")

        continue

    alert_dt = start_dt - timedelta(
        minutes=ALERT_LEAD_MINUTES
    )

    alert_key = (
        f"{today_date}|{event_time}|{title}"
    )

    # Already sent?
    if alert_key in state["alerts_sent"]:

        continue

    elapsed = now - alert_dt

    # Only send within the allowed delivery window.
    if not (
        timedelta(0)
        <= elapsed
        <= timedelta(minutes=ALERT_WINDOW_MINUTES)
    ):

        continue

    print(f"Sending activity alert: {title}")

    start_str = event_time.split("-", 1)[0].strip()

    alert_message = (
        f"⏰ Up next in {ALERT_LEAD_MINUTES} minutes!\n\n"
        f"➡️ {title}\n"
        f"Start time: {start_str}"
    )

    # If sending fails, Python stops and does not record the alert.
    send_telegram_message(alert_message)

    # Record only confirmed deliveries.
    state["alerts_sent"].append(alert_key)

    state_changed = True

    save_state()

    print(f"ALERT_RECORDED=true title={title}")


# ============================================================
# 4. COMPLETION
# ============================================================

if not state_changed:

    print("NO_NEW_NOTIFICATIONS=true")

print(f"RUN_COMPLETED=true time={now.isoformat()}")
