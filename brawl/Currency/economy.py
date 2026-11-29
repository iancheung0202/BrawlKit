"""/economy: the staff panel for seeing the economy and changing a member's part."""

import discord
from discord import app_commands
from discord.ext import commands

from brawl.Currency import events, ledger, memberpage, record, settings, wallet
from brawl.Currency.access import ADJUST, MANAGE, VIEW, denied, tier
from brawl.Currency.boss import start_inspection
from brawl.Currency.config import ORDER_LABELS
from brawl.Currency.db import u_mega_boxes, u_star_drops
from brawl.Currency.helper import (
    BEAN_EMOTE,
    COMMUNITY_LEAD,
    COMMUNITY_MANAGER,
    ECONOMY_ACTIONS,
    ECONOMY_LOG,
    MEGA_BOX_EMOTE,
    MODERATOR,
    STAR_DROP_EMOTE,
    SUPER_MODERATOR,
    TOKEN_EMOTE,
    TRIAL_STAFF,
    XP_EMOTE,
)
from brawl.Currency.invitetracker import add_invites
from brawl.Currency.quests import order_tasks, update_quest
from brawl.TeamFinder.reputationSystem import LIKE, add_rep, rep_of
from brawl.Utility.style import GOLD, GREEN, NO, RED, YES

TABS = ("Overview", "Member", "Settings", "Log", "Help")
SHOWN = 10  # lines of the actions log
# What staff can change for a member: its name, and whether it can be taken away.
CHANGES = {
    "beans": (f"Beans {BEAN_EMOTE}", True),
    "tokens": (f"Tokens {TOKEN_EMOTE}", True),
    "star_drops": (f"Star Drops {STAR_DROP_EMOTE}", True),
    "mega_boxes": (f"Mega Boxes {MEGA_BOX_EMOTE}", True),
    "xp": (f"XP {XP_EMOTE}", True),
    "rep": (f"Rep {LIKE}", True),
    "invites": ("Invites", True),
    **{task: (f"Today's Order: {name}", False) for task, name in ORDER_LABELS.items()},
}
NOW = "View member now"  # the button on a snapshot
TOO_OLD = f"It has been too long to view this snapshot. They are kept {record.KEEP_DAYS} days."
EVERY = "every"
RESET = "xp_reset"
ITEMS = {
    "star_drops": (u_star_drops, "star_drop"),
    "mega_boxes": (u_mega_boxes, "mega_box"),
}
HELP = f"""### Who can do what
<@&{TRIAL_STAFF}>, <@&{MODERATOR}>: see Overview, Member and Log.
<@&{SUPER_MODERATOR}>: also change a member's Beans, Tokens, items, XP, rep, invites and order.
<@&{COMMUNITY_MANAGER}>, <@&{COMMUNITY_LEAD}>: also Settings, and editing the shop.
### The two logs
<#{ECONOMY_ACTIONS}>: what staff changed, with who and why.
<#{ECONOMY_LOG}>: what the game paid and took.
### Rules
Every change needs a reason and is logged. There are no limits."""


def whole(text):
    """A typed amount as a number, or None when it is not one."""
    try:
        return int(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None


async def apply(bot, guild, member, what, amount):
    """Makes one staff change and returns what the member has now."""
    if what in ("beans", "tokens"):
        beans, tokens = await wallet.change(member.id, **{what: amount}, reason="staff")
        return beans if what == "beans" else tokens
    if what in ITEMS:
        ref, name = ITEMS[what]
        have = max((ref(member.id).get() or 0) + amount, 0)
        ref(member.id).set(have)
        if amount > 0:
            ledger.item(name, dropped=amount)
        return have
    levels = bot.get_cog("Leveling")
    if what == RESET:
        await levels.reset(member.id, guild.id)
        return 0
    if what == "xp":
        await levels.add_xp(member.id, guild.id, amount)
        return await levels.level_of(member.id, guild.id)
    if what == "rep":
        await add_rep(member, amount)
        return rep_of(member.id)
    if what == "invites":
        return add_invites(guild.id, member.id, amount)
    await update_quest(member.id, guild.id, {what: amount}, bot)
    done = {task: data["current"] for task, _, data, _ in order_tasks(member.id)}
    return done.get(what, 0)


def said(what, amount, member):
    """What a staff member did in one change, to go after their name."""
    if what == RESET:
        return f"reset the XP of {member.mention}"
    much = f"`{abs(amount):,}` **{CHANGES[what][0]}**"
    if what in ORDER_LABELS:
        return f"added {much} for {member.mention}"
    return f"{'gave' if amount > 0 else 'took'} {much} {'to' if amount > 0 else 'from'} {member.mention}"


class Change(discord.ui.Modal):
    """Asks for the amount and the reason, then makes the change and logs it."""

    amount = discord.ui.TextInput(label="Amount", max_length=12)
    reason = discord.ui.TextInput(
        label="Reason", placeholder="Shown in the log", max_length=200
    )
    sure = discord.ui.TextInput(label="Type RESET to confirm", max_length=5)

    def __init__(self, panel, what):
        name = "Reset XP" if what == RESET else CHANGES[what][0].split(" <")[0]
        super().__init__(title=name[:45])
        self.panel, self.what = panel, what
        self.signed = what != RESET and CHANGES[what][1]
        self.amount.placeholder = "500, or -500 to take away" if self.signed else "1"
        self.remove_item(self.amount if what == RESET else self.sure)

    async def on_submit(self, interaction: discord.Interaction):
        amount = 0 if self.what == RESET else whole(self.amount.value)
        wrong = (
            "Type RESET to confirm."
            if self.what == RESET and self.sure.value.strip() != "RESET"
            else (
                "The amount must be a whole number, not 0."
                if self.what != RESET and not amount
                else "This can only go up." if amount < 0 and not self.signed else None
            )
        )
        if wrong:
            return await interaction.response.send_message(
                f"{NO} {wrong}", ephemeral=True
            )
        panel = self.panel
        await interaction.response.defer()
        now = await apply(
            interaction.client, interaction.guild, panel.member, self.what, amount
        )
        await events.emit(
            "action",
            panel.member.id,
            text=said(self.what, amount, panel.member),
            by=interaction.user,
            why=self.reason.value,
            detail=f"Now {'level ' * (self.what in ('xp', RESET))}`{now:,}`",
            color=RED if self.what == RESET else GOLD,
        )
        await panel.look_up(interaction.client)
        panel.lay_out()
        await interaction.edit_original_response(view=panel)


class Setting(discord.ui.Modal):
    """Asks for a setting's new number and the reason, then changes it for everyone."""

    number = discord.ui.TextInput(label="New number", required=False, max_length=12)
    reason = discord.ui.TextInput(
        label="Reason", placeholder="Shown in the log", max_length=200
    )

    def __init__(self, panel, key):
        group, name, default = settings.SETTINGS[key]
        super().__init__(title=f"{group}: {name}"[:45])
        self.panel, self.key = panel, key
        self.number.default = str(settings.get(key))
        self.number.placeholder = f"Leave empty for the default, {default:,}"

    async def on_submit(self, interaction: discord.Interaction):
        typed = self.number.value.strip()
        new = whole(typed) if typed else None
        wrong = (
            "The number must be a whole number, 0 or more."
            if typed and (new is None or new < 0)
            else (
                "The boss visits half before noon UTC and half after, so use an even number."
                if self.key == "boss_visits" and new and new % 2
                else None
            )
        )
        if wrong:
            return await interaction.response.send_message(
                f"{NO} {wrong}", ephemeral=True
            )
        group, name, default = settings.SETTINGS[self.key]
        old, now = settings.get(self.key), settings.change(self.key, new)
        await events.emit(
            "action",
            0,
            text=f"changed **{group}, {name}**",
            by=interaction.user,
            why=self.reason.value,
            detail=f"Now `{now:,}` (was `{old:,}`, default `{default:,}`)",
        )
        await self.panel.show(interaction)


class Switch(discord.ui.Modal):
    """Asks why, then closes a system or opens it again."""

    reason = discord.ui.TextInput(
        label="Reason", placeholder="Shown in the log", max_length=200
    )

    def __init__(self, panel, system):
        self.panel, self.system = panel, system
        self.close = not settings.paused(system)
        name = settings.SWITCHES[system]
        super().__init__(title=f"{'Close' if self.close else 'Open'}: {name}"[:45])

    async def on_submit(self, interaction: discord.Interaction):
        settings.pause(self.system, self.close)
        await events.emit(
            "action",
            0,
            text=(
                f"closed **{settings.SWITCHES[self.system]}**"
                if self.close
                else f"opened **{settings.SWITCHES[self.system]}** again"
            ),
            by=interaction.user,
            why=self.reason.value,
            color=RED if self.close else GREEN,
        )
        await self.panel.show(interaction)


def actions(user_id=None):
    """The latest staff changes, newest first; for or by one member when given."""
    saved = (record.root().child("actions").get() or {}).values()
    kept = [
        entry
        for entry in saved
        if not user_id or user_id in (entry.get("member"), entry.get("by"))
    ]
    return kept[::-1][:SHOWN]


class Panel(ledger.EconomyView):
    """The staff panel: one box with a tab row and the chosen tab under it."""

    def __init__(self, staff):
        self.staff, self.tab = staff, TABS[0]
        self.member, self.only = None, None
        self.page, self.read, self.system, self.month = "Counter", [], None, None
        super().__init__()

    async def show(self, interaction):
        self.lay_out()
        await interaction.response.edit_message(view=self)

    async def look_up(self, bot):
        """Reads the chosen member's page, since some of it has to be waited for."""
        if self.page == "Community":
            self.read = await memberpage.community(bot, self.member, self.month)
        elif self.page in memberpage.READ:
            self.read = await memberpage.READ[self.page](bot, self.member)

    def tabs(self):
        row = discord.ui.ActionRow()
        for name in TABS:
            on = name == self.tab
            button = discord.ui.Button(
                label=name,
                disabled=on,
                style=discord.ButtonStyle.blurple if on else discord.ButtonStyle.grey,
            )

            async def go(interaction: discord.Interaction, name=name):
                self.tab = name
                await self.turn(interaction)

            button.callback = go
            row.add_item(button)
        return row

    def picker(self, field, placeholder):
        menu = discord.ui.UserSelect(placeholder=placeholder)

        async def pick(interaction: discord.Interaction):
            setattr(self, field, menu.values[0])
            if field == "member":
                self.month = None
                await self.look_up(interaction.client)
            await self.show(interaction)

        menu.callback = pick
        return discord.ui.ActionRow(menu)

    def changer(self):
        tasks = [task for task, _, _, done in order_tasks(self.member.id) if not done]
        menu = discord.ui.Select(
            placeholder="Change something",
            options=[
                discord.SelectOption(label=name.split(" <")[0], value=what)
                for what, (name, _) in CHANGES.items()
                if what not in ORDER_LABELS or what in tasks
            ]
            + [discord.SelectOption(label="Reset XP", value=RESET)],
        )

        async def ask(interaction: discord.Interaction):
            await interaction.response.send_modal(Change(self, menu.values[0]))

        menu.callback = ask
        return discord.ui.ActionRow(menu)

    def page_menu(self):
        menu = discord.ui.Select(
            options=[
                discord.SelectOption(
                    label=name, value=name, emoji=emoji, default=name == self.page
                )
                for name, emoji in memberpage.PAGES.items()
            ]
        )

        async def turn(interaction: discord.Interaction):
            self.page = menu.values[0]
            await self.look_up(interaction.client)
            await self.show(interaction)

        menu.callback = turn
        return discord.ui.ActionRow(menu)

    def month_menu(self, months):
        menu = discord.ui.Select(
            placeholder="See who they invited",
            options=[
                discord.SelectOption(
                    label=memberpage.month_name(month),
                    value=month,
                    default=month == self.month,
                )
                for month in months
            ],
        )

        async def pick(interaction: discord.Interaction):
            self.month = menu.values[0]
            await interaction.response.defer()
            await self.look_up(interaction.client)
            self.lay_out()
            await interaction.edit_original_response(view=self)

        menu.callback = pick
        return discord.ui.ActionRow(menu)

    def filter_menu(self, systems):
        menu = discord.ui.Select(
            placeholder="Show one system",
            options=[discord.SelectOption(label="Every system", value=EVERY)]
            + [
                discord.SelectOption(label=name, default=name == self.system)
                for name in systems
            ],
        )

        async def pick(interaction: discord.Interaction):
            self.system = None if menu.values[0] == EVERY else menu.values[0]
            await self.show(interaction)

        menu.callback = pick
        return discord.ui.ActionRow(menu)

    def member_tab(self):
        ui = discord.ui
        parts = [self.picker("member", "Pick a member")]
        if not self.member:
            return [ui.TextDisplay("## Member"), *parts]
        extras = []
        if self.page == "History":
            texts, systems = memberpage.history(
                self.member, self.weeks_ago, self.system
            )
            extras = [
                *([self.filter_menu(systems)] if systems else []),
                ui.ActionRow(
                    self.turner(ledger.OLDER, self.weeks_ago + 1),
                    ui.Button(label=ledger.ago(self.weeks_ago), disabled=True),
                    self.turner(ledger.NEWER, self.weeks_ago - 1),
                ),
            ]
        else:
            texts = self.read
            months = self.page == "Community" and memberpage.invite_months(self.member)
            extras = [self.month_menu(months)] if months else []
        shown = []
        for text in texts:
            shown += [ui.Separator(), ui.TextDisplay(text)]
        return [
            ui.TextDisplay(f"## {self.member.mention}"),
            *parts,
            self.page_menu(),
            *shown,
            *extras,
            *([ui.Separator(), self.changer()] if tier(self.staff) >= ADJUST else []),
        ]

    def asker(self, placeholder, options, modal):
        """A menu that opens a form for the thing picked."""
        menu = discord.ui.Select(
            placeholder=placeholder,
            options=[
                discord.SelectOption(label=label, value=value, description=note)
                for value, label, note in options
            ],
        )

        async def ask(interaction: discord.Interaction):
            await interaction.response.send_modal(modal(self, menu.values[0]))

        menu.callback = ask
        return discord.ui.ActionRow(menu)

    def boss_sender(self):
        menu = discord.ui.ChannelSelect(
            placeholder="Send the boss to a channel",
            channel_types=[discord.ChannelType.text],
        )

        async def send(interaction: discord.Interaction):
            channel = interaction.guild.get_channel(menu.values[0].id)
            await interaction.response.defer()
            await start_inspection(interaction.client.get_cog("Daily"), channel)
            await events.emit(
                "action",
                0,
                text=f"sent the **boss** to {channel.mention}",
                by=interaction.user,
            )

        menu.callback = send
        return discord.ui.ActionRow(menu)

    def settings_tab(self):
        ui = discord.ui
        if tier(self.staff) < MANAGE:
            return [ui.TextDisplay(f"## Settings\n{denied(MANAGE)}")]
        groups, numbers = {}, []
        for key, (group, name, default) in settings.SETTINGS.items():
            now = settings.get(key)
            was = f" (default `{default:,}`)" if now != default else ""
            groups.setdefault(group, []).append(f"{name} `{now:,}`{was}")
            numbers.append((key, f"{group}: {name}", f"Now {now:,}"))
        switches = [
            (system, name, "Closed" if settings.paused(system) else "Open")
            for system, name in settings.SWITCHES.items()
        ]
        return [
            ui.TextDisplay(
                "## Settings\n"
                + "\n".join(
                    f"**{group}:** " + ", ".join(rows) for group, rows in groups.items()
                )
            ),
            self.asker("Change a number", numbers, Setting),
            ui.Separator(),
            ui.TextDisplay(
                "### Open and closed\n"
                + "\n".join(
                    f"{NO if state == 'Closed' else YES} {name}: {state.lower()}"
                    for _, name, state in switches
                )
            ),
            self.asker("Close or open a system", switches, Switch),
            ui.Separator(),
            self.boss_sender(),
            ui.TextDisplay("-# Boss visits a day starts with the next UTC day."),
        ]

    def log_tab(self):
        ui = discord.ui
        lines = [
            memberpage.told(entry) for entry in actions(self.only and self.only.id)
        ]
        whose = f" for or by {self.only.mention}" if self.only else ""
        return [
            ui.TextDisplay(f"## Staff changes{whose}"),
            ui.TextDisplay("\n".join(lines) or memberpage.EMPTY),
            self.picker("only", "Show one member or staff member"),
            ui.TextDisplay(
                f"-# All of them: <#{ECONOMY_ACTIONS}>. "
                f"What the game did: <#{ECONOMY_LOG}>."
            ),
        ]

    def lay_out(self):
        self.clear_items()
        parts = {
            "Overview": self.week,
            "Member": self.member_tab,
            "Settings": self.settings_tab,
            "Log": self.log_tab,
            "Help": lambda: [discord.ui.TextDisplay(f"## Staff help\n{HELP}")],
        }[self.tab]()
        self.add_item(discord.ui.Container(self.tabs(), discord.ui.Separator(), *parts))


async def inspect(interaction, user_id):
    """Opens the member of a log message in the staff panel."""
    if tier(interaction.user) < VIEW:
        return await interaction.response.send_message(denied(VIEW), ephemeral=True)
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.NotFound:
        return await interaction.followup.send(
            f"{NO} <@{user_id}> is no longer in the server.", ephemeral=True
        )
    panel = Panel(interaction.user)
    panel.tab, panel.member = "Member", member
    await panel.look_up(interaction.client)
    panel.lay_out()
    await interaction.followup.send(view=panel, ephemeral=True)


class Snapshot(discord.ui.LayoutView):
    """A member's pages as a log message saved them."""

    def __init__(self, saved, page="Counter"):
        super().__init__()
        self.saved, self.page = saved, page
        self.lay_out()

    def page_menu(self):
        menu = discord.ui.Select(
            options=[
                discord.SelectOption(
                    label=name,
                    emoji=memberpage.PAGES[name],
                    default=name == self.page,
                )
                for name in self.saved["pages"]
            ]
        )

        async def turn(interaction: discord.Interaction):
            self.page = menu.values[0]
            self.lay_out()
            await interaction.response.edit_message(view=self)

        menu.callback = turn
        return discord.ui.ActionRow(menu)

    def lay_out(self):
        ui = discord.ui
        self.clear_items()
        now = ui.Button(label=NOW)

        async def look(interaction: discord.Interaction):
            await inspect(interaction, int(self.saved["member"]))

        now.callback = look
        shown = []
        for text in self.saved["pages"][self.page]:
            shown += [ui.Separator(), ui.TextDisplay(text)]
        self.add_item(
            ui.Container(
                ui.Section(
                    f"## <@{self.saved['member']}>\n"
                    f"-# Snapshot from <t:{self.saved['at']}:F>",
                    accessory=now,
                ),
                self.page_menu(),
                *shown,
            )
        )


async def snapshot(interaction, day, key):
    """Opens the member as a log message saved them."""
    if tier(interaction.user) < VIEW:
        return await interaction.response.send_message(denied(VIEW), ephemeral=True)
    await interaction.response.defer(ephemeral=True, thinking=True)
    saved = record.snapshot(day, key)
    if not saved:
        return await interaction.followup.send(f"{NO} {TOO_OLD}", ephemeral=True)
    await interaction.followup.send(view=Snapshot(saved), ephemeral=True)


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="economy", description="See and manage the cafe economy (Staff only)"
    )
    @app_commands.default_permissions(manage_messages=True)
    async def economy(self, interaction: discord.Interaction):
        if tier(interaction.user) < VIEW:
            return await interaction.response.send_message(denied(VIEW), ephemeral=True)
        ledger.save()
        panel = Panel(interaction.user)
        await interaction.response.send_message(view=panel, ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        """Answers the button of a log message, which sits beside the text
        where discord.py does not look for buttons of its own."""
        pressed = (interaction.data or {}).get("custom_id") or ""
        if interaction.type != discord.InteractionType.component:
            return
        if pressed.startswith(record.SNAPSHOT):
            await snapshot(interaction, *pressed[len(record.SNAPSHOT) :].split(":"))
        elif pressed.startswith(record.INSPECT):
            await inspect(interaction, int(pressed[len(record.INSPECT) :]))


async def setup(bot):
    await bot.add_cog(Economy(bot))
