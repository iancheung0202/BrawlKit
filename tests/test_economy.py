import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from brawl.Currency import (
    access,
    economy,
    events,
    invitecard,
    ledger,
    record,
    wallet,
)
from brawl.Currency.db import (
    g_invites_member_data,
    u_daily_checkin_streaks,
    u_mega_boxes,
    u_star_drops,
)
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
    assert "Not clocked in today" in seen["Counter"]
    assert (
        "**Level:** `0`, `0/" in seen["Counter"] and "`0` XP total" in seen["Counter"]
    )
    assert "**Clock In:** Not yet" in seen["Counter"]
    assert "**Pass prices:** `" in seen["Counter"]
    assert (
        "(Brawl Pass), `" in seen["Counter"] and "(Brawl Pass Plus)" in seen["Counter"]
    )
    assert "redeemed" not in seen["Counter"] and "Nothing brewing" in seen["Counter"]
    assert "**Chat Beans:** `0/" in seen["Chat"]
    assert "**Boss Inspection:** Not yet" in seen["Chat"]
    assert (
        "Trainee Barista" in seen["Community"] and "Week of 20" not in seen["History"]
    )
    assert "No effect items yet" in seen["Inventory"]
    assert "**Table:** No table yet" in seen["Community"]
    assert "**Mega Boxes:** `2`" in seen["Inventory"]
    assert "**Rep:** `0`" in seen["Community"]
    assert (
        "Clock in" in seen["History"] and "**clocked in**: `+1,200`" in seen["History"]
    )


def test_the_clock_in_row_gives_the_streak_as_the_log_says_it(cafe):
    u_daily_checkin_streaks(USER).set(
        {"current_streak": 12, "all_time_high": 20, "last_claim": 1}
    )
    seen = texts(open_panel(cafe, staff(MODERATOR), "Member", member()))
    assert "**Clock In:** `12`-day streak, best `20`, last <t:1:R>" in seen


def test_staff_pick_a_month_to_see_who_a_member_invited(cafe, monkeypatch):
    g_invites_member_data(MAIN_GUILD_ID).set(
        {
            "21": {"inviter": str(USER), "join_month": "2026-10", "is_new": True},
            "22": {"inviter": str(USER), "join_month": "2026-09", "is_new": False},
            "23": {"inviter": "99", "join_month": "2026-10", "is_new": True},
        }
    )
    monkeypatch.setattr(invitecard, "roster", AsyncMock(return_value=[None]))
    asyncio.run(wallet.change(22, beans=300, reason="clock_in"))
    panel = open_panel(cafe, staff(MODERATOR), "Member", member(), "Community")
    (menu,) = [m for m in menus(panel) if m.placeholder == "See who they invited"]
    assert [option.label for option in menu.options] == [
        "October 2026",
        "September 2026",
    ]
    assert "Invited in" not in texts(panel)
    menu._values = ["2026-09"]
    press = cafe.interaction(3)
    asyncio.run(menu.callback(press))
    seen = texts(panel)
    assert "Invited in September 2026, `1`" in seen
    assert "<@22>: `300`" in seen and "No brew, Rejoined, Left the server" in seen
    assert "<@21>" not in seen
    assert press.edit_original_response.await_args.kwargs["view"] is panel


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


def press(cafe, who, button):
    """Presses a log message's button and gives back what the bot answered."""

    async def click():
        interaction = cafe.interaction(who.id)
        interaction.user = who
        interaction.guild.get_member = lambda user_id: None
        interaction.guild.fetch_member = AsyncMock(return_value=member(USER))
        interaction.followup.send = AsyncMock()
        interaction.type = economy.discord.InteractionType.component
        interaction.data = {"custom_id": button}
        await economy.Economy(cafe.bot).on_interaction(interaction)
        sent = interaction.followup.send.call_args
        return sent or interaction.response.send_message.call_args

    return asyncio.run(click())


def test_a_log_message_has_its_buttons_beside_the_text(cafe):
    async def build():
        view = record.card(["x", "z"], 0, "https://discord.com/x", "id")
        kinds = [type(part).__name__ for part in view.children[0].children]
        assert kinds == ["Section", "Section"]
        alone = record.card(["x"], 0, "https://discord.com/x", "id")
        kinds = [type(part).__name__ for part in alone.children[0].children]
        assert kinds == ["Section", "ActionRow"]
        look, jump = [part for part in view.walk_children() if hasattr(part, "label")]
        assert (look.label, jump.label) == (record.LOOK, record.JUMP)
        assert look.style == economy.discord.ButtonStyle.grey and look.emoji

    asyncio.run(build())


def test_an_old_log_message_opens_its_member_for_staff_only(cafe):
    cafe.cogs["Record"] = record.Record(cafe.bot)
    opened = press(cafe, staff(MODERATOR), f"{record.INSPECT}{USER}")
    assert f"<@{USER}>" in texts(opened.kwargs["view"]) and opened.kwargs["ephemeral"]
    assert changers(opened.kwargs["view"]) == []
    denied = press(cafe, staff(), f"{record.INSPECT}{USER}")
    assert denied.args == (economy.denied(economy.VIEW),)


def test_a_log_message_keeps_the_member_as_they_were(cafe):
    cog = cafe.cogs["Record"] = record.Record(cafe.bot)
    cafe.bot.get_guild.return_value.get_member = lambda user_id: member(user_id)
    asyncio.run(wallet.change(USER, beans=100, reason="staff"))
    button = asyncio.run(cog.look(USER))
    assert button.startswith(record.SNAPSHOT)
    asyncio.run(wallet.change(USER, beans=900, reason="staff"))
    opened = press(cafe, staff(MODERATOR), button)
    view = opened.kwargs["view"]
    assert "**Beans:** `100`" in texts(view) and opened.kwargs["ephemeral"]
    assert f"<@{USER}>" in texts(view) and "Snapshot from <t:" in texts(view)
    assert [option.label for option in menus(view)[0].options] == list(
        economy.memberpage.READ
    )
    view.page = "Inventory"
    view.lay_out()
    assert "**Star Drops:** `0`" in texts(view)
    assert press(cafe, staff(), button).args == (economy.denied(economy.VIEW),)


def test_a_snapshot_is_taken_before_the_next_action(cafe, monkeypatch):
    cog = cafe.cogs["Record"] = record.Record(cafe.bot)
    cog.send = AsyncMock()
    monkeypatch.setattr(record, "found", AsyncMock(return_value=None))
    cafe.bot.get_guild.return_value.get_member = lambda user_id: member(user_id)
    for beans, message in ((100, 1), (900, 2)):
        record.places[USER] = (time.time(), SimpleNamespace(id=message))
        asyncio.run(wallet.change(USER, beans=beans, reason="level_up"))
        asyncio.run(cog.post())
    assert cog.send.await_count == 0
    asyncio.run(cog.post(time.time() + record.QUIET_SECONDS))
    first, second = [
        "\n".join(record.snapshot(*call.args[4].split(":")[2:])["pages"]["Counter"])
        for call in cog.send.await_args_list
    ]
    assert "**Beans:** `100`" in first and "**Beans:** `1,000`" in second


def test_a_snapshot_cannot_be_opened_after_thirty_days(cafe):
    cafe.cogs["Record"] = record.Record(cafe.bot)
    record.snapshots("2020-01-01").child("old").set({"at": 1, "member": str(USER)})
    old = press(cafe, staff(MODERATOR), f"{record.SNAPSHOT}2020-01-01:old")
    assert old.args == (f"{economy.NO} {economy.TOO_OLD}",)
    record.save()
    assert record.snapshots().get() is None


def test_a_member_who_cannot_be_read_still_gets_a_log_message(cafe):
    cog = record.Record(cafe.bot)
    cafe.bot.get_guild.return_value.get_member = lambda user_id: None
    assert asyncio.run(cog.look(USER)) == f"{record.INSPECT}{USER}"
