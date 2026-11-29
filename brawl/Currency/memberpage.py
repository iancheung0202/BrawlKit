"""The pages of the staff Member tab: what `/balance` shows a member, as text
with the details staff need."""

import asyncio
import time
from datetime import datetime, timedelta, timezone

from brawl.Currency import boss, heat, ledger, record, settings, wallet
from brawl.Currency.bag import held, running
from brawl.Currency.card import item_icon
from brawl.Currency.chat import chat_limit, chat_today
from brawl.Currency.config import (
    REFERRAL_MASTER_SELLS,
    REFERRAL_STEPS,
    REP_PAID_DAILY,
    ROAST_TYPES,
)
from brawl.Currency.db import (
    u_daily_chat_earnings,
    u_daily_checkin_streaks,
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
    YES_EMOTE,
    get_current_date_key,
)
from brawl.Currency.invitecard import invited_by, invitees, month_name, summary
from brawl.Currency.levels import get_level
from brawl.Currency.quests import get_next_daily_reset, order_lines, order_tasks
from brawl.Currency.stampcard import TIERS, price, stamps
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
NOT_YET = "Not yet"  # as the /balance cards say it
EMPTY = "Nothing yet"
GOT = {
    "mega_box": f"{MEGA_BOX_EMOTE} Mega Box",
    "star_drop": f"{STAR_DROP_EMOTE} Star Drop",
    "nothing": "Nothing",
    "missed": "Missed",
    None: NOT_YET,
}  # what a boss visit gave, as the Chat card names it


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


def emote(icon, plain=EFFECT_EMOTE):
    """The emoji of a shop picture, or a plain one before the shop has loaded."""
    from brawl.Currency.shop import EMOTES

    return EMOTES.get(icon, plain)


def item(name):
    """An item with its emoji in front."""
    shown = STORE_ITEMS.get(name, {}).get("name", name)
    return f"{emote(item_icon(name))} **{shown}**"


async def xp_total(bot, user):
    """All the XP a member has earned."""
    leveling = bot.get_cog("Leveling")
    if leveling and leveling.pool:
        return await leveling.pool.fetchval(
            "SELECT xp FROM levels WHERE id = $1 AND guild = $2",
            str(user),
            str(MAIN_GUILD_ID),
        )


async def counter(bot, member, total=None):
    """The Counter page. total is the member's XP when it was read already."""
    user = member.id
    beans, tokens = wallet.balance(user)
    total = await xp_total(bot, user) if total is None else total
    level, xp, needed = get_level(total or 0)
    streak = u_daily_checkin_streaks(user).get() or {}
    brew = await bot.get_cog("CurrencySystem").get_active_brew(user)
    tasks = order_tasks(user)
    done = sum(1 for task in tasks if task[3])
    prices = ", ".join(
        f"`{price(user, tier):,}` {TOKEN_EMOTE} ({name})"
        for tier, name in TIERS.items()
    )
    top = rows(
        (BEAN_EMOTE, "Beans", f"`{beans:,}`"),
        (TOKEN_EMOTE, "Tokens", f"`{tokens:,}`"),
        (STAMP_EMOTE, "Stamps", f"`{stamps(user):,}`"),
        (
            emote("kit/icon_xp", "⭐"),
            "Level",
            f"`{level}`, `{xp:,}/{needed:,}` XP, `{total or 0:,}` XP total",
        ),
        (
            CALENDAR_EMOTE,
            "Clock In",
            (
                f"`{streak.get('current_streak', 0):,}`-day streak, "
                f"best `{streak.get('all_time_high', 0):,}`, "
                f"last {when(streak['last_claim'])}"
                if streak.get("last_claim")
                else NOT_YET
            ),
        ),
        (PASS_EMOTE, "Pass prices", prices),
    )
    order = "\n".join(order_lines(user)) or "Not clocked in today"
    count = f", `{done}` of `{len(tasks)}` done" if tasks else ""
    left = brew and brew["end_time"] - time.time()
    brewing = (
        f"**{ROAST_TYPES[brew['roast_type']]['name']}**, "
        + ("Ready to sell" if left <= 0 else f"ready {when(brew['end_time'])}")
        + ", insured" * bool(brew.get("insured"))
        if brew
        else "Nothing brewing"
    )
    return [
        top,
        f"### {QUEST_EMOTE} Today's Order{count}\n{order}",
        f"### ☕ Brew Station\n{brewing}",
    ]


async def chat(bot, member):
    user = member.id
    effects = running(user)
    drops, resets = heat.drops(user)
    saved = (u_daily_chat_earnings(user).get() or {}).get("reset_time", 0)
    plays = u_gambling_limits(user, get_current_date_key()).get() or {}
    visits = [GOT.get(visit, str(visit)) for visit in boss.visits(user, MAIN_GUILD_ID)]
    return [
        rows(
            (
                CHAT_EMOTE,
                "Chat Beans",
                f"`{chat_today(user):,}/{chat_limit(member, effects):,}` today, "
                "daily cap resets "
                f"{when(saved if saved > time.time() else get_next_daily_reset())}",
            ),
            (
                "🌡️",
                "Thermometer",
                f"`{heat.beans_today(user):,}` {BEAN_EMOTE} today, "
                f"`{len(drops)}/{settings.get('token_drops')}` Token drops"
                + (f", resets {when(resets)}" if drops else ""),
            ),
            ("👔", "Boss Inspection", ", ".join(visits) or NOT_YET),
            *(
                (
                    "🎲",
                    name.capitalize(),
                    f"`{plays.get(game, 0)}/{settings.get(game)}` plays today",
                )
                for game, name in NAMES.items()
            ),
        )
    ]


async def inventory(bot, member):
    user = member.id
    pins = (u_pin_message(user).get() or {}).get("count", 0)
    effects = [
        f"{item(name)}: active, ends {when(data['expires_at'])}"
        + (
            f", `{data['uses_remaining']}` uses left"
            if "uses_remaining" in data
            else ""
        )
        for name, data in running(user).items()
    ] + [f"{item(name)}: in bag" for name in held(user)]
    return [
        rows(
            (STAR_DROP_EMOTE, "Star Drops", f"`{u_star_drops(user).get() or 0:,}`"),
            (MEGA_BOX_EMOTE, "Mega Boxes", f"`{u_mega_boxes(user).get() or 0:,}`"),
            (emote(item_icon("message_pin"), "📌"), "Message Pins", f"`{pins:,}`"),
        ),
        f"### {EFFECT_EMOTE} Effect Items\n"
        + ("\n".join(effects) or "No effect items yet"),
    ]


async def community(bot, member, month=None):
    """The Community page, with who the member invited in the month picked."""
    user = member.id
    tables = bot.get_cog("table")
    table = tables and await tables.get_user_table(user, MAIN_GUILD_ID)
    invites = summary(MAIN_GUILD_ID, user)
    paid = min(paid_today(user), REP_PAID_DAILY)
    texts = [
        rows(
            (
                TABLE_EMOTE,
                "Table",
                (
                    f"**{table['name']}**, `{len(table.get('members', []))}` seated, "
                    f"`{table.get('weekly_beans', 0):,}` {BEAN_EMOTE} weekly quest total, "
                    f"`{(table.get('user_contributions') or {}).get(str(user), 0):,}` "
                    f"{BEAN_EMOTE} from them" + ", host" * (table.get("host") == user)
                    if table
                    else "No table yet"
                ),
            ),
            (
                INVITES_EMOTE,
                "Invites",
                f"`{invites['valid']:,}` in {invites['month']}, "
                f"`{invites['left']:,}` left, `{invites['total']:,}` joined",
            ),
            (
                INVITES_EMOTE,
                "Referral steps",
                ", ".join(
                    f"{YES_EMOTE if invites['done'].get(key) else '▫️'} {name}"
                    + (
                        f" `{min(invites['done'].get('sells', 0), REFERRAL_MASTER_SELLS)}"
                        f"/{REFERRAL_MASTER_SELLS}`"
                    )
                    * (key == "master_done" and not invites["done"].get(key))
                    for key, name, *_ in REFERRAL_STEPS
                ),
            ),
            (
                LIKE,
                "Rep",
                f"`{rep_of(user):,}`, `{paid}` of `{REP_PAID_DAILY}` paid today",
            ),
            (
                "💬",
                "Topics",
                f"`{len(settled(APPROVED, user))}` approved, "
                f"`{len(settled(REJECTED, user))}` turned down",
            ),
        )
    ]
    people = invited_by(MAIN_GUILD_ID, user).get(month)
    if people:
        economy = bot.get_cog("CurrencySystem")
        card = await invitees(economy, member.guild, user, month, people, False)
        shown = [
            f"<@{member_id}>: `{row['beans']:,}` {BEAN_EMOTE}, "
            f"`{row['tokens']:,}` {TOKEN_EMOTE}, {row['brew']}"
            + (f", {row['flag'].capitalize()}" if row["flag"] else "")
            + ", Left the server" * (not row["here"])
            for member_id, row in zip(people, card["people"])
            if row
        ]
        more = len(people) - len(shown)
        texts.append(
            f"### {INVITES_EMOTE} Invited in {month_name(month)}, `{len(people)}`\n"
            + "\n".join(shown)
            + (f"\n-# and `{more}` more" if more else "")
        )
    return texts


def invite_months(member):
    """The months a member invited someone in, newest first."""
    return sorted(invited_by(MAIN_GUILD_ID, member.id), reverse=True)[:25]


def history(member, weeks_ago, only):
    """The week's table for each system, then the latest lines, all or one system."""
    user = member.id
    week = ledger.week_key(datetime.now(timezone.utc) - timedelta(weeks=weeks_ago))
    paid = record.week(user, week)
    kept = record.history(user)
    lines = [told(entry) for entry in kept if only in (None, entry.get("system"))]
    return [
        f"### {ledger.week_name(week)}\n"
        + ("```\n" + "\n".join(table(paid)) + "```" if paid else EMPTY),
        f"### Latest{f', {only}' if only else ''}\n"
        + ("\n".join(lines[:SHOWN]) or EMPTY),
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


async def snapshot(bot, member):
    """Every page but History as it reads now, for a log message to keep.
    The pages are read side by side, off the bot's own loop, so it is quick
    and the bot keeps answering."""
    total = await xp_total(bot, member.id) or 0

    def read(page):
        return asyncio.run(
            page(bot, member, total) if page is counter else page(bot, member)
        )

    texts = await asyncio.gather(
        *(asyncio.to_thread(read, page) for page in READ.values())
    )
    return dict(zip(READ, texts))


async def setup(bot):
    pass
