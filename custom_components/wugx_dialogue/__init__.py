"""Store XiaoYu conversations in Home Assistant and synchronize the display."""
import asyncio
from datetime import date, timedelta
import json
import logging
import re
from textwrap import wrap

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceNotFound
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
import voluptuous as vol

DOMAIN = "wugx_dialogue"
_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = vol.Schema(
    {DOMAIN: vol.Schema({
        vol.Optional("sync_action", default="wugx_epaper_sync_dialogue"): str,
        vol.Optional("retention_days", default=30): vol.All(vol.Coerce(int), vol.Range(min=1, max=365)),
    })},
    extra=vol.ALLOW_EXTRA,
)

def compact(value, limit):
    """Return a bounded, single-line preview."""
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"

def screen_pages(records):
    """Pack short turns together and split long turns without dropping their text."""
    pages, page, height = [], [], 0
    for item in reversed(records):
        user = wrap(item["user"], width=18, replace_whitespace=True) or [""]
        reply = wrap(item["reply"], width=18, replace_whitespace=True) or [""]
        result = wrap(item["result"], width=18, replace_whitespace=True)
        reply.extend(result)
        while user or reply:
            user_lines, user = user[:5], user[5:]
            reply_limit = min(6, 11 - len(user_lines))
            reply_lines, reply = reply[:reply_limit], reply[reply_limit:]
            row_height = 26 + 17 * (len(user_lines) + len(reply_lines))
            if page and (len(page) == 3 or height + row_height > 243):
                pages.append(page)
                page, height = [], 0
            page.append({
                "user": "\n".join(user_lines), "reply": "\n".join(reply_lines),
                "time": item["time"], "result": "",
            })
            height += row_height
    if page:
        pages.append(page)
    return pages or [[]]

async def async_setup(hass, config):
    cfg = config[DOMAIN]
    store = Store(hass, 1, DOMAIN, private=True)
    loaded = await store.async_load()
    records = (loaded or {}).get("records", [])
    lock = asyncio.Lock()
    active_page = 0
    last_payload = None

    def retained(entries):
        earliest = (dt_util.now().date() - timedelta(days=cfg["retention_days"] - 1)).isoformat()
        return [row for row in entries if row["day"] >= earliest]

    async def publish(page, *, force=False):
        nonlocal active_page, last_payload
        now = dt_util.now().date().isoformat()
        today = [row for row in records if row["day"] == now]
        pages = screen_pages(today)
        active_page = min(max(page, 0), len(pages) - 1)
        newest = list(reversed(records[-10:]))
        recent = [
            {"time": row["time"], "user": compact(row["user"], 40),
             "reply": compact(row["reply"], 40), "result": compact(row["result"], 24)}
            for row in newest
        ]
        live = [
            {"user": compact(row["user"], 90), "reply": compact(row["reply"], 105)}
            for row in newest[:3]
        ]
        payload = json.dumps({
            "page": active_page, "pages": len(pages), "live": live, "history": pages[active_page],
            "recent": json.dumps({"records": recent}, ensure_ascii=False, separators=(",", ":")),
        }, ensure_ascii=False, separators=(",", ":"))
        # The heartbeat retries after reconnect or a transient ESP32 low-memory condition.
        if force or payload != last_payload:
            try:
                await hass.services.async_call("esphome", cfg["sync_action"], {"payload": payload}, blocking=True)
            except (ServiceNotFound, HomeAssistantError) as error:
                _LOGGER.debug("墨水屏等待连接以同步对话：%s", error)
                return
            last_payload = payload

    async def sync(call):
        async with lock:
            await publish(call.data.get("page", active_page), force=True)

    async def record(call):
        nonlocal records
        now = dt_util.now()
        values = {field: call.data.get(field, "").strip() for field in ("user", "reply", "result")}
        if not values["user"] or not values["reply"]:
            raise HomeAssistantError("用户原话和小雨回复都不能为空")
        async with lock:
            entries = retained([*records, {"day": now.date().isoformat(),
                "time": now.strftime("%H:%M"), "timestamp": now.isoformat(), **values}])
            await store.async_save({"records": entries})
            records = entries
            await publish(active_page)

    async def clear(call):
        nonlocal records
        async with lock:
            await store.async_save({"records": []})
            records = []
            await publish(0, force=True)

    async def history(call):
        day = call.data.get("day") or dt_util.now().date().isoformat()
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise HomeAssistantError("日期应为 YYYY-MM-DD") from exc
        page = call.data.get("page", 1)
        async with lock:
            rows = [row for row in reversed(records) if row["day"] == day]
            return {"day": day, "page": page, "total": len(rows), "records": rows[(page - 1)*10:page*10]}

    async def heartbeat(now):
        nonlocal records
        async with lock:
            entries = retained(records)
            if len(entries) != len(records):
                await store.async_save({"records": entries})
                records = entries
            await publish(active_page, force=True)

    page_schema = vol.All(vol.Coerce(int), vol.Range(min=0, max=100000))
    hass.services.async_register(DOMAIN, "sync", sync, schema=vol.Schema({vol.Optional("page"): page_schema}))
    hass.services.async_register(DOMAIN, "record", record, schema=vol.Schema({
        vol.Required("user"): vol.All(str, vol.Length(min=1, max=4000)),
        vol.Required("reply"): vol.All(str, vol.Length(min=1, max=4000)),
        vol.Optional("result", default=""): vol.All(str, vol.Length(max=200)),
    }))
    hass.services.async_register(DOMAIN, "clear", clear, schema=vol.Schema({}))
    hass.services.async_register(DOMAIN, "history", history, schema=vol.Schema({
        vol.Optional("day"): vol.Match(re.compile(r"\d{4}-\d{2}-\d{2}$")),
        vol.Optional("page"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100000)),
    }), supports_response=SupportsResponse.ONLY)
    async_track_time_change(hass, heartbeat, second=0)
    return True
