import asyncio
from unittest.mock import AsyncMock

import pytest

from brawl.Currency import boss, economy, heat, ladder, ledger, settings, shop
from brawl.Currency.config import DAILY_BEANS
from brawl.Currency.db import g_ledger
from brawl.Currency.helper import (
    COMMUNITY_LEAD,
    MAIN_GUILD_ID,
    SUPER_MODERATOR,
    get_current_date_key,
)
from tests.conftest import text
from tests.test_economy import menus, open_panel, staff, texts

USER = 7


@pytest.fixture(autouse=True)
def empty():
    ledger.waiting.clear()
    ledger.members.clear()
    yield
    ledger.waiting.clear()
    ledger.members.clear()


def fill(cafe, panel, form, picked, reason="testing", **typed):
    interaction = cafe.interaction(panel.staff.id)
    interaction.user = panel.staff

    async def run():
        modal = form(panel, picked)
        modal.reason._value = reason
        for field, value in typed.items():
            getattr(modal, field)._value = value
        await modal.on_submit(interaction)

    asyncio.run(run())
    return interaction


def test_a_setting_is_its_default_until_changed_and_survives_a_restart(cafe):
    assert settings.get("clock_in") == DAILY_BEANS
    assert settings.change("clock_in", 900) == 900
    settings.saved = None  # the bot restarted
    assert settings.get("clock_in") == 900
    assert settings.change("clock_in") == DAILY_BEANS
    assert settings.ref().get() is None


def test_a_closed_system_stays_closed_after_a_restart(cafe):
    settings.pause("games", True)
    settings.saved = None
    assert settings.paused("games") and not settings.paused("brewing")
    settings.pause("games", False)
    assert not settings.paused("games")


def test_closed_stations_tell_the_member_and_let_nobody_in(cafe):
    settings.pause("brewing", True)
    interaction = cafe.interaction(USER)
    assert asyncio.run(ladder.locked(interaction, "brewing"))
    assert "Brewing can't be used right now" in text(
        interaction.response.send_message.call_args
    )
    assert not asyncio.run(ladder.locked(cafe.interaction(USER), "games"))


def test_a_closed_shop_takes_no_orders(cafe):
    settings.pause("buying", True)
    interaction = cafe.interaction(USER)
    assert asyncio.run(shop.order(interaction, "star_drop")) is None
    assert "can't be used right now" in text(
        interaction.response.send_message.call_args
    )


def test_closed_token_drops_and_a_changed_limit(cafe):
    settings.change("token_drops", 1)
    assert [heat.take_drop(USER), heat.take_drop(USER)] == [1, 0]
    settings.pause("token_drops", True)
    assert heat.take_drop(USER + 1) == 0


def test_the_boss_plans_as_many_visits_as_the_setting(cafe):
    settings.change("boss_visits", 2)
    assert len(boss.plan(0)) == 2
    settings.change("boss_visits", 0)
    assert boss.plan(0) == []


def test_only_managers_get_the_settings_controls(cafe):
    low = open_panel(cafe, staff(SUPER_MODERATOR), "Settings")
    assert not menus(low) and "Clock In" not in texts(low)
    high = open_panel(cafe, staff(COMMUNITY_LEAD), "Settings")
    assert len(menus(high)) == 2 and "Clock In" in texts(high)
    assert len(menus(high)[0].options) == len(settings.SETTINGS)


def test_a_manager_changes_a_number_with_a_reason_and_it_is_logged(cafe):
    panel = open_panel(cafe, staff(COMMUNITY_LEAD), "Settings")
    fill(cafe, panel, economy.Setting, "clock_in", "double week", number="1,000")
    assert settings.get("clock_in") == 1000
    assert f"`1,000` (default `{DAILY_BEANS:,}`)" in texts(panel)
    said = cafe.cogs["Record"].send.call_args.args[1]
    assert said == [
        "<@3> changed **Clock In, Beans**",
        f"Now `1,000` (was `{DAILY_BEANS:,}`, default `{DAILY_BEANS:,}`)",
        "**Reason:** double week",
    ]
    fill(cafe, panel, economy.Setting, "clock_in", number="")
    assert settings.get("clock_in") == DAILY_BEANS


@pytest.mark.parametrize(
    "key, typed", [("clock_in", "lots"), ("clock_in", "-5"), ("boss_visits", "3")]
)
def test_a_number_that_cannot_work_is_refused(cafe, key, typed):
    panel = open_panel(cafe, staff(COMMUNITY_LEAD), "Settings")
    before = settings.get(key)
    refused = fill(cafe, panel, economy.Setting, key, number=typed)
    assert refused.response.send_message.call_args.kwargs["ephemeral"]
    assert settings.get(key) == before and not cafe.cogs["Record"].send.called


def test_a_manager_closes_and_opens_a_system(cafe):
    panel = open_panel(cafe, staff(COMMUNITY_LEAD), "Settings")
    fill(cafe, panel, economy.Switch, "games", "bug in blackjack")
    assert settings.paused("games") and "Games: closed" in texts(panel)
    assert cafe.cogs["Record"].send.call_args.args[1][0] == "<@3> closed **Games**"
    fill(cafe, panel, economy.Switch, "games")
    assert not settings.paused("games")
    assert "opened **Games** again" in cafe.cogs["Record"].send.call_args.args[1][0]


def test_the_boss_is_sent_to_a_picked_channel_and_logged(cafe, monkeypatch):
    start = AsyncMock()
    monkeypatch.setattr(economy, "start_inspection", start)
    panel = open_panel(cafe, staff(COMMUNITY_LEAD), "Settings")
    sender = next(
        part
        for part in panel.walk_children()
        if isinstance(part, economy.discord.ui.ChannelSelect)
    )
    interaction = cafe.interaction(3)
    interaction.user = panel.staff
    channel = interaction.guild.get_channel.return_value
    channel.mention = "<#5>"
    monkeypatch.setattr(type(sender), "values", [channel])
    asyncio.run(sender.callback(interaction))
    assert start.call_args.args[1] is channel
    sent = cafe.cogs["Record"].send.call_args.args[1]
    assert sent == ["<@3> sent the **boss** to <#5>"]


def test_every_day_is_counted_apart_for_trends(cafe):
    ledger.note("chat", USER, beans=40)
    ledger.note("shop", USER, tokens=-3)
    ledger.save()
    day = g_ledger(MAIN_GUILD_ID).child(f"{ledger.DAYS}/{get_current_date_key()}").get()
    assert day["chat"]["beans"] == 40 and day["shop"]["tokens_spent"] == 3
    assert day["chat"]["members"] == {str(USER): True}


def test_what_members_hold_is_written_down_once_a_day(cafe):
    cafe.ref("Cafe Economy/1/balance").set({"Beans": 500, "Tokens": 2})
    cafe.ref("Cafe Economy/2/balance").set({"Beans": 100})
    cafe.ref("Cafe Economy/3/inventory/star_drops/unopened").set(1)
    ledger.snapshot()
    held = g_ledger(MAIN_GUILD_ID).child(f"{ledger.HELD}/{get_current_date_key()}")
    assert held.get() == {"beans": 600, "tokens": 2, "members": 2}
    cafe.ref("Cafe Economy/2/balance").set({"Beans": 900})
    ledger.snapshot()
    assert held.get()["beans"] == 600
