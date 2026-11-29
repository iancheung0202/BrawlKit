import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from brawl.Currency import access, economy, events, ledger, record, wallet
from brawl.Currency.db import u_daily_checkin_streaks, u_mega_boxes, u_star_drops
from brawl.Currency.helper import (
    COMMUNITY_LEAD,
    COMMUNITY_MANAGER,
    MAIN_GUILD_ID,
    MODERATOR,
    SUPER_MODERATOR,
    TRIAL_STAFF,
)
from brawl.TeamFinder.reputationSystem import rep_of

USER = 7


@pytest.fixture(autouse=True)
def empty(monkeypatch):
    for waiting in (record.groups, record.places, record.kept, record.totals):
        waiting.clear()
    monkeypatch.setitem(events.handlers, "wallet", {"ledger": ledger.on_wallet})


def staff(*roles, user_id=3):
    return MagicMock(
        id=user_id,
        mention=f"<@{user_id}>",
        roles=[MagicMock(id=role) for role in roles],
    )


def member(user_id=USER):
    found = MagicMock(id=user_id, mention=f"<@{user_id}>")
    found.guild.get_role.return_value = None
    return found


def texts(view):
    return "\n".join(
        part.content for part in view.walk_children() if hasattr(part, "content")
    )


def menus(view):
    return [
        part
        for part in view.walk_children()
        if isinstance(part, economy.discord.ui.Select)
    ]


def changers(view):
    return [menu for menu in menus(view) if menu.placeholder == "Change something"]


def open_panel(cafe, who, tab="Overview", picked=None, page="Counter"):
    cafe.cogs["Record"] = record.Record(cafe.bot)
    cafe.cogs["Record"].send = AsyncMock()

    async def make():
        panel = economy.Panel(who)
        panel.tab, panel.member, panel.page = tab, picked, page
        if picked:
            await panel.look_up(cafe.bot)
        panel.lay_out()
        return panel

    return asyncio.run(make())


def submit(cafe, panel, what, amount="", reason="because", sure=""):
    interaction = cafe.interaction(panel.staff.id)
    interaction.user = panel.staff

    async def run():
        modal = economy.Change(panel, what)
        modal.amount._value, modal.reason._value, modal.sure._value = (
            amount,
            reason,
            sure,
        )
        await modal.on_submit(interaction)

    asyncio.run(run())
    return interaction


@pytest.mark.parametrize(
    "role, level",
    [
        (TRIAL_STAFF, access.VIEW),
        (MODERATOR, access.VIEW),
        (SUPER_MODERATOR, access.ADJUST),
        (COMMUNITY_MANAGER, access.MANAGE),
        (COMMUNITY_LEAD, access.MANAGE),
    ],
)
def test_each_staff_role_has_its_tier(role, level):
    assert access.tier(staff(role)) == level


def test_the_highest_role_wins_and_other_roles_give_nothing():
    assert access.tier(staff(TRIAL_STAFF, SUPER_MODERATOR)) == access.ADJUST
    assert access.tier(staff(123)) == 0


def test_economy_turns_away_members_without_a_staff_role(cafe):
    cog = economy.Economy(cafe.bot)
    interaction = cafe.interaction()
    interaction.user = staff(123)
    asyncio.run(cog.economy.callback(cog, interaction))
    said = interaction.response.send_message.call_args
    assert f"<@&{TRIAL_STAFF}>" in said.args[0] and said.kwargs["ephemeral"]
    interaction.user = staff(TRIAL_STAFF)
    asyncio.run(cog.economy.callback(cog, interaction))
    assert isinstance(
        interaction.response.send_message.call_args.kwargs["view"], economy.Panel
    )


def test_economy_is_not_shown_to_members():
    assert economy.Economy.economy.default_permissions.manage_messages


def test_the_overview_keeps_the_weekly_tables(cafe):
    asyncio.run(wallet.change(USER, beans=1200, reason="chat"))
    ledger.save()
    panel = open_panel(cafe, staff(MODERATOR))
    assert "Cafe economy" in texts(panel) and "1,200" in texts(panel)


def test_the_member_tab_shows_what_a_member_has_and_did(cafe):
    asyncio.run(wallet.change(USER, beans=1200, tokens=4, reason="clock_in"))
    u_mega_boxes(USER).set(2)
    seen = {
        page: texts(open_panel(cafe, staff(MODERATOR), "Member", member(), page))
        for page in economy.memberpage.PAGES
    }
    assert "**Beans:** `1,200`" in seen["Counter"]
    assert "**Tokens:** `4`" in seen["Counter"]
    assert "Not clocked in today." in seen["Counter"]
    assert "**Chat Beans today:** `0/" in seen["Chat"]
    assert "**Mega Boxes:** `2`" in seen["Inventory"]
    assert "**Rep:** `0`" in seen["Community"]
    assert (
        "Clock in" in seen["History"] and "**clocked in**: `+1,200`" in seen["History"]
    )


def test_only_adjust_and_up_get_the_change_menu(cafe):
    seen = open_panel(cafe, staff(MODERATOR), "Member", member())
    assert changers(seen) == []
    (menu,) = changers(open_panel(cafe, staff(SUPER_MODERATOR), "Member", member()))
    values = [option.value for option in menu.options]
    assert values[:7] == [*list(economy.CHANGES)[:7]] and values[-1] == economy.RESET


def test_a_change_moves_beans_and_is_logged_with_who_and_why(cafe):
    panel = open_panel(cafe, staff(SUPER_MODERATOR), "Member", member())
    submit(cafe, panel, "beans", "1,500", "event prize")
    submit(cafe, panel, "beans", "-500", "typo")
    assert wallet.balance(USER) == (1000, 0)
    first, second = cafe.cogs["Record"].send.call_args_list
    assert first.args[1][0].startswith("<@3> gave `1,500` **Beans")
    assert first.args[1][0].endswith(f"to <@{USER}>")
    assert first.args[1][1:] == ["Now `1,500`", "**Reason:** event prize"]
    assert second.args[1][0].startswith("<@3> took `500` **Beans")
    assert record.groups == {}
    assert ledger.waiting[ledger.week_key()]["staff"]["beans"] == 1500
    panel.page = "History"
    asyncio.run(panel.look_up(cafe.bot))
    panel.lay_out()
    assert "event prize" in texts(panel)


def test_items_rep_and_invites_change_and_never_go_below_zero(cafe):
    panel = open_panel(cafe, staff(COMMUNITY_LEAD), "Member", member())
    submit(cafe, panel, "star_drops", "3")
    submit(cafe, panel, "mega_boxes", "-9")
    submit(cafe, panel, "rep", "4")
    submit(cafe, panel, "invites", "2")
    assert (u_star_drops(USER).get(), u_mega_boxes(USER).get()) == (3, 0)
    assert rep_of(USER) == 4
    assert economy.add_invites(MAIN_GUILD_ID, USER, -5) == 0
    assert ledger.items[ledger.week_key()]["star_drop"]["dropped"] == 3
    assert len(economy.actions()) == 4 and len(economy.actions(3)) == 4
    assert economy.actions(99) == []


def test_xp_changes_and_reset_go_through_the_levels(cafe):
    panel = open_panel(cafe, staff(SUPER_MODERATOR), "Member", member())
    levels = cafe.cogs["Leveling"]
    levels.add_xp, levels.reset = AsyncMock(), AsyncMock()
    submit(cafe, panel, "xp", "-200")
    levels.add_xp.assert_awaited_once_with(USER, MAIN_GUILD_ID, -200)
    wrong = submit(cafe, panel, economy.RESET, sure="yes")
    levels.reset.assert_not_awaited()
    assert "RESET" in wrong.response.send_message.call_args.args[0]
    submit(cafe, panel, economy.RESET, sure="RESET")
    levels.reset.assert_awaited_once_with(USER, MAIN_GUILD_ID)
    assert cafe.cogs["Record"].send.call_args.args[1][:2] == [
        f"<@3> reset the XP of <@{USER}>",
        "Now level `0`",
    ]


def test_a_bad_amount_changes_nothing(cafe):
    panel = open_panel(cafe, staff(SUPER_MODERATOR), "Member", member())
    for amount in ("lots", "0"):
        wrong = submit(cafe, panel, "beans", amount)
        assert "whole number" in wrong.response.send_message.call_args.args[0]
    wrong = submit(cafe, panel, "chat_earnings", "-5")
    assert "only go up" in wrong.response.send_message.call_args.args[0]
    assert wallet.balance(USER) == (0, 0)
    cafe.cogs["Record"].send.assert_not_awaited()


def test_an_order_task_moves_forward(cafe):
    u_daily_checkin_streaks(USER).set({"last_claim": time.time()})
    panel = open_panel(cafe, staff(SUPER_MODERATOR), "Member", member())
    submit(cafe, panel, "chat_earnings", "50")
    assert "Now `50`" in cafe.cogs["Record"].send.call_args.args[1]
    assert "chat_earnings" in [option.value for option in changers(panel)[0].options]


def test_the_log_tab_lists_staff_changes_newest_first(cafe):
    panel = open_panel(cafe, staff(COMMUNITY_MANAGER), "Member", member())
    submit(cafe, panel, "tokens", "1", "first")
    submit(cafe, panel, "tokens", "2", "second")
    panel.tab = "Log"
    panel.lay_out()
    shown = texts(panel)
    assert shown.index("second") < shown.index("first")
    assert f"<@{USER}>" in shown and "<@3> gave" in shown


def test_help_says_who_can_do_what(cafe):
    panel = open_panel(cafe, staff(TRIAL_STAFF), "Help")
    assert "Who can do what" in texts(panel) and "/add" not in texts(panel)


def test_inspect_on_a_log_message_opens_its_member_for_staff_only(cafe):
    async def click(who):
        view = record.card(["x"], 0, "https://discord.com/x", USER, "-# y")
        kinds = [type(part).__name__ for part in view.children[0].children]
        assert kinds == ["TextDisplay", "ActionRow", "TextDisplay"]
        labels = [part.label for part in view.walk_children() if hasattr(part, "label")]
        assert labels == ["Inspect", "Open"]
        interaction = cafe.interaction(who.id)
        interaction.user = who
        interaction.guild.get_member = lambda user_id: None
        interaction.guild.fetch_member = AsyncMock(return_value=member(USER))
        interaction.followup.send = AsyncMock()
        await economy.Inspect(USER).callback(interaction)
        sent = interaction.followup.send.call_args
        return sent or interaction.response.send_message.call_args

    cafe.cogs["Record"] = record.Record(cafe.bot)
    opened = asyncio.run(click(staff(MODERATOR)))
    assert f"<@{USER}>" in texts(opened.kwargs["view"]) and opened.kwargs["ephemeral"]
    assert changers(opened.kwargs["view"]) == []
    assert asyncio.run(click(staff())).args == (economy.denied(economy.VIEW),)
