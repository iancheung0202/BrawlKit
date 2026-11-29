import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from brawl.Currency import events, ledger, record, stampcard, wallet
from brawl.Currency.config import STAMP_BOX_EVERY, STAMP_BOXES
from brawl.Currency.db import u_stamp_card
from brawl.Currency.helper import (
    BEAN_EMOTE,
    ECONOMY_ACTIONS,
    ECONOMY_LOG,
    MEGA_BOX_EMOTE,
    STAMP_EMOTE,
    STAR_DROP_EMOTE,
    TOKEN_EMOTE,
)
from brawl.Utility.style import BROWN, GREEN

USER = 7


@pytest.fixture(autouse=True)
def empty(monkeypatch):
    for waiting in (record.groups, record.places, record.kept, record.totals):
        waiting.clear()
    monkeypatch.setitem(events.handlers, "wallet", {"ledger": ledger.on_wallet})


def logs(cafe):
    """The Record cog, and the text and link of what it sent to each log channel."""
    channels = {ECONOMY_LOG: MagicMock(), ECONOMY_ACTIONS: MagicMock()}
    for channel in channels.values():
        channel.send = AsyncMock()
    cafe.bot.get_channel = channels.get
    cog = record.Record(cafe.bot)

    def read(view):
        parts = list(view.walk_children())
        text = "\n".join(part.content for part in parts if hasattr(part, "content"))
        return text, next(
            (part.url for part in parts if getattr(part, "url", None)), None
        )

    def colors():
        return [
            call.kwargs["view"].children[0].accent_color
            for call in channels[ECONOMY_LOG].send.call_args_list
        ]

    return (
        cog,
        colors,
        {
            name: lambda channel=channel: [
                read(call.kwargs["view"]) for call in channel.send.call_args_list
            ]
            for name, channel in zip(("log", "actions"), channels.values())
        },
    )


def later():
    """A time after every waiting action has gone quiet."""
    return time.time() + record.QUIET_SECONDS


def test_everything_one_action_caused_is_one_message(cafe):
    cog, colors, sent = logs(cafe)
    u_stamp_card(USER).set({"count": STAMP_BOX_EVERY - 1})
    asyncio.run(
        wallet.change(USER, beans=-500, reason="brew", what="started a **Dark Roast**")
    )
    stampcard.add(USER, source="order")
    asyncio.run(wallet.change(8, beans=40, reason="chat"))
    asyncio.run(cog.post())
    assert sent["log"]() == []
    asyncio.run(cog.post(later()))
    (mine, _), (theirs, _) = sent["log"]()
    head, brew, stamp, box, now = mine.splitlines()
    assert head == f"### <@{USER}>"
    assert brew == f"☕ Started a **Dark Roast**: `-500` {BEAN_EMOTE}"
    assert stamp.endswith(f"Completed **Today's Order**: `+1` {STAMP_EMOTE}")
    assert box.endswith(
        f"Earned `{STAMP_BOX_EVERY}` **Stamps**: "
        f"{ledger.named('mega_box', STAMP_BOXES, got=True)}"
    )
    assert now == (
        f"-# **Current Balance:** `-500` {BEAN_EMOTE}, `0` {TOKEN_EMOTE}, "
        f"`{STAMP_BOX_EVERY}` {STAMP_EMOTE}"
    )
    assert colors() == [BROWN, GREEN]
    assert f"Earned Beans from **chatting**: `+40` {BEAN_EMOTE}" in theirs
    assert ledger.named("mega_box", 5) == "`5` **Mega Boxes**"


def test_beans_and_tokens_for_the_same_thing_share_a_line(cafe):
    cog, colors, sent = logs(cafe)
    asyncio.run(wallet.change(USER, beans=1000, reason="level_up"))
    asyncio.run(wallet.change(USER, tokens=1, reason="level_up"))
    asyncio.run(cog.post(later()))
    ((text, _),) = sent["log"]()
    assert f"**Leveled up**: `+1,000` {BEAN_EMOTE}, `+1` {TOKEN_EMOTE}" in text
    assert f"**Current Balance:** `1,000` {BEAN_EMOTE}, `1` {TOKEN_EMOTE}, `0` " in text


def test_a_message_says_where_it_happened_and_links_to_it(cafe):
    cog, colors, sent = logs(cafe)
    wrote = MagicMock(spec=discord.Message, jump_url="https://discord.com/x")
    wrote.channel.id, wrote.author.id, wrote.author.bot = 5, USER, False
    clicked = MagicMock(channel_id=6, guild_id=1)
    clicked.user.id = 8
    clicked.message.flags.ephemeral = True
    clicked.original_response = AsyncMock(side_effect=discord.ClientException())
    asyncio.run(cog.on_message(wrote))
    asyncio.run(cog.on_interaction(clicked))
    asyncio.run(wallet.change(USER, beans=40, reason="chat"))
    asyncio.run(wallet.change(8, beans=500, reason="clock_in"))
    asyncio.run(wallet.change(9, beans=300, reason="table_goal"))
    asyncio.run(cog.post(later()))
    chat, clock, table = sent["log"]()
    assert (chat[1], clock[1], table[1]) == ("https://discord.com/x", None, None)
    clicked.message.flags.ephemeral, clicked.message.id = False, 77
    found = asyncio.run(record.found(clicked))
    assert found == "https://discord.com/channels/1/6/77"


def test_a_long_action_is_split_over_messages(cafe):
    cog, colors, sent = logs(cafe)
    for count in range(record.LINES + 1):
        record.log(USER, "Shop", f"bought {count}")
    asyncio.run(cog.post(later()))
    assert len(sent["log"]()) == 2


def test_a_member_record_keeps_the_latest_lines_and_weekly_totals(cafe):
    asyncio.run(wallet.change(USER, beans=300, reason="clock_in"))
    asyncio.run(wallet.change(USER, beans=-100, reason="shop"))
    asyncio.run(wallet.change(USER, beans=40, reason="chat"))
    week = ledger.week_key()
    before = record.week(USER, week)
    record.save()
    assert record.week(USER, week) == before
    assert before["clock_in"] == {"uses": 1, "beans": 300}
    assert before["shop"] == {"uses": 1, "beans_spent": 100}
    assert before["chat"] == {"uses": 1, "beans": 40}
    assert [line["system"] for line in record.history(USER)] == [
        "Chat",
        "Shop",
        "Clock in",
    ]
    for _ in range(record.KEPT + 5):
        record.log(USER, "Shop", "Bought 1")
    record.save()
    assert len(record.history(USER)) == record.KEPT
    asyncio.run(wallet.change(USER, beans=300, reason="clock_in"))
    record.save()
    assert record.week(USER, week)["clock_in"] == {"uses": 2, "beans": 600}


def test_a_staff_action_is_posted_saved_and_kept_for_the_member(cafe):
    cog, colors, sent = logs(cafe)
    staff = MagicMock(id=3, mention="<@3>")
    asyncio.run(
        cog.action(
            USER, f"gave 500 Beans to <@{USER}>", by=staff, why="prize", detail="Now 9"
        )
    )
    ((post, _),) = sent["actions"]()
    assert post == f"<@3> gave 500 Beans to <@{USER}>\nNow 9\n**Reason:** prize"
    assert sent["log"]() == []
    (saved,) = (record.root().child("actions").get() or {}).values()
    assert (saved["by"], saved["why"], saved["member"]) == (3, "prize", USER)
    assert record.history(USER)[0]["system"] == "Staff"


def test_a_notable_thing_needs_no_staff_member(cafe):
    cog, colors, sent = logs(cafe)
    asyncio.run(events.emit("top_table_paid", 0, week="2026-11-23"))
    ((post, _),) = sent["actions"]()
    assert post == "The **top table** was paid for the week of 2026-11-23"


def test_a_missing_channel_does_not_stop_the_record(cafe):
    cog = record.Record(cafe.bot)
    cafe.bot.get_channel = lambda _: None
    asyncio.run(wallet.change(USER, beans=5, reason="shop"))
    asyncio.run(cog.post(later()))
    assert record.history(USER)


def heard(monkeypatch):
    """Collects what the systems send to the staff actions log."""
    seen = []

    async def keep(user_id, text, by=None, why=None, **more):
        seen.append((user_id, text, by))

    monkeypatch.setitem(events.handlers, "action", {"keep": keep})
    return seen


def test_a_settled_topic_is_a_staff_action(cafe, monkeypatch):
    from tests import test_topic

    seen = heard(monkeypatch)
    monkeypatch.setattr(test_topic.topic, "tell", AsyncMock())
    test_topic.send_in(cafe)
    test_topic.review(cafe, True)
    ((user_id, text, by),) = seen
    assert user_id == test_topic.MEMBER and by is not None
    assert text == f"approved a **topic** from <@{test_topic.MEMBER}>"


def test_a_posted_freebie_is_a_staff_action(cafe, monkeypatch):
    from tests import test_freebie

    seen = heard(monkeypatch)
    test_freebie.post(cafe, "https://store.supercell.com/brawlstars?voucher=1")
    ((user_id, text, by),) = seen
    assert user_id == 0 and text == "posted a **freebie**" and by is not None


def test_each_click_or_message_of_a_member_is_its_own_log_message(cafe):
    cog, colors, sent = logs(cafe)
    for number in (1, 2):
        wrote = MagicMock(
            spec=discord.Message, id=number, jump_url=f"https://x/{number}"
        )
        wrote.author.id, wrote.author.bot = USER, False
        asyncio.run(cog.on_message(wrote))
        asyncio.run(wallet.change(USER, beans=40, reason="chat"))
    asyncio.run(cog.post(later()))
    assert [url for _, url in sent["log"]()] == ["https://x/1", "https://x/2"]


def test_a_mega_box_and_the_golden_bean_show_their_own_emoji(cafe):
    record.log(USER, ledger.SOURCES["drop"], "opened a **Mega Box**")
    record.log(USER, ledger.SOURCES["drop"], "opened a **Star Drop**")
    record.log(USER, "Golden Bean", "picked up the **Golden Bean**", icon="<:bean:1>")
    (group,) = record.groups.values()
    icons = [line.split()[0] for line in record.written(USER, group)[1:]]
    assert icons == [MEGA_BOX_EMOTE, STAR_DROP_EMOTE, "<:bean:1>"]
