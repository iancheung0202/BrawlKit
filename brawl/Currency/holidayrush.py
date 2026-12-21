"""Holiday Rush: a community event with an end.

Chat fills a hidden meter. A full meter starts one mini-game, and only the
members whose messages filled it may play. Each winner gets a ticket. When the
event ends the member with the most tickets wins a prize, and one ticket is
drawn from everyone else's for a second.

Everything the event needs is in this file. To end it for good, delete this
file and tests/test_holidayrush.py. Nothing else in the bot refers to them.
Its saved data sits under one database node (ROOT).
"""

import asyncio
import io
import random
import time
from collections import Counter
from datetime import datetime, timezone
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands
from firebase_admin import db

from brawl.Currency import ladder, ledger, record, settings
from brawl.Currency.card import (
    GOLD,
    GREEN,
    MUTED,
    SCALE,
    WHITE,
    Card,
    faces,
    icon,
    named,
    render,
    roster,
)
from brawl.Currency.chat import effortful
from brawl.Currency.daily import runs_staff_text
from brawl.Currency.db import G_ROOT, u_mega_boxes, u_star_drops
from brawl.Currency.guide import INFO
from brawl.Currency.helper import (
    MAIN_CHAT_CHANNELS,
    MAIN_GUILD_ID,
    MEGA_BOX_EMOTE,
    STAR_DROP_EMOTE,
)
from brawl.Utility.style import BLUE
from brawl.Utility.style import GREEN as WON
from brawl.Utility.style import NO, RED, YES

# December 21, 4pm to January 2, 4pm in Pacific time.
START = datetime(2026, 12, 22, 0, tzinfo=timezone.utc).timestamp()
END = datetime(2027, 1, 3, 0, tzinfo=timezone.utc).timestamp()
PRIZE = ("Brawl Pass Plus", "kit/icon_brawl_pass_plus")
# A game starts after this many counted messages. The number is picked at
# random for every game and never shown, so nobody can wait for a full meter.
TARGET = (20, 40)
# Messages count from this cafe level, so a fresh account cannot fill the meter.
MIN_LEVEL = 2
# The winner is posted here, not in chat.
NEWS_CHANNEL = 1396565294582857738
# The winner claims the prize by opening a ticket in this category. One who has
# not by this long after the draw is passed over, and the draw runs again.
CLAIM_CATEGORY = 1390911746008420505
CLAIM_SECONDS = 24 * 3600
BOARD_ROWS = 5
# No game runs longer than this, whatever goes wrong inside it.
LIMIT_SECONDS = 300
# Where an admin plays any game with `-rush`, for no reward, to try it out.
TEST_CHANNEL = 1393570086975045763
TEST_LOOKS_BACK = 50  # who wrote these last messages there can play
# Once on each day of the event: the first game a member plays in, and their
# first win. A day turns over with the games, at 4pm Pacific.
DAILY = {
    "played": ("star_drop", u_star_drops, STAR_DROP_EMOTE, "First game today"),
    "won": ("mega_box", u_mega_boxes, MEGA_BOX_EMOTE, "First win today"),
}

# The one sentence every card uses for the rule.
RULE = f"2 {PRIZE[0]}: most tickets wins one, one is drawn"
# The two prizes: how each winner is told apart in the log and on the card.
PRIZES = {
    "top": "had the most **Holiday Rush** tickets",
    "draw": "won the **Holiday Rush** draw",
}
CHAT = "Chat to start a game"
TICKET = "🎟️"
OUTSIDE = f"{NO} This game is for members who chatted before it started. Chat now to be in the next one."
ALREADY = f"{NO} You already guessed. You get one guess."
WRONG = f"{NO} Wrong answer."
OVER = f"{NO} This game has ended."

ROOT = f"{G_ROOT}/{MAIN_GUILD_ID}/holiday_rush_event"
SWITCH = "holiday_rush"  # staff can stop games starting from /economy
settings.SWITCHES[SWITCH] = "Holiday Rush"

WORDS = (
    "shelly colt bull brock rico spike barley jessie nita dynamike primo bibi"
    " poco rosa darryl penny carl jacky gus bo emz stu piper pam frank bea nani"
    " edgar griff grom bonnie gale colette belle ash lola sam mandy maisie hank"
    " pearl larry lawrie angelo berry shade mortis tara gene max sprout byron"
    " squeak lou ruffs buster fang eve janet otis buzz charlie mico melodie lily"
    " crow leon sandy amber meg surge chester cordelius kit draco kenji"
).split()
BOSSES = ("Boss Robot", "Mega Robot", "Siege Robot")
MEMORY = "🎄 🎁 ⛄ 🔔 🍪 🦌 ❄️ 🧦 🕯️ ⭐".split()
COUNTED = "🎄 🎁 ⛄".split()
BEATS = {"Rock": "Scissors", "Scissors": "Paper", "Paper": "Rock"}
LINES = (
    [[(row, column) for column in range(3)] for row in range(3)]
    + [[(row, column) for row in range(3)] for column in range(3)]
    + [[(0, 0), (1, 1), (2, 2)], [(0, 2), (1, 1), (2, 0)]]
)
DECK = [
    (rank, suit) for rank in "A 2 3 4 5 6 7 8 9 10 J Q K".split() for suit in "♠♥♦♣"
]


def now():
    return time.time()


def day():
    """Which day of the event it is, from 0."""
    return min(max(int((now() - START) // 86400), 0), len(BATCHES) - 1)


def plural(count, word):
    return f"{count:,} {word}{'s' * (count != 1)}"


def listed(ids):
    return ", ".join(f"<@{user_id}>" for user_id in ids)


def wide(picture, height):
    return icon(picture, height).width / SCALE


def draw_board(board):
    """Who has the most tickets and how long until the draw. `/rush` adds the
    member who asked: their own row when they are not in the top."""
    rows = list(board["rows"])
    you = board.get("you")
    if you and you["row"]:
        rows.append(you["row"])
    card = Card(640, 132 + 46 * len(rows) + 46)
    card.panel(16, 24, 608, card.height - 40)
    card.tag(32, 12, "HOLIDAY RUSH", GOLD)
    card.note(24, board["ends"])
    card.icon(PRIZE[1], 36, 50, 40)
    x = 48 + wide(PRIZE[1], 40)
    card.text(x, 46, "Tickets", 26, GOLD)
    card.text(x, 80, RULE, 15, MUTED, "la", 2)
    most = max((row[1] for row in rows), default=1) or 1
    for spot, (name, tickets, avatar, place) in enumerate(rows):
        y = 116 + spot * 46
        card.avatar(avatar, 36, y, 34, 8)
        mine = you and place == you["place"]
        name = card.fit(f"{place}. {named(name)}", 15, 360)
        card.text(82, y - 2, name, 15, GOLD if mine else WHITE, "la", 2)
        card.bar(82, y + 18, 440, 14, tickets / most, GOLD)
        card.text(604, y + 6, f"{tickets:,}", 20, WHITE, "ra")
    foot = card.height - 44
    left = you["line"] if you else plural(board["players"], "member") + " in"
    card.text(36, foot, left, 15, MUTED, "la", 2)
    card.text(604, foot, CHAT, 15, GOLD, "ra", 2)
    return card.jpg()


def draw_winner(win):
    """A winner: the member with the most tickets, or the one whose ticket was drawn."""
    card = Card.strip(foot=True)
    card.tag(32, 12, "HOLIDAY RUSH", GREEN)
    card.avatar(win["avatar"], 36, 44, 72)
    card.text(128, 46, card.fit(named(win["name"]), 18, 330), 18, MUTED, "la", 2)
    card.text(128, 70, f"Wins {PRIZE[0]}", 28, GOLD)
    card.icon(PRIZE[1], 604 - wide(PRIZE[1], 56), 50, 56)
    card.text(36, card.foot, win["line"], 15, MUTED, "la", 2)
    held = f"Had {plural(win['tickets'], 'ticket')}"
    card.text(604, card.foot, held, 15, GOLD, "ra", 2)
    return card.jpg()


def draw_typed(text):
    """What a typing game asks for, as a picture so it cannot be pasted."""
    card = Card.strip(small=True)
    card.text(320, 48, card.fit(text, 30, 560), 30, WHITE, "ma")
    return card.jpg()


def guide():
    """The buttons under a game's result: the standings, and how to see them."""
    view = discord.ui.View(timeout=None)
    for more in (
        {"emoji": INFO, "custom_id": "rush_info"},
        {"label": "Use /rush to view tickets", "disabled": True},
    ):
        view.add_item(discord.ui.Button(style=discord.ButtonStyle.grey, **more))
    return view


async def tell(interaction, text):
    await interaction.response.send_message(text, ephemeral=True)


class Round:
    """One game being played: where, by whom, and the chat messages it takes."""

    def __init__(self, bot, channel, pool, title):
        self.bot, self.channel, self.pool, self.title = bot, channel, set(pool), title
        self.inbox = asyncio.Queue()
        self.wants = None  # which chat messages are answers; None for a button game
        self.message = None
        self.played = set()  # who pressed a button or typed an answer

    def takes(self, message):
        """Whether a chat message is an answer to this game and not chat."""
        return bool(
            self.wants
            and message.channel.id == self.channel.id
            and message.author.id in self.pool
            and self.wants(message.content.strip())
        )

    def embed(self, text, color=BLUE):
        return discord.Embed(title=self.title, description=text, color=color)

    async def post(self, text, view=None, players=None, file=None):
        """Posts the game, with a ping for the members who can play it."""
        embed = self.embed(text)
        more = {"view": view} if view else {}
        if file:
            embed.set_image(url=f"attachment://{file.filename}")
            more["file"] = file
        self.message = await self.channel.send(
            content=listed(players or sorted(self.pool)), embed=embed, **more
        )
        return self.message

    async def show(self, **changes):
        try:
            await self.message.edit(**changes)
        except discord.HTTPException:
            pass

    async def said(self, until):
        """The next answer typed before `until`, or None."""
        try:
            return await asyncio.wait_for(self.inbox.get(), max(until - now(), 0))
        except asyncio.TimeoutError:
            return None

    async def wait(self, view, seconds):
        """Waits for a view to end or its time to run out, then turns it off."""
        try:
            await asyncio.wait_for(view.done.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        view.end()
        await self.show(view=view)

    async def members(self, count):
        """This many members picked at random from those who can play."""
        guild = self.channel.guild
        found = [member for member in await roster(guild, sorted(self.pool)) if member]
        return random.sample(found, count) if len(found) >= count else []


class Play(discord.ui.View):
    """A game's buttons. They only answer the members who can play."""

    def __init__(self, game, players=None):
        super().__init__(timeout=None)
        self.game = game
        self.players = set(players or game.pool)
        self.done = asyncio.Event()

    async def interaction_check(self, interaction):
        if interaction.user.id in self.players and not self.done.is_set():
            self.game.played.add(interaction.user.id)
            return True
        await tell(interaction, OVER if self.done.is_set() else OUTSIDE)
        return False

    def button(self, press, row=None, **look):
        look.setdefault("style", discord.ButtonStyle.grey)
        button = discord.ui.Button(row=row, **look)
        button.callback = partial(press, button)
        self.add_item(button)
        return button

    def end(self):
        for child in self.children:
            child.disabled = True
        self.done.set()
        self.stop()


def first(winner, how, nobody):
    """What a game with one winner gives back."""
    return ([winner], f"<@{winner}> {how}.") if winner else ([], nobody)


class Pick(Play):
    """Buttons of which some are right; the first right press wins."""

    def __init__(self, game, options, once=True, barred=None):
        super().__init__(game)
        self.once, self.barred = once, barred
        self.guessed, self.winner = set(), None
        for spot, (right, look) in enumerate(options):
            self.button(self.press, spot // 5, **look).right = right

    async def press(self, button, interaction):
        user_id = interaction.user.id
        if user_id == self.barred:
            return await tell(
                interaction, f"{NO} This one is yours, so you can't guess."
            )
        if self.once and user_id in self.guessed:
            return await tell(interaction, ALREADY)
        self.guessed.add(user_id)
        if button.right:
            self.winner = user_id
            button.style = discord.ButtonStyle.green
            self.end()
        elif self.once:
            if self.guessed >= self.players - {self.barred}:
                self.end()  # nobody is left to guess
            return await tell(interaction, WRONG)
        else:
            button.disabled, button.style = True, discord.ButtonStyle.red
        await interaction.response.edit_message(view=self)


async def pick(game, text, options, seconds=60, file=None, **rules):
    """Runs a first-right-press game; gives the winner or None."""
    view = Pick(game, options, **rules)
    await game.post(text, view, file=file)
    await game.wait(view, seconds)
    return view.winner


async def race(game, text, right, near, seconds=60, file=None):
    """Runs a first-to-type-it game; gives the winner or None."""
    game.wants = lambda typed: right(typed) or near(typed)
    await game.post(text, file=file)
    until = now() + seconds
    while answer := await game.said(until):
        won = right(answer.content.strip())
        try:
            await answer.add_reaction(YES if won else NO)
        except discord.HTTPException:
            pass
        if won:
            return answer.author.id
    return None


async def boss(game):
    name, life = random.choice(BOSSES), random.randint(3000, 8000)
    view, hits, left = Play(game), {}, [life]

    def board():
        top = sorted(hits, key=hits.get, reverse=True)[:5]
        rows = "\n".join(f"{n}. <@{u}> `{hits[u]:,}`" for n, u in enumerate(top, 1))
        full = round(left[0] / life * 15)
        return (
            f"**{name}** is here! Press **Attack** to beat it before it leaves."
            f" The most damage wins.\n\n`[{'█' * full}{'░' * (15 - full)}]`"
            f" `{left[0]:,}/{life:,}`\n\n{rows}"
        )

    async def attack(button, interaction):
        if left[0] <= 0:
            return await interaction.response.defer()
        damage = random.randint(50, 150) * (2 if random.random() < 0.15 else 1)
        damage = min(damage, left[0])
        left[0] -= damage
        hits[interaction.user.id] = hits.get(interaction.user.id, 0) + damage
        if left[0] <= 0:
            view.end()
        await interaction.response.edit_message(embed=game.embed(board()), view=view)

    view.button(attack, label="Attack", emoji="⚔️", style=discord.ButtonStyle.red)
    await game.post(board(), view)
    await game.wait(view, 60)
    if left[0] > 0:
        return [], f"**{name}** got away."
    best = max(hits, key=hits.get)
    return [
        best
    ], f"**{name}** is beaten! <@{best}> did the most damage (`{hits[best]:,}`)."


async def typed_picture(game, shown, wanted, text):
    """A race to type what a picture asks for."""
    winner = await race(
        game,
        text,
        lambda typed: typed.lower() == wanted.lower(),
        lambda typed: sum(a == b for a, b in zip(typed.lower(), wanted.lower()))
        >= len(wanted) // 2,
        file=await render(draw_typed, shown, name="rush"),
    )
    return first(winner, "typed it first", f"Nobody typed it. It was `{wanted}`.")


async def quicktype(game):
    wanted = " ".join(random.sample(WORDS, 4)).title()
    return await typed_picture(game, wanted, wanted, "First to type this in chat wins.")


async def reverse(game):
    shown = "".join(random.choices("0123456789", k=8))
    text = "First to type these numbers **backwards** in chat wins."
    return await typed_picture(game, shown, shown[::-1], text)


async def unscramble(game):
    word = random.choice([word for word in WORDS if len(set(word)) > 1])
    mixed = word
    while mixed == word:
        mixed = "".join(random.sample(word, len(word)))
    winner = await race(
        game,
        f"First to unscramble this Brawler's name in chat wins.\n# `{mixed}`",
        lambda typed: typed.lower() == word,
        lambda typed: Counter(typed.lower()) == Counter(word),
    )
    return first(
        winner,
        f"unscrambled `{mixed}` to `{word}` first",
        f"Nobody got it. It was `{word}`.",
    )


async def counting(game):
    grid = [random.choices(COUNTED + ["⬛"], k=8) for _ in range(5)]
    wanted = random.choice(COUNTED)
    number = sum(row.count(wanted) for row in grid)
    drawn = "\n".join("".join(row) for row in grid)
    winner = await race(
        game,
        f"{drawn}\n\nFirst to type how many {wanted} there are wins.",
        lambda typed: typed == str(number),
        str.isdecimal,
    )
    return first(
        winner,
        f"counted `{number}` {wanted} first",
        f"Nobody counted right. There were `{number}` {wanted}.",
    )


async def egg_walk(game):
    game.wants = str.isdecimal
    await game.post(
        "Count from 1 to 10 in chat, one number per message. **Nobody may count"
        " twice in a row.** Everyone who counts wins if you reach 10."
    )
    until, number, last, counted = now() + 90, 1, None, []
    while number <= 10:
        answer = await game.said(until)
        if answer is None:
            return [], f"The count stopped at `{number - 1}`."
        author, right = answer.author.id, answer.content.strip() == str(number)
        try:
            await answer.add_reaction(YES if right and author != last else NO)
        except discord.HTTPException:
            pass
        if not right:
            return (
                [],
                f"<@{author}> typed the wrong number. The next one was `{number}`.",
            )
        if author == last:
            return [], f"<@{author}> counted twice in a row, so the count is over."
        number, last = number + 1, author
        counted += [author] * (author not in counted)
    return counted, "The count reached 10!"


async def watermelon(game):
    look = {"label": "Pick Up", "emoji": "🍉"}
    winner = await pick(game, "First to pick up the watermelon wins.", [(True, look)])
    return first(winner, "picked up the watermelon", "Nobody picked up the watermelon.")


async def ice_cream(game):
    good = random.random() < 0.5
    look = {"label": "Pick Up", "emoji": "🍦"}
    text = "An ice cream fell on the floor. The first to pick it up finds out if it is still good."
    taker = await pick(game, text, [(True, look)])
    if taker and not good:
        return [], f"<@{taker}> picked it up, but it had melted."
    return first(taker, "picked it up and it was still good", "Nobody picked it up.")


def sum_of(numbers, signs):
    """What three numbers with two signs come to, if that is a whole number."""
    try:
        result = eval(f"{numbers[0]} {signs[0]} {numbers[1]} {signs[1]} {numbers[2]}")
    except ZeroDivisionError:
        return None
    return int(result) if int(result) == result else None


async def maths(game):
    answer = None
    while answer is None or not 0 <= answer <= 1000:
        numbers = random.choices(range(1, 21), k=3)
        signs = random.choices("+-*/", k=2)
        answer = sum_of(numbers, signs)
    options = {answer}
    while len(options) < 5:
        other = sum_of(numbers, random.choices("+-*/", k=2))
        options.add(other if other is not None else random.randint(0, 1000))
    options = random.sample(sorted(options), 5)
    a, b = (sign.replace("*", "×").replace("/", "÷") for sign in signs)
    asked = f"{numbers[0]} {a} {numbers[1]} {b} {numbers[2]}"
    winner = await pick(
        game,
        f"# {asked}\nFirst to pick the right answer wins. You get one guess.",
        [(option == answer, {"label": str(option)}) for option in options],
    )
    return first(
        winner,
        f"worked out {asked} = **{answer}** first",
        f"Nobody got it. {asked} = **{answer}**.",
    )


async def memory(game):
    emojis = random.sample(MEMORY, 3)
    column = random.randrange(3)
    asked = emojis[column]
    shown = await game.channel.send(
        embed=game.embed(
            "Remember the order. In 5 seconds they are hidden.\n# " + " ".join(emojis)
        )
    )
    await asyncio.sleep(5)
    try:
        await shown.delete()
    except discord.HTTPException:
        pass
    winner = await pick(
        game,
        f"**Which one was number {column + 1} from the left?**\nFirst to guess right"
        " wins. You get one guess.",
        [(emoji == asked, {"emoji": emoji}) for emoji in random.sample(emojis, 3)],
    )
    return first(
        winner, f"remembered {asked}", f"Nobody guessed right. It was {asked}."
    )


async def number(game):
    target = random.randint(1, 10)
    winner = await pick(
        game,
        "I'm thinking of a number from 1 to 10. First to guess it wins.",
        [(n == target, {"label": str(n)}) for n in range(1, 11)],
        once=False,
    )
    return first(
        winner, f"guessed `{target}`", f"Nobody guessed it. It was `{target}`."
    )


async def members(game):
    pair = await game.members(2)
    if not pair:
        return [], "The members needed for this game are not here."
    mode = random.choice(["longer", "newer", "date"])
    right = min(pair, key=lambda m: m.joined_at)
    asked = "Which member has been in the server longer?"
    if mode == "newer":
        right, asked = (
            max(pair, key=lambda m: m.joined_at),
            "Which member is newer in the server?",
        )
    elif mode == "date":
        right = random.choice(pair)
        asked = f"Which member joined on <t:{int(right.joined_at.timestamp())}:D>?"
    winner = await pick(
        game,
        f"**{asked}**\nFirst to guess right wins. You get one guess.",
        [(m.id == right.id, {"label": m.display_name[:80]}) for m in pair],
    )
    return first(
        winner,
        f"knew it was {right.mention}",
        f"Nobody guessed right. It was {right.mention}.",
    )


async def avatar(game):
    three = await game.members(3)
    if not three:
        return [], "The members needed for this game are not here."
    target = random.choice(three)
    try:
        data = await target.display_avatar.replace(size=256, format="png").read()
        file = discord.File(io.BytesIO(data), "rush.png")
    except Exception:
        return [], "The picture could not be loaded."
    winner = await pick(
        game,
        "Whose profile picture is this? First to guess right wins. You get one guess.",
        [(m.id == target.id, {"label": m.display_name[:80]}) for m in three],
        file=file,
    )
    return first(
        winner,
        f"knew it was {target.mention}",
        f"Nobody guessed right. It was {target.mention}.",
    )


async def heist(game):
    view, loot = Play(game), {}
    rules = "Press **Grab** as fast as you can for 20 seconds. The most presents wins."

    def board():
        top = sorted(loot, key=loot.get, reverse=True)
        return "\n".join(
            f"{n}. <@{u}> `{loot[u]}` 🎁" for n, u in enumerate(top[:10], 1)
        )

    async def grab(button, interaction):
        user_id = interaction.user.id
        loot[user_id] = loot.get(user_id, 0) + random.randint(1, 3)
        await interaction.response.edit_message(
            embed=game.embed(f"{rules}\n\n{board()}")
        )

    view.button(grab, label="Grab", emoji="🎁")
    await game.post(rules, view)
    await game.wait(view, 20)
    if not loot:
        return [], "Nobody grabbed a present."
    most = max(loot.values())
    return [user_id for user_id in loot if loot[user_id] == most], board()


async def dice(game):
    target, view, rolls = random.randint(2, 12), Play(game), {}

    async def roll(button, interaction):
        mine = rolls.setdefault(interaction.user.id, [])
        if len(mine) >= 2:
            return await tell(interaction, f"{NO} You already rolled twice.")
        mine.append(random.randint(1, 6))
        more = (
            "Roll again for your second die."
            if len(mine) == 1
            else "That was your last roll."
        )
        await tell(
            interaction,
            f"🎲 You rolled **{mine[-1]}**. Your total is `{sum(mine)}`, the target is `{target}`. {more}",
        )

    view.button(roll, label="Roll Dice", emoji="🎲", style=discord.ButtonStyle.blurple)
    await game.post(
        f"Roll **two dice** and get as close as you can to **{target}**. You have 30 seconds.",
        view,
    )
    await game.wait(view, 30)
    if not rolls:
        return [], "Nobody rolled."
    totals = {user_id: sum(mine) for user_id, mine in rolls.items()}
    closest = min(abs(total - target) for total in totals.values())
    winners = [u for u, total in totals.items() if abs(total - target) == closest]
    rows = "\n".join(f"<@{u}> rolled `{totals[u]}`" for u in winners)
    return winners, f"The target was `{target}`.\n{rows}"


async def duel(game, text, labels):
    """Two members each make one hidden choice; gives them and their choices, or None."""
    pair = [member.id for member in await game.members(2)]
    if not pair:
        return None
    view, choices = Play(game, pair), {}

    async def choose(button, interaction):
        if interaction.user.id in choices:
            return await tell(interaction, f"{NO} You already chose.")
        choices[interaction.user.id] = button.label
        if len(choices) == 2:
            view.end()
        await tell(interaction, f"{YES} You chose **{button.label}**.")

    for label, emoji in labels.items():
        view.button(choose, label=label, emoji=emoji)
    await game.post(f"<@{pair[0]}> vs <@{pair[1]}>\n{text}", view, pair)
    await game.wait(view, 60)
    return (*pair, choices) if len(choices) == 2 else None


NO_DUEL = "The two members did not both choose."


async def rps(game):
    labels = {"Rock": "🪨", "Paper": "📄", "Scissors": "✂️"}
    played = await duel(
        game, "Each of you secretly picks one. The better pick wins.", labels
    )
    if not played:
        return [], NO_DUEL
    a, b, choices = played
    chose = f"<@{a}> chose **{choices[a]}** and <@{b}> chose **{choices[b]}**."
    if choices[a] == choices[b]:
        return [], f"{chose} It's a tie."
    return [a if BEATS[choices[a]] == choices[b] else b], chose


async def split(game):
    text = (
        "Each of you secretly picks **Split** or **Steal**.\n"
        "> Both Split: you both win\n> One Steals: only the one who steals wins\n"
        "> Both Steal: nobody wins"
    )
    played = await duel(game, text, {"Split": "🤝", "Steal": "🤑"})
    if not played:
        return [], NO_DUEL
    a, b, choices = played
    chose = f"<@{a}> chose **{choices[a]}** and <@{b}> chose **{choices[b]}**."
    stole = [user_id for user_id in (a, b) if choices[user_id] == "Steal"]
    return ([] if len(stole) == 2 else stole or [a, b]), chose


async def tic_tac_tok(game):
    pair = [member.id for member in await game.members(2)]
    if not pair:
        return [], "The members needed for this game are not here."
    view, marks = Play(game, pair), dict(zip(pair, "❌⭕"))
    state = {"turn": pair[0], "winner": None}
    cells = {}

    def text():
        turn = "" if view.done.is_set() else f" It's <@{state['turn']}>'s turn."
        return (
            f"❌ <@{pair[0]}> vs ⭕ <@{pair[1]}>\nFirst to get 3 in a line wins.{turn}"
        )

    async def place(button, interaction):
        user_id = interaction.user.id
        if user_id != state["turn"]:
            return await tell(interaction, f"{NO} It's not your turn.")
        if button.spot in cells:
            return await tell(interaction, f"{NO} That square is taken.")
        button.disabled, button.label, button.emoji = True, None, marks[user_id]
        cells[button.spot] = user_id
        if any(all(cells.get(spot) == user_id for spot in line) for line in LINES):
            state["winner"] = user_id
        if state["winner"] or len(cells) == 9:
            view.end()
        state["turn"] = pair[user_id == pair[0]]
        await interaction.response.edit_message(embed=game.embed(text()), view=view)

    for row in range(3):
        for column in range(3):
            view.button(place, row, label="\u200b").spot = (row, column)
    await game.post(text(), view, pair)
    await game.wait(view, 120)
    return first(state["winner"], "got 3 in a line", "Nobody got 3 in a line.")


async def hangman(game):
    word = random.choice([word for word in WORDS if "z" not in word])
    view, found, state = (
        Play(game),
        set(),
        {"tries": round(5 + 0.4 * len(word)), "winner": None},
    )

    def text():
        shown = " ".join(letter if letter in found else "_" for letter in word)
        return f"Press a letter to guess this Brawler's name. Whoever finishes it wins.\n# `{shown}`\nTries left: `{state['tries']}`"

    async def guess(button, interaction):
        letter = button.label.lower()
        if button.disabled:
            return await tell(interaction, f"{NO} That letter was already guessed.")
        button.disabled = True
        if letter in word:
            button.style = discord.ButtonStyle.green
            found.add(letter)
        else:
            button.style = discord.ButtonStyle.red
            state["tries"] -= 1
        if found >= set(word):
            state["winner"] = interaction.user.id
        if state["winner"] or state["tries"] <= 0:
            view.end()
        await interaction.response.edit_message(embed=game.embed(text()), view=view)

    for spot, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXY"):
        view.button(guess, spot // 5, label=letter)
    await game.post(text(), view)
    await game.wait(view, 120)
    return first(
        state["winner"],
        f"finished `{word}`",
        f"The word wasn't finished. It was `{word}`.",
    )


class Phrase(discord.ui.Modal, title="Who Said That"):
    phrase = discord.ui.TextInput(label="Something about yourself", max_length=200)

    def __init__(self, view, phrases):
        super().__init__()
        self.table, self.phrases = view, phrases

    async def on_submit(self, interaction):
        if self.table.done.is_set():
            return await tell(
                interaction, f"{NO} This game is no longer taking phrases."
            )
        self.phrases[interaction.user.id] = str(self.phrase)
        if len(self.phrases) >= min(5, len(self.table.players)):
            self.table.end()
        await tell(interaction, f"{YES} Your phrase is in.")


async def who_said(game):
    view, phrases = Play(game), {}

    async def write(button, interaction):
        if interaction.user.id in phrases:
            return await tell(interaction, f"{NO} You already sent a phrase.")
        await interaction.response.send_modal(Phrase(view, phrases))

    view.button(
        write, label="Write a phrase", emoji="✍️", style=discord.ButtonStyle.green
    )
    await game.post(
        "Press the button and write something about yourself. After 1 minute I"
        " show one phrase, and the first to guess who wrote it wins.",
        view,
    )
    await game.wait(view, 60)
    if len(phrases) < 2:
        return first(
            next(iter(phrases), None),
            "was the only one to write a phrase",
            "Nobody wrote a phrase.",
        )
    author = random.choice(list(phrases))
    names = {
        m.id: m.display_name
        for m in await roster(game.channel.guild, list(phrases))
        if m
    }
    options = [(u == author, {"label": names.get(u, "Member")[:80]}) for u in phrases]
    random.shuffle(options)
    winner = await pick(
        game,
        f"Someone wrote this:\n> {phrases[author]}\n\nFirst to guess who wrote it wins. You get one guess.",
        options,
        barred=author,
    )
    return first(
        winner, f"knew it was <@{author}>", f"Nobody guessed right. It was <@{author}>."
    )


def value(cards):
    """What a blackjack hand is worth, an ace as 1 when 11 would go over 21."""
    total = sum(
        10 if rank in "JQK" else 11 if rank == "A" else int(rank) for rank, _ in cards
    )
    aces = sum(rank == "A" for rank, _ in cards)
    while total > 21 and aces:
        total, aces = total - 10, aces - 1
    return total


def hand(cards, hide=False):
    return " ".join(
        "`??`" if hide and n == 0 else f"`{r}{s}`" for n, (r, s) in enumerate(cards)
    )


async def blackjack(game):
    table, results = Play(game), {}

    def text(mine, dealer, over):
        return (
            f"**You:** {hand(mine)} (`{value(mine)}`)\n**Dealer:** {hand(dealer, not over)}"
            + (f" (`{value(dealer)}`)" if over else "")
        )

    async def sit(button, interaction):
        user_id = interaction.user.id
        if user_id in results:
            return await tell(
                interaction, f"{NO} You already have a game at this table."
            )
        results[user_id] = None
        deck = random.sample(DECK, len(DECK))
        mine, dealer = [deck.pop(), deck.pop()], [deck.pop(), deck.pop()]
        cards = discord.ui.View(timeout=60)

        async def finish(press):
            while value(mine) <= 21 and value(dealer) < 17:
                dealer.append(deck.pop())
            won = value(mine) <= 21 and (
                value(dealer) > 21 or value(mine) > value(dealer)
            )
            results[user_id] = won
            cards.stop()
            said = "You beat the dealer!" if won else "The dealer wins this one."
            await press.response.edit_message(
                embed=game.embed(
                    f"{text(mine, dealer, True)}\n\n{said}", WON if won else RED
                ),
                view=None,
            )

        async def hit(press):
            mine.append(deck.pop())
            if value(mine) >= 21:
                return await finish(press)
            await press.response.edit_message(
                embed=game.embed(text(mine, dealer, False))
            )

        for label, press in (("Hit", hit), ("Stand", finish)):
            item = discord.ui.Button(label=label, style=discord.ButtonStyle.blurple)
            item.callback = press
            cards.add_item(item)
        if value(mine) == 21:
            results[user_id] = value(dealer) != 21
            said = (
                "Blackjack!"
                if results[user_id]
                else "You both have blackjack. It's a tie."
            )
            return await interaction.response.send_message(
                embed=game.embed(f"{text(mine, dealer, True)}\n\n{said}"),
                ephemeral=True,
            )
        await interaction.response.send_message(
            embed=game.embed(text(mine, dealer, False)), view=cards, ephemeral=True
        )

    table.button(
        sit, label="Play Blackjack", emoji="🃏", style=discord.ButtonStyle.green
    )
    await game.post(
        "A blackjack table is open for 1 minute. Press the button for a game of"
        " your own against the dealer. Everyone who beats the dealer wins.",
        table,
    )
    await game.wait(table, 60)
    until = now() + 30  # hands still being played get a little longer
    while None in results.values() and now() < until:
        await asyncio.sleep(1)
    winners = [user_id for user_id, won in results.items() if won]
    if not results:
        return [], "Nobody sat down."
    return winners, (
        f"{listed(winners)} beat the dealer."
        if winners
        else "The dealer beat everyone."
    )


# Each game: what plays it, and how many members it needs.
GAMES = {
    "Boss Battle Blitz": (boss, 1),
    "Quicktype Racer": (quicktype, 1),
    "Roll A Dice": (dice, 1),
    "Snatch The Watermelon": (watermelon, 1),
    "Unscramble Words": (unscramble, 1),
    "Who Said That": (who_said, 2),
    "Bank Heist": (heist, 1),
    "Simple Math Game": (maths, 1),
    "Rock Paper Scissors Duel": (rps, 2),
    "Egg Walk": (egg_walk, 2),
    "Memory Game": (memory, 1),
    "Split or Steal": (split, 2),
    "Hangman": (hangman, 1),
    "Guess The Mystery Number": (number, 1),
    "Know Your Members": (members, 2),
    "Group Blackjack": (blackjack, 1),
    "Reverse Number Quicktype": (reverse, 1),
    "Pick Up Ice Cream": (ice_cream, 1),
    "Currency Counting": (counting, 1),
    "Match The Profile Picture": (avatar, 3),
    "Tic Tac Tok": (tic_tac_tok, 2),
}
# The three games of each day. No two days have the same three.
BATCHES = (
    ("Boss Battle Blitz", "Quicktype Racer", "Roll A Dice"),
    ("Snatch The Watermelon", "Unscramble Words", "Who Said That"),
    ("Bank Heist", "Simple Math Game", "Rock Paper Scissors Duel"),
    ("Egg Walk", "Memory Game", "Split or Steal"),
    ("Hangman", "Guess The Mystery Number", "Know Your Members"),
    ("Group Blackjack", "Reverse Number Quicktype", "Pick Up Ice Cream"),
    ("Currency Counting", "Match The Profile Picture", "Tic Tac Tok"),
    ("Boss Battle Blitz", "Unscramble Words", "Split or Steal"),
    ("Bank Heist", "Reverse Number Quicktype", "Know Your Members"),
    ("Snatch The Watermelon", "Currency Counting", "Rock Paper Scissors Duel"),
    ("Hangman", "Quicktype Racer", "Tic Tac Tok"),
    ("Egg Walk", "Simple Math Game", "Roll A Dice"),
)


class HolidayRush(commands.Cog):
    """The meter and the tickets live here and in the database. Full meters
    wait in a queue, and one task plays them one at a time."""

    def __init__(self, bot):
        self.bot = bot
        self.ref = db.reference(ROOT)
        saved = self.ref.get() or {}
        # After the event, each prize: who won it (0 for nobody), when, and
        # whether they claimed it. None until the draw.
        self.wins = saved.get("wins")
        self.passed = saved.get("passed") or []  # winners who never claimed
        self.tickets = {int(k): v for k, v in (saved.get("tickets") or {}).items()}
        meter = saved.get("meter") or {}
        self.count = meter.get("count", 0)
        self.target = meter.get("target") or random.randint(*TARGET)
        self.last = meter.get("last")  # who wrote the last counted message
        self.pool = set(meter.get("pool") or [])  # who counted in this meter
        self.queue = saved.get("queue") or []  # full meters still to play
        self.unsaved = False
        self.game = None  # the game being played
        self.table = asyncio.Lock()  # one game at a time, real or test
        self.levelled = set()
        self.ready = asyncio.Event()
        if self.queue:
            self.ready.set()
        self.tasks = [
            bot.loop.create_task(self.play_loop()),
            bot.loop.create_task(self.minute_loop()),
        ]

    def cog_unload(self):
        for task in self.tasks:
            if task:
                task.cancel()

    @property
    def running(self):
        return self.wins is None and START <= now() < END

    async def levelled_up(self, user_id):
        if user_id not in self.levelled:
            level = await ladder.level_of(self.bot, user_id, MAIN_GUILD_ID)
            if level < MIN_LEVEL:
                return False
            self.levelled.add(user_id)
        return True

    def counts(self, message):
        """Whether this message moves the meter. Never waits, so two messages
        of one member cannot both count."""
        if settings.paused(SWITCH) or not self.running:
            return False
        if message.channel.id not in MAIN_CHAT_CHANNELS:
            return False
        author = message.author.id
        if author == self.last or not effortful(self.bot, message):
            return False
        self.last, self.count, self.unsaved = author, self.count + 1, True
        self.pool.add(author)
        if self.count >= self.target:
            self.queue.append(
                {"pool": sorted(self.pool), "channel": message.channel.id}
            )
            self.count, self.pool = 0, set()
            self.target = random.randint(*TARGET)
            self.save()
            self.ready.set()
        return True

    def save(self):
        """Keeps the meter and the queue, so a restart loses nothing."""
        self.unsaved = False
        self.ref.update(
            {
                "meter": {
                    "count": self.count,
                    "target": self.target,
                    "last": self.last,
                    "pool": sorted(self.pool),
                },
                "queue": self.queue,
            }
        )

    def win(self, user_id, title):
        """One ticket for winning a game."""
        self.tickets[user_id] = self.tickets.get(user_id, 0) + 1
        self.ref.child("tickets").child(str(user_id)).set(self.tickets[user_id])
        record.log(
            user_id, "Holiday Rush", f"won **{title}**", "`+1` **Ticket**", icon=TICKET
        )

    def daily(self, kind, ids):
        """Pays the once-a-day reward to those who have not had it today;
        gives the line that says so."""
        name, held, emote, why = DAILY[kind]
        had = self.ref.child("daily").child(str(day())).child(kind)
        new = [user_id for user_id in ids if not had.child(str(user_id)).get()]
        for user_id in new:
            had.child(str(user_id)).set(True)
            held(user_id).set((held(user_id).get() or 0) + 1)
            ledger.item(name, dropped=1)
            got = ledger.named(name, 1, got=True)
            record.log(user_id, "Holiday Rush", why.lower(), got, icon=emote)
        gift = ledger.named(name).split(" ", 1)[1]
        return (
            f"\n{emote} **{why}, +1 {gift.strip('*')}:** {listed(new)}" if new else ""
        )

    async def play(self, entry):
        """Plays one full meter: a game of today's three, for its members only."""
        channel = self.bot.get_channel(entry["channel"])
        pool = entry["pool"]
        fits = [title for title in BATCHES[day()] if GAMES[title][1] <= len(pool)]
        if not channel or not fits or not self.running or settings.paused(SWITCH):
            return
        await self.run(channel, pool, random.choice(fits))

    async def run(self, channel, pool, title, paid=True):
        """Plays one game to its result. A test game pays nothing."""
        async with self.table:
            self.game = Round(self.bot, channel, pool, title)
            try:
                winners, text = await asyncio.wait_for(
                    GAMES[title][0](self.game), LIMIT_SECONDS
                )
                if paid:
                    text += self.pay(winners, title)
                else:
                    text += f"\n\n-# Test game, no rewards. Won by: {listed(winners) or 'nobody'}"
                embed = self.game.embed(text, WON if winners else RED)
                post = self.game.message.reply if self.game.message else channel.send
                await post(embed=embed, view=guide())
            finally:
                self.game = None

    def pay(self, winners, title):
        """Gives the tickets and the daily rewards of a game; the lines that say so."""
        for user_id in winners:
            self.win(user_id, title)
        text = f"\n\n{TICKET} **+1 Ticket:** {listed(winners)}" if winners else ""
        text += self.daily("played", sorted(self.game.played | set(winners)))
        return text + self.daily("won", winners)

    async def test(self, message):
        """`-rush` lists the games; `-rush 5` or `-rush hangman` plays one for
        those who wrote lately in the test channel."""
        asked = message.content[len("-rush") :].strip().lower()
        titles = list(GAMES)
        found = [title for title in titles if asked in title.lower()]
        if asked.isdigit() and 1 <= int(asked) <= len(titles):
            found = [titles[int(asked) - 1]]
        if not asked or len(found) != 1:
            rows = [
                f"`{spot}` {title}, {plural(GAMES[title][1], 'member')}"
                for spot, title in enumerate(titles, 1)
            ]
            embed = discord.Embed(
                title="Holiday Rush test games",
                description="\n".join(rows)
                + "\n\n-# Use `-rush 5` or `-rush hangman` to play one. No rewards.",
                color=BLUE,
            )
            return await message.reply(embed=embed)
        title = found[0]
        pool = {message.author.id}
        async for old in message.channel.history(limit=TEST_LOOKS_BACK):
            if not old.author.bot:
                pool.add(old.author.id)
        if len(pool) < GAMES[title][1]:
            need = plural(GAMES[title][1], "member")
            return await message.reply(
                f"{NO} **{title}** needs {need} who chatted here lately."
            )
        if self.table.locked():
            return await message.reply(f"{NO} A game is being played. Try after it.")
        await self.run(message.channel, sorted(pool), title, paid=False)

    async def play_loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            await self.ready.wait()
            while self.queue:
                try:
                    await self.play(self.queue[0])
                except Exception as e:
                    print(f"Holiday Rush game failed: {e}")
                self.queue.pop(0)
                self.save()
            self.ready.clear()

    async def people(self, ids):
        guild = self.bot.get_guild(MAIN_GUILD_ID)
        members = await roster(guild, ids) if guild else [None] * len(ids)
        names = [member.display_name if member else "Member" for member in members]
        return list(zip(names, await faces(members)))

    async def counted(self):
        """Tickets of every member who has one and is still in the server;
        all of them if the server cannot be asked."""
        guild = self.bot.get_guild(MAIN_GUILD_ID)
        if guild is None:
            return dict(self.tickets)
        here = await roster(guild, list(self.tickets))
        if not any(here):
            return dict(self.tickets)
        return {member.id: self.tickets[member.id] for member in here if member}

    async def standing(self, viewer=None):
        """The top of the board, and where the member who asked stands."""
        have = await self.counted()
        order = sorted(have, key=lambda user_id: -have[user_id])
        shown = order[:BOARD_ROWS]
        extra = viewer in have and viewer not in shown
        people = await self.people(shown + [viewer] * extra)
        rows = [
            (name, have[user_id], avatar, order.index(user_id) + 1)
            for user_id, (name, avatar) in zip(shown + [viewer] * extra, people)
        ]
        left = END - now()
        if self.wins is not None or left <= 0:
            ends = "Draw is over"
        elif now() < START:
            ends = "Starts soon"
        elif left < 86400:
            ends = f"Draw in {plural(max(1, round(left / 3600)), 'hour')}"
        else:
            ends = f"Draw in {plural(round(left / 86400), 'day')}"
        board = {"rows": rows[:BOARD_ROWS], "players": len(have), "ends": ends}
        if viewer:
            mine = have.get(viewer, 0)
            board["you"] = {
                "row": rows[-1] if extra else None,
                "place": order.index(viewer) + 1 if viewer in have else 0,
                "line": (
                    f"You have {plural(mine, 'ticket')}"
                    if mine
                    else "You have no ticket yet"
                ),
            }
        return board

    @app_commands.command(
        name="rush", description="Holiday Rush: the top 5 and your own tickets"
    )
    async def rush(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        board = await self.standing(interaction.user.id)
        await interaction.followup.send(
            content=(
                f"Today's games: {', '.join(BATCHES[day()])}" if self.running else None
            ),
            file=await render(draw_board, board, name="rush"),
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        """The info button under a result shows what /rush shows."""
        if (interaction.data or {}).get("custom_id") == "rush_info":
            await self.rush.callback(self, interaction)

    async def draw(self):
        """The event is over: both prizes get a winner."""
        self.wins = {}
        for kind in PRIZES:
            await self.award(kind)

    async def award(self, kind):
        """Picks who wins one prize and tells them. The most tickets wins
        "top" (a tie is broken at random); "draw" is one ticket picked from
        everyone else's. Nobody wins both, or wins after letting one pass."""
        have = await self.counted()
        out = set(self.passed) | {win["id"] for win in self.wins.values()}
        have = {u: have[u] for u in have if u not in out}
        holders, counts = list(have), list(have.values())
        if kind == "top":
            holders = [u for u in holders if have[u] == max(counts)]
            counts = [1] * len(holders)
        winner = random.choices(holders, counts)[0] if holders else 0
        self.wins[kind] = {"id": winner, "drawn": now(), "claimed": False}
        self.ref.update({"wins": self.wins, "passed": self.passed})
        channel = self.bot.get_channel(NEWS_CHANNEL)
        if not winner or not channel:
            return
        record.log(winner, "Holiday Rush", PRIZES[kind], icon=TICKET)
        ((name, avatar),) = await self.people([winner])
        drawn = f"Drawn from {plural(sum(have.values()), 'ticket')}"
        win = {
            "name": name,
            "avatar": avatar,
            "tickets": have[winner],
            "line": "Most tickets" if kind == "top" else drawn,
        }
        await channel.send(
            content=f"<@{winner}> open a ticket within 24 hours to claim your prize.",
            file=await render(draw_winner, win, name="rush"),
        )

    def ticket(self, winner):
        """Whether a winner has a ticket open; None if the server cannot be read."""
        guild = self.bot.get_guild(MAIN_GUILD_ID)
        if guild is None:
            return None
        return any(
            channel.category_id == CLAIM_CATEGORY and channel.topic == str(winner)
            for channel in guild.text_channels
        )

    async def claim(self):
        """Ends each wait once its winner has a ticket; picks again if time ran out."""
        for kind, win in list(self.wins.items()):
            if win["claimed"] or not win["id"]:
                continue
            ticket = self.ticket(win["id"])
            if ticket:
                win["claimed"] = True
                self.ref.update({"wins": self.wins})
            elif ticket is False and now() >= win["drawn"] + CLAIM_SECONDS:
                self.passed.append(win["id"])
                del self.wins[kind]
                await self.award(kind)

    @property
    def settled(self):
        """Each prize is claimed, or there was nobody to win it."""
        return self.wins is not None and all(
            win["claimed"] or not win["id"] for win in self.wins.values()
        )

    async def minute(self):
        """The slow jobs: keeping the meter, the draw, the claim."""
        if self.unsaved:
            self.save()
        if now() < END or self.game:
            return
        if self.wins is None:
            await self.draw()
        elif not self.settled:
            await self.claim()

    async def minute_loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed() and not self.settled:
            try:
                await self.minute()
            except Exception as e:
                print(f"Holiday Rush minute failed: {e}")
            await asyncio.sleep(60)

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild:
            return
        if message.channel.id == TEST_CHANNEL and message.content.startswith("-rush"):
            if runs_staff_text(message):
                await self.test(message)
            return
        if self.game and self.game.takes(message):
            self.game.played.add(message.author.id)
            return self.game.inbox.put_nowait(message)
        if not self.running or message.channel.id not in MAIN_CHAT_CHANNELS:
            return
        if await self.levelled_up(message.author.id):
            self.counts(message)


async def setup(bot):
    await bot.add_cog(HolidayRush(bot))
