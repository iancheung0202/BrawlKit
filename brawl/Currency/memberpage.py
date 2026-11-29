"""The pages of the staff Member tab: what `/balance` shows a member, as text
with the details staff need."""

import time
from datetime import datetime, timedelta, timezone

from brawl.Currency import boss, heat, ledger, record, settings, wallet
from brawl.Currency.bag import held, running
from brawl.Currency.chat import chat_limit, chat_today
from brawl.Currency.config import ROAST_TYPES
from brawl.Currency.db import (
    u_daily_checkin_streaks,
    u_daily_chat_earnings,
    u_gambling_limits,
    u_mega_boxes,
    u_pin_message,
    u_star_drops,
)
from brawl.Currency.gambling import NAMES
from brawl.Currency.helper import (
    BEAN_EMOTE,
    CALENDAR_EMOTE,
    CHAT_EMOTE,
    COMMUNITY_EMOTE,
    EFFECT_EMOTE,
    INVENTORY_EMOTE,
    INVITES_EMOTE,
    LB_EMOTE,
    MAIN_GUILD_ID,
    MEGA_BOX_EMOTE,
    OVERVIEW_EMOTE,
    PASS_EMOTE,
    QUEST_EMOTE,
    STAMP_EMOTE,
    STAR_DROP_EMOTE,
    STORE_ITEMS,
    TABLE_EMOTE,
    TOKEN_EMOTE,
    get_current_date_key,
)
from brawl.Currency.invitecard import invited_by, month_name, summary
from brawl.Currency.levels import get_level
from brawl.Currency.quests import get_next_daily_reset, order_lines
from brawl.Currency.stampcard import TIERS, price, redeemed, stamps
from brawl.TeamFinder.reputationSystem import LIKE, paid_today, rep_of
from brawl.Utility.topic import APPROVED, REJECTED, settled

# Each page: its name on the menu and its emoji. The first four match /balance.
PAGES = {
    "Counter": OVERVIEW_EMOTE,
    "Chat": CHAT_EMOTE,
    "Inventory": INVENTORY_EMOTE,
    "Community": COMMUNITY_EMOTE,
    "History": LB_EMOTE,
}
SHOWN = 15  # history lines on a page
MONTHS = 3  # months of invites shown


def when(at):
    return f"<t:{int(at)}:R>"


def told(entry):
    """One saved line, with the reason when it has one."""
    why = f": {entry['why']}" if entry.get("why") else ""
    return f"{when(entry['at'])} {entry['text']}{why}"


def rows(*pairs):
    """Lines of an emoji, a label and its value; a pair with no value is left out."""
    return "\n".join(
        f"{emoji} **{label}:** {value}" for emoji, label, value in pairs if value
    )


async def counter(bot, member):
    user = member.id
    beans, tokens = wallet.balance(user)
    leveling = bot.get_cog("Leveling")
    total = 0
    if leveling and leveling.pool:
        total = await leveling.pool.fetchval(
            "SELECT xp FROM levels WHERE id = $1 AND guild = $2",
            str(user),
            str(MAIN_GUILD_ID),
        )
    level, xp, needed = get_level(total or 0)
    streak = u_daily_checkin_streaks(user).get() or {}
    brew = await bot.get_cog("CurrencySystem").get_active_brew(user)
    prices = ", ".join(f"{name} {price(user, tier):,}" for tier, name in TIERS.items())
    top = rows(
        (BEAN_EMOTE, "Beans", f"`{beans:,}`"),
        (TOKEN_EMOTE, "Tokens", f"`{tokens:,}`"),
        (STAMP_EMOTE, "Stamps", f"`{stamps(user):,}`"),
        ("⭐", "Level", f"`{level}`, `{xp:,}/{needed:,}` XP (`{total or 0:,}` in all)"),
        (
            CALENDAR_EMOTE,
            "Clock In",
            streak.get("last_claim")
            and f"day `{streak.get('current_streak', 0):,}` in a row "
            f"(best `{streak.get('all_time_high', 0):,}`), "
            f"last {when(streak['last_claim'])}",
        ),
        (
            "☕",
            "Brew",
            brew
            and f"{ROAST_TYPES[brew['roast_type']]['name']}, "
            f"ready {when(brew['end_time'])}"
            + ", insured" * bool(brew.get("insured")),
        ),
        (
            PASS_EMOTE,
            "Pass prices",
            f"{prices} {TOKEN_EMOTE}, `{redeemed(MAIN_GUILD_ID)}/"
            f"{settings.get('passes')}` redeemed this month",
        ),
    )
    order = "\n".join(order_lines(user)) or "Not clocked in today."
    return [top, f"### {QUEST_EMOTE} Today's Order\n{order}"]


async def chat(bot, member):
    user = member.id
    effects = running(user)
    drops, resets = heat.drops(user)
    saved = (u_daily_chat_earnings(user).get() or {}).get("reset_time", 0)
    plays = u_gambling_limits(user, get_current_date_key()).get() or {}
    visits = [
        "still to come" if visit is None else str(visit).replace("_", " ")
        for visit in boss.visits(user, MAIN_GUILD_ID)
    ]
    return [
        rows(
            (
                CHAT_EMOTE,
                "Chat Beans today",
                f"`{chat_today(user):,}/{chat_limit(member, effects):,}`, resets "
                f"{when(saved if saved > time.time() else get_next_daily_reset())}",
            ),
            ("🌡️", "Thermometer Beans today", f"`{heat.beans_today(user):,}`"),
            (
                TOKEN_EMOTE,
                "Token drops",
                f"`{len(drops)}/{settings.get('token_drops')}`"
                + (f", resets {when(resets)}" if drops else ""),
            ),
            ("👔", "Boss visits today", ", ".join(visits) or "none planned"),
            *(
                (
                    "🎲",
                    f"{name.capitalize()} today",
                    f"`{plays.get(game, 0)}/{settings.get(game)}`",
                )
                for game, name in NAMES.items()
            ),
        )
    ]


async def inventory(bot, member):
    user = member.id
    bag = [STORE_ITEMS[item]["name"] for item in held(user)]
    effects = [
        f"{STORE_ITEMS.get(item, {}).get('name', item)}, ends {when(data['expires_at'])}"
        + (f", `{data['uses_remaining']}` uses left" if "uses_remaining" in data else "")
        for item, data in running(user).items()
    ]
    return [
        rows(
            (STAR_DROP_EMOTE, "Star Drops", f"`{u_star_drops(user).get() or 0:,}`"),
            (MEGA_BOX_EMOTE, "Mega Boxes", f"`{u_mega_boxes(user).get() or 0:,}`"),
            (
                "📌",
                "Message Pins",
                f"`{(u_pin_message(user).get() or {}).get('count', 0):,}`",
            ),
            (INVENTORY_EMOTE, "In the bag", ", ".join(bag) or "nothing"),
        ),
        f"### {EFFECT_EMOTE} Working now\n" + ("\n".join(effects) or "Nothing."),
    ]


async def community(bot, member):
    user = member.id
    tables = bot.get_cog("table")
    table = tables and await tables.get_user_table(user, MAIN_GUILD_ID)
    invites = summary(MAIN_GUILD_ID, user)
    months = sorted(invited_by(MAIN_GUILD_ID, user), reverse=True)[:MONTHS]
    return [
        rows(
            (
                TABLE_EMOTE,
                "Table",
                table
                and f"{table['name']}, `{len(table.get('members', []))}` seats, "
                f"`{table.get('weekly_beans', 0):,}` {BEAN_EMOTE} this week, "
                f"`{(table.get('user_contributions') or {}).get(str(user), 0):,}` "
                "from them" + ", host" * (table.get("host") == user),
            ),
            (
                INVITES_EMOTE,
                f"Invites in {invites['month']}",
                f"`{invites['valid']:,}` valid, `{invites['left']:,}` left, "
                f"`{invites['total']:,}` in all",
            ),
            (
                INVITES_EMOTE,
                "Invited",
                ", ".join(
                    f"{month_name(key)} `{len(invited_by(MAIN_GUILD_ID, user)[key])}`"
                    for key in months
                ),
            ),
            (LIKE, "Rep", f"`{rep_of(user):,}`, `{paid_today(user)}` paid today"),
            (
                "💬",
                "Topics",
                f"`{len(settled(APPROVED, user))}` approved, "
                f"`{len(settled(REJECTED, user))}` turned down",
            ),
        )
        or "Nothing yet."
    ]


def history(member, weeks_ago, only):
    """The week's table for each system, then the latest lines, all or one system."""
    user = member.id
    week = ledger.week_key(datetime.now(timezone.utc) - timedelta(weeks=weeks_ago))
    paid = record.week(user, week)
    kept = record.history(user)
    lines = [told(entry) for entry in kept if only in (None, entry.get("system"))]
    return [
        f"### Week of {week}\n"
        + ("```\n" + "\n".join(table(paid)) + "```" if paid else "Nothing yet."),
        f"### Latest{f', {only}' if only else ''}\n"
        + ("\n".join(lines[:SHOWN]) or "Nothing yet."),
    ], list(dict.fromkeys(entry.get("system") for entry in kept))


def table(paid):
    """What each system paid and took from one member in a week."""
    head = f"{'System':<26}{'Uses':>6}" + "".join(
        f"{name:>{width}}"
        for name, width in zip(
            ("Beans", "Tokens", "Stamps", "Beans out", "Tokens out"), ledger.WIDTHS
        )
    )
    order = sorted(paid, key=lambda source: -paid[source].get("uses", 0))
    return [head] + [
        f"{ledger.SOURCES.get(source, source):<26}{paid[source].get('uses', 0):>6,}"
        + "".join(
            f"{paid[source].get(name, 0):>{width},}"
            for name, width in zip(ledger.AMOUNTS, ledger.WIDTHS)
        )
        for source in order
    ]


READ = {
    "Counter": counter,
    "Chat": chat,
    "Inventory": inventory,
    "Community": community,
}


async def setup(bot):
    pass
