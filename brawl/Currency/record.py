"""Writes down what happens in the economy: for each member, and in the two
staff log channels."""

import asyncio
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands
from firebase_admin import db

from brawl.Currency import events
from brawl.Currency.db import G_ROOT
from brawl.Currency.helper import (
    BEAN_EMOTE,
    CALENDAR_EMOTE,
    CHAT_EMOTE,
    COMMUNITY_EMOTE,
    ECONOMY_ACTIONS,
    ECONOMY_LOG,
    EFFECT_EMOTE,
    INVITES_EMOTE,
    MAIN_GUILD_ID,
    MEGA_BOX_EMOTE,
    OVERVIEW_EMOTE,
    PASS_EMOTE,
    QUEST_EMOTE,
    SHOP_EMOTE,
    STAMP_EMOTE,
    STAR_DROP_EMOTE,
    TABLE_EMOTE,
    TOKEN_EMOTE,
    XP_EMOTE,
)
from brawl.Utility.style import BLUE, BROWN, GOLD, GREEN, ORANGE, PURPLE, RED

POST_SECONDS = 0.25
QUIET_SECONDS = 1  # an action's lines wait this long for more from the same action
LONGEST_SECONDS = 15  # and never longer than this
NEAR_SECONDS = 10  # how old a click or message may be to have caused a line
SAVE_SECONDS = 300
KEPT = 50  # lines kept for each member
LINES = 20  # lines in one log message
LONGEST = 3500  # characters of them Discord is sent, under its limit of 4,000
LOOK, JUMP = "View member snapshot", "Jump to message"  # a log message's buttons
KEEP_DAYS = 30  # how long a snapshot can be opened
EMOTES = {"beans": BEAN_EMOTE, "tokens": TOKEN_EMOTE, "stamps": STAMP_EMOTE}
DROPS = "Star Drops and Mega Boxes"
ICONS = {
    "Chat": CHAT_EMOTE,
    "Thermometer": "🌡️",
    "Clock in": CALENDAR_EMOTE,
    "Today's Order": QUEST_EMOTE,
    "Level up": XP_EMOTE,
    "Brewing": "☕",
    "Shop": SHOP_EMOTE,
    DROPS: STAR_DROP_EMOTE,
    "Boss inspection": "👔",
    "Table weekly goal": TABLE_EMOTE,
    "Top table": TABLE_EMOTE,
    "Invites": INVITES_EMOTE,
    "Games": "🎲",
    "Welcome button": INVITES_EMOTE,
    "Topics": "💬",
    "Team finder rep": COMMUNITY_EMOTE,
    "First shift": "🎓",
    "Pass redeemed": PASS_EMOTE,
    "Stamp Card": STAMP_EMOTE,
    "Items": EFFECT_EMOTE,
}
COLORS = {  # earning is green unless the system is named here
    "Brewing": BROWN,
    "Shop": BLUE,
    "Pass redeemed": BLUE,
    "Items": BLUE,
    "Star Drops and Mega Boxes": PURPLE,
    "Games": ORANGE,
    "Boss inspection": RED,
    "Golden Bean": GOLD,
}
INSPECT = "economy:inspect:"  # the button id of the member as they are now
SNAPSHOT = "economy:snapshot:"  # and of a snapshot, followed by its day and key
QUIET = discord.AllowedMentions.none()

groups = {}  # (member, their click or message), the lines it has caused so far
places = {}  # member, when and where they last clicked or wrote
kept = defaultdict(list)  # member, lines waiting to be saved
totals = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))


def root():
    return db.reference(f"{G_ROOT}/{MAIN_GUILD_ID}/record")


def member(user_id):
    return root().child(f"members/{user_id}")


def amounts(**changes):
    """Changes as text, like +200 Beans; nothing for the ones that are zero."""
    return ", ".join(
        f"`{amount:+,}` {EMOTES[name]}" for name, amount in changes.items() if amount
    )


def count(week, user_id, source, **changes):
    """Adds to what one system paid and took from one member this week."""
    row = totals[(week, str(user_id))][source]
    row["uses"] += 1
    for name, amount in changes.items():
        if amount:
            row[name if amount > 0 else f"{name}_spent"] += abs(amount)


def log(user_id, system, text, change="", icon=None):
    """One thing the game did for a member, for the log channel and their history.

    Lines that follow the same click or message of the member are one action,
    so they are posted as one message. icon is the emoji to show when the
    system's own is not the right one."""
    now = time.time()
    at, source = places.get(int(user_id), (0, None))
    source = source if now - at <= NEAR_SECONDS else None
    group = groups.setdefault(
        (int(user_id), source.id if source else 0),
        {"at": now, "lines": [], "source": source},
    )
    group["last"], group["new"] = now, True  # new: the member is to be read again
    same = [line for line in group["lines"] if line[:2] == [system, text]]
    if same and change:
        same[0][2] = ", ".join(filter(None, (same[0][2], change)))
    else:
        group["lines"].append([system, text, change, icon])
    said = f"{text}: {change}" if change else text
    kept[str(user_id)].append({"at": int(now), "system": system, "text": said})


def paid(user_id, source, system, what, beans=0, tokens=0):
    """A wallet change. A staff change is left to the actions channel."""
    if source != "staff":
        log(user_id, system, what, amounts(beans=beans, tokens=tokens))


def ready(now):
    """Takes out the actions that have gone quiet, each with its member."""
    done = [
        key
        for key, group in groups.items()
        if not group["new"]
        and (
            now - group["last"] >= QUIET_SECONDS or now - group["at"] >= LONGEST_SECONDS
        )
    ]
    return [(key[0], groups.pop(key)) for key in done]


def written(user_id, group):
    """A member's action as the lines of one log message."""
    lines = [f"### <@{user_id}>"]
    for system, text, change, icon in group["lines"]:
        opened = system == DROPS and "Mega Box" in text
        icon = icon or (MEGA_BOX_EMOTE if opened else ICONS.get(system, ""))
        first = len(text) - len(text.lstrip("*"))
        lines.append(
            f"{icon} {text[:first]}{text[first:].capitalize()[0]}{text[first + 1:]}"
        )
        if change:
            lines[-1] += f": {change}"
    return lines


def snapshots(day=None):
    return root().child(f"snapshots/{day}" if day else "snapshots")


def stale(day):
    """Whether a day's snapshots are too old to be opened."""
    oldest = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    return day < f"{oldest:%Y-%m-%d}"


def keep(user_id, pages, button=None):
    """Saves a member's pages as they are now and gives the id of the button
    that opens them. button is that id when it is saved over an earlier one."""
    if button and button.startswith(SNAPSHOT):
        day, key = button[len(SNAPSHOT) :].split(":")
        ref = snapshots(day).child(key)
    else:
        day = f"{datetime.now(timezone.utc):%Y-%m-%d}"
        ref = snapshots(day).push()
    ref.set({"at": int(time.time()), "member": str(user_id), "pages": pages})
    return f"{SNAPSHOT}{day}:{ref.key}"


def snapshot(day, key):
    """A saved snapshot, or None when it is too old or gone."""
    return None if stale(day) else snapshots(day).child(key).get()


async def found(source):
    """A link to the public message a click or message led to, or None when
    only the member could see it."""
    if isinstance(source, discord.Message):
        return source.jump_url
    message = source.message
    if not message or message.flags.ephemeral:
        try:
            message = await source.original_response()
        except discord.DiscordException:
            message = None
    if not message or message.flags.ephemeral:
        return None
    return f"https://discord.com/channels/{source.guild_id}/{source.channel_id}/{message.id}"


def card(lines, color, url=None, look=None):
    """One log message in a box: its first line, then the rest, each with a
    button on its right. One button opens the member as look says, and the
    other goes to where it happened."""
    ui = discord.ui
    buttons = [ui.Button(label=JUMP, url=url)] if url else []
    if look:
        buttons.insert(
            0,
            ui.Button(
                label=LOOK,
                emoji=OVERVIEW_EMOTE,
                style=discord.ButtonStyle.grey,
                custom_id=look,
            ),
        )
    parts = []
    for text in filter(None, (lines[0], "\n".join(lines[1:])[:LONGEST])):
        beside = buttons.pop(0) if buttons else None
        parts.append(
            ui.Section(text, accessory=beside) if beside else ui.TextDisplay(text)
        )
    if buttons:
        parts.append(ui.ActionRow(*buttons))
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(*parts, accent_color=color))
    return view


def save():
    """Adds what was written since the last save to each member's record, and
    throws away the snapshots that are too old."""
    for day in snapshots().get(shallow=True) or {}:
        if stale(day):
            snapshots(day).delete()
    for user_id in {*kept, *(user for _, user in totals)}:
        ref = member(user_id)
        saved = ref.get() or {}
        history = [*(saved.get("lines") or []), *kept.pop(user_id, [])][-KEPT:]
        weeks = saved.get("weeks") or {}
        for week, user in [key for key in totals if key[1] == user_id]:
            for source, row in totals.pop((week, user)).items():
                old = weeks.setdefault(week, {}).setdefault(source, {})
                for name, amount in row.items():
                    old[name] = old.get(name, 0) + amount
        ref.set({"lines": history, "weeks": weeks})


def history(user_id):
    """A member's latest lines, newest first, the unsaved ones included."""
    saved = member(user_id).child("lines").get() or []
    return [*saved, *kept.get(str(user_id), [])][::-1]


def week(user_id, week):
    """What each system paid and took from a member in one week."""
    saved = member(user_id).child(f"weeks/{week}").get() or {}
    rows = {source: dict(row) for source, row in saved.items()}
    for source, row in totals.get((week, str(user_id)), {}).items():
        old = rows.setdefault(source, {})
        for name, amount in row.items():
            old[name] = old.get(name, 0) + amount
    return rows


class Record(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.saved_at = time.time()
        self.task = bot.loop.create_task(self.loop())
        events.listen("action", self.action)
        events.listen("top_table_paid", self.on_top_table_paid)

    async def on_top_table_paid(self, _, week):
        await self.action(0, f"The **top table** was paid for the week of {week}")

    @commands.Cog.listener()
    async def on_interaction(self, interaction):
        places[interaction.user.id] = (time.time(), interaction)

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.guild and not message.author.bot:
            places[message.author.id] = (time.time(), message)

    def cog_unload(self):
        self.task.cancel()
        save()

    async def loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            await asyncio.sleep(POST_SECONDS)
            try:
                await self.post()
            except Exception as error:
                print(f"Failed to post the economy log: {error}")

    async def look(self, user_id, source=None, button=None):
        """Saves the member's pages as they are now and gives the id of the
        button that opens them, or of the one that opens the member instead."""
        from brawl.Currency import memberpage

        member = getattr(source, "user", None) or getattr(source, "author", None)
        try:
            if not getattr(member, "guild", None) or member.id != user_id:
                guild = self.bot.get_guild(MAIN_GUILD_ID)
                member = guild.get_member(user_id) or await guild.fetch_member(user_id)
            pages = await memberpage.snapshot(self.bot, member)
            return keep(user_id, pages, button)
        except Exception as error:
            print(f"Failed to save a snapshot of {user_id}: {error}")
            return button or f"{INSPECT}{user_id}"

    async def send(self, channel_id, lines, color, url=None, look=None):
        channel = self.bot.get_channel(channel_id)
        if channel:
            await channel.send(
                view=card(lines, color, url, look), allowed_mentions=QUIET
            )

    async def read(self, user, group):
        """Keeps the member as they are right after the action's latest line."""
        group["new"] = False
        group["look"] = await self.look(user, group["source"], group.get("look"))

    async def tell(self, user, group):
        """Sends one finished action."""
        url = group["source"] and await found(group["source"])
        rows = group["lines"]
        color = COLORS.get(rows[0][0], GREEN)
        for start in range(0, len(rows), LINES):
            part = {**group, "lines": rows[start : start + LINES]}
            await self.send(ECONOMY_LOG, written(user, part), color, url, group["look"])

    async def post(self, now=None):
        """Sends each finished action as one message, and saves every five minutes."""
        now = now or time.time()
        for user in [user for user, (at, _) in places.items() if now - at > 60]:
            del places[user]
        new = [(key[0], group) for key, group in groups.items() if group["new"]]
        await asyncio.gather(*(self.read(*found) for found in new))
        for user, group in ready(now):
            await self.tell(user, group)
        if now - self.saved_at >= SAVE_SECONDS:
            self.saved_at = now
            await asyncio.to_thread(save)

    async def action(
        self, user_id, text, by=None, why=None, detail=None, url=None, color=GOLD
    ):
        """Something a person decided, or a notable thing, for the actions channel.

        user_id is the member it was about, or 0; by is the staff member, and
        text then starts with what they did."""
        who = by.mention if by else f"<@{user_id}>" if user_id else ""
        entry = {"at": int(time.time()), "text": f"{who} {text}".strip()}
        entry.update({"by": by.id} if by else {}, **({"why": why} if why else {}))
        if user_id:
            entry["member"] = user_id
            kept[str(user_id)].append({**entry, "system": "Staff" if by else "Cafe"})
        root().child("actions").push().set(entry)
        lines = [entry["text"], detail, why and f"**Reason:** {why}"]
        lines = [line for line in lines if line]
        look = user_id and await self.look(user_id)
        await self.send(ECONOMY_ACTIONS, lines, color, url, look)


async def setup(bot):
    await bot.add_cog(Record(bot))
