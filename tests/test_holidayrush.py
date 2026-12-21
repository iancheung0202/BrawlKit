import asyncio
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from brawl.Currency import holidayrush as rush
from brawl.Currency import ledger, record, settings
from brawl.Currency.db import u_mega_boxes, u_star_drops
from brawl.Currency.helper import MAIN_CHAT_CHANNELS

A, B, C, D = 11, 12, 13, 14
MAIN, OTHER = MAIN_CHAT_CHANNELS[0], MAIN_CHAT_CHANNELS[1]


def said(author, number, channel=MAIN, words="here is a real message"):
    message = MagicMock(id=number)
    message.content = f"{words} {number}" if words else str(number)
    message.author.id, message.channel.id = author, channel
    message.author.bot = False
    message.add_reaction = AsyncMock()
    return message


def member(user_id):
    """A member of the server; a lower id joined earlier."""
    one = MagicMock(id=user_id, display_name=f"member{user_id}")
    one.mention = f"<@{user_id}>"
    one.joined_at = datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(user_id)
    one.display_avatar.replace.return_value.read = AsyncMock(return_value=b"png")
    return one


@pytest.fixture
def clock(monkeypatch):
    at = [rush.START + 60]
    monkeypatch.setattr(rush, "now", lambda: at[0])
    monkeypatch.setattr(rush, "faces", AsyncMock(side_effect=lambda m: [None] * len(m)))
    return at


@pytest.fixture
def event(cafe, clock):
    record.groups.clear()
    channel = cafe.bot.get_channel.return_value
    channel.id = MAIN
    channel.send = AsyncMock()
    channel.send.return_value.reply = AsyncMock()
    channel.send.return_value.edit = AsyncMock()
    guild = cafe.bot.get_guild.return_value = MagicMock(query_members=AsyncMock())
    guild.get_member = member
    guild.text_channels = []
    channel.guild = guild
    return rush.HolidayRush(cafe.bot)


def chat(event, count, authors=(A, B), start=1, channel=MAIN):
    """This many counted messages, the authors taking turns."""
    for number in range(start, start + count):
        assert event.counts(said(authors[number % len(authors)], number, channel))


def test_it_runs_from_december_21_to_january_2_at_4pm_pacific(event, clock):
    assert rush.START == datetime(2026, 12, 22, 0, tzinfo=timezone.utc).timestamp()
    assert rush.END == datetime(2027, 1, 3, 0, tzinfo=timezone.utc).timestamp()
    clock[0] = rush.START - 1
    assert not event.counts(said(A, 1))
    clock[0] = rush.START
    assert event.counts(said(A, 2))
    clock[0] = rush.END
    assert not event.counts(said(B, 3))


def test_each_day_has_its_own_three_games(clock):
    assert len(rush.BATCHES) == 12 and len(set(map(frozenset, rush.BATCHES))) == 12
    for batch in rush.BATCHES:
        assert len(set(batch)) == 3 and all(title in rush.GAMES for title in batch)
        # A meter can be filled by two members, so one game must fit two.
        assert min(rush.GAMES[title][1] for title in batch) <= 2
    assert {title for batch in rush.BATCHES for title in batch} == set(rush.GAMES)
    assert len(rush.GAMES) == 21
    clock[0] = rush.START + 86400 - 1
    assert rush.day() == 0
    clock[0] += 1
    assert rush.day() == 1
    clock[0] = rush.END - 1
    assert rush.day() == 11


def test_what_counts(cafe, event):
    assert not event.counts(said(A, 1, channel=5))
    assert not event.counts(said(A, 2, words="k"))
    assert event.counts(said(A, 3))
    # Not two in a row, in any main chat; another member in between is enough.
    assert not event.counts(said(A, 4)) and not event.counts(said(A, 5, OTHER))
    assert event.counts(said(B, 6, OTHER)) and event.counts(said(A, 7))
    assert event.count == 3 and event.pool == {A, B}
    settings.pause(rush.SWITCH, True)
    assert not event.counts(said(B, 8))


def test_a_low_level_member_does_not_count(cafe, event):
    cafe.cogs["Leveling"].level_of.return_value = rush.MIN_LEVEL - 1
    message = said(A, 1)
    message.guild = True
    asyncio.run(event.on_message(message))
    assert event.count == 0
    cafe.cogs["Leveling"].level_of.return_value = rush.MIN_LEVEL
    asyncio.run(event.on_message(message))
    assert event.count == 1


def test_a_full_meter_queues_a_game_for_those_who_filled_it(event):
    assert rush.TARGET[0] <= event.target <= rush.TARGET[1]
    target = event.target
    chat(event, target - 1)
    assert not event.queue and not event.ready.is_set()
    assert event.counts(said(C, 100, OTHER))
    assert event.queue == [{"pool": [A, B, C], "channel": OTHER}]
    assert event.ready.is_set() and event.count == 0 and event.pool == set()
    # Whoever filled it cannot open the next meter with a second message.
    assert not event.counts(said(C, 101)) and event.counts(said(D, 102))
    assert event.pool == {D}


def test_two_members_taking_turns_can_fill_it_and_one_alone_cannot(event):
    for number in range(100):
        event.counts(said(A, number))
    assert event.count == 1 and not event.queue
    chat(event, event.target - 1, start=201)
    assert event.queue[0]["pool"] == [A, B]


def test_chat_during_a_game_fills_the_next_meter(event):
    event.game = rush.Round(event.bot, MagicMock(id=MAIN), [A, B], "Egg Walk")
    event.game.wants = str.isdecimal
    chat(event, 5)
    assert event.count == 5
    # A second meter filled meanwhile waits its turn.
    event.target = 6
    chat(event, 1, start=6)
    event.target = 2
    chat(event, 2, authors=(C, D), start=7)
    assert [entry["pool"] for entry in event.queue] == [[A, B], [C, D]]


def test_answers_to_a_game_are_not_chat(event):
    event.game = rush.Round(event.bot, MagicMock(id=MAIN), [A], "Egg Walk")
    event.game.wants = str.isdecimal
    answer, chatter = said(A, 1, words=""), said(A, 2)
    outsider, elsewhere = said(B, 3, words=""), said(A, 4, OTHER, words="")
    for message in (answer, chatter, outsider, elsewhere):
        message.guild = True
        asyncio.run(event.on_message(message))
    assert event.game.inbox.qsize() == 1 and event.game.inbox.get_nowait() is answer
    assert event.count == 1 and event.last == A


def test_a_restart_keeps_the_meter_the_queue_and_the_tickets(cafe, event):
    event.target = 3
    chat(event, 3)
    chat(event, 2, authors=(C, D), start=4)
    event.win(A, "Hangman")
    asyncio.run(event.minute())
    again = rush.HolidayRush(cafe.bot)
    assert (again.count, again.last, again.pool) == (2, event.last, {C, D})
    assert again.target == event.target and again.tickets == {A: 1}
    assert again.queue == [{"pool": [A, B], "channel": MAIN}] and again.ready.is_set()


def played(event, title, moves, pool=(A, B, C)):
    """Runs one game: `moves` gets the game and its buttons once it is posted."""
    channel = event.bot.get_channel.return_value
    channel.send.reset_mock()

    async def run():
        entry = {"pool": list(pool), "channel": MAIN}
        task = asyncio.ensure_future(event.play(entry))
        for _ in range(200):
            await real_sleep(0)
            if event.game and event.game.message and wanted(channel):
                break
        await moves(event.game, channel.send.await_args.kwargs.get("view"))
        await asyncio.wait_for(task, 5)

    def wanted(channel):
        return channel.send.await_args and "content" in channel.send.await_args.kwargs

    asyncio.run(run())
    reply = channel.send.return_value.reply
    return reply.await_args.kwargs["embed"].description if reply.await_args else None


real_sleep = asyncio.sleep


@pytest.fixture
def only(monkeypatch, clock):
    """Makes the day's pick the game under test, and waits no real time."""

    def pick(title):
        monkeypatch.setattr(rush, "BATCHES", ((title,),) * 12)

    monkeypatch.setattr(asyncio, "sleep", lambda seconds: real_sleep(0))
    return pick


async def press(cafe, view, user_id, spot=0):
    """A member presses a button; gives what they were answered."""
    interaction = cafe.interaction(user_id)
    if await view.interaction_check(interaction):
        await view.children[spot].callback(interaction)
    return interaction.response


def shown(game_or_channel):
    return game_or_channel.channel.send.await_args.kwargs["embed"].description


def right(view):
    return next(n for n, child in enumerate(view.children) if child.right)


def test_only_those_who_filled_the_meter_can_play(cafe, event, only):
    only("Snatch The Watermelon")

    async def moves(game, view):
        assert game.channel.send.await_args.kwargs["content"] == "<@11>, <@12>, <@13>"
        refused = await press(cafe, view, D)
        assert "chatted before it started" in refused.send_message.await_args.args[0]
        await press(cafe, view, B)
        late = await press(cafe, view, A)
        assert late.send_message.await_args.args[0] == rush.OVER

    text = played(event, "Snatch The Watermelon", moves)
    assert event.tickets == {B: 1} and "+1 Ticket:** <@12>" in text
    assert event.ref.child("tickets").get() == {str(B): 1}
    assert event.game is None


def test_there_is_no_ticket_limit(cafe, event, only):
    only("Snatch The Watermelon")
    for _ in range(30):
        played(event, "Snatch The Watermelon", lambda game, view: press(cafe, view, A))
    assert event.tickets == {A: 30}


def test_a_game_is_picked_from_today_for_a_pool_it_fits(cafe, event, clock):
    clock[0] = rush.START + 6 * 86400  # Counting, Profile Picture (3), Tic Tac Tok (2)
    seen = set()

    async def moves(game, view):
        seen.add(game.title)
        if view:
            view.end()
        game.inbox.put_nowait(None)

    for _ in range(40):
        played(event, None, moves, pool=(A, B))
    assert seen == {"Currency Counting", "Tic Tac Tok"}


def test_a_game_that_breaks_does_not_stop_the_next(cafe, event, only, monkeypatch):
    only("Snatch The Watermelon")
    event.queue = [{"pool": [A], "channel": MAIN}, {"pool": [B], "channel": MAIN}]
    event.ready.set()
    calls = []

    async def play(entry):
        calls.append(entry["pool"])
        if len(calls) == 1:
            raise RuntimeError("broken")
        event.bot.is_closed.return_value = True

    event.play = play
    event.bot.wait_until_ready = AsyncMock()
    event.bot.is_closed.return_value = False
    asyncio.run(event.play_loop())
    assert calls == [[A], [B]] and event.queue == []
    assert rush.HolidayRush(cafe.bot).queue == []


def typed(game, author, words):
    message = said(author, 1, words="")
    message.content = words
    assert game.takes(message)
    game.inbox.put_nowait(message)
    return message


def test_typing_games(cafe, event, only, monkeypatch):
    drawn = []
    file = MagicMock(filename="rush.jpg")
    monkeypatch.setattr(
        rush,
        "render",
        AsyncMock(side_effect=lambda draw, text, name: drawn.append(text) or file),
    )

    async def quick(game, view):
        outsider = said(D, 1, words="")
        outsider.content = drawn[-1]
        assert not game.takes(outsider)
        wrong = typed(game, A, drawn[-1][:-1] + "?")
        typed(game, B, drawn[-1].lower())
        for _ in range(5):
            await real_sleep(0)
        assert wrong.add_reaction.await_args.args == (rush.NO,)

    only("Quicktype Racer")
    assert "<@12> typed it first" in played(event, "Quicktype Racer", quick)

    async def backwards(game, view):
        typed(game, C, drawn[-1][::-1])

    only("Reverse Number Quicktype")
    played(event, "Reverse Number Quicktype", backwards)

    async def word(game, view):
        mixed = re.search(r"# `(\w+)`", shown(game))[1]
        typed(
            game, A, next(w for w in rush.WORDS if sorted(w) == sorted(mixed)).upper()
        )

    only("Unscramble Words")
    played(event, "Unscramble Words", word)

    async def count(game, view):
        text = shown(game)
        emoji = re.search(r"how many (\S+) there", text)[1]
        typed(game, B, str(text.split("\n\n")[0].count(emoji)))

    only("Currency Counting")
    played(event, "Currency Counting", count)
    assert event.tickets == {A: 1, B: 2, C: 1}


def test_egg_walk(cafe, event, only):
    only("Egg Walk")

    async def walk(game, view):
        for step in range(1, 11):
            typed(game, (A, B, C)[step % 2], str(step))

    assert "reached 10" in played(event, "Egg Walk", walk)
    assert event.tickets == {A: 1, B: 1}

    async def twice(game, view):
        typed(game, A, "1")
        typed(game, A, "2")

    assert "twice in a row" in played(event, "Egg Walk", twice)

    async def wrong(game, view):
        typed(game, A, "1")
        typed(game, B, "3")

    assert "wrong number" in played(event, "Egg Walk", wrong)
    assert event.tickets == {A: 1, B: 1}


def test_guessing_games(cafe, event, only):
    async def guess(game, view):
        wrong = next(n for n, child in enumerate(view.children) if not child.right)
        answer = await press(cafe, view, A, wrong)
        assert answer.send_message.await_args.args[0] == rush.WRONG
        again = await press(cafe, view, A, right(view))
        assert again.send_message.await_args.args[0] == rush.ALREADY
        await press(cafe, view, B, right(view))

    for title in (
        "Simple Math Game",
        "Memory Game",
        "Know Your Members",
        "Match The Profile Picture",
    ):
        only(title)
        assert "<@12>" in played(event, title, guess)
    assert event.tickets == {B: 4}

    async def number(game, view):
        assert len(view.children) == 10
        for spot in range(10):  # a wrong number is crossed off, and guessing goes on
            await press(cafe, view, C, spot)

    only("Guess The Mystery Number")
    played(event, "Guess The Mystery Number", number)
    assert event.tickets == {B: 4, C: 1}


def test_ice_cream_is_good_half_the_time(cafe, event, only, monkeypatch):
    only("Pick Up Ice Cream")
    for roll, tickets in ((0.9, {}), (0.1, {A: 1})):
        monkeypatch.setattr(rush.random, "random", lambda: roll)
        played(event, "Pick Up Ice Cream", lambda game, view: press(cafe, view, A))
        assert event.tickets == tickets


def test_boss_heist_and_dice(cafe, event, only, monkeypatch):
    async def fight(game, view):
        for _ in range(400):
            if view.done.is_set():
                break
            await press(cafe, view, A)
            await press(cafe, view, A)
            await press(cafe, view, B)

    only("Boss Battle Blitz")
    assert "is beaten" in played(event, "Boss Battle Blitz", fight)
    assert event.tickets == {A: 1}

    async def leave(game, view):
        await press(cafe, view, B)
        view.end()

    assert "got away" in played(event, "Boss Battle Blitz", leave)

    async def grab(game, view):
        for _ in range(10):
            await press(cafe, view, C)
        await press(cafe, view, B)
        view.end()

    only("Bank Heist")
    played(event, "Bank Heist", grab)
    assert event.tickets == {A: 1, C: 1}

    rolls = iter([3, 4, 1, 1, 6, 1])
    monkeypatch.setattr(
        rush.random, "randint", lambda low, high: 7 if high == 12 else next(rolls)
    )

    async def roll(game, view):
        for user_id in (A, A, B, B, C, C):
            await press(cafe, view, user_id)
        third = await press(cafe, view, A)
        assert "already rolled twice" in third.send_message.await_args.args[0]
        view.end()

    only("Roll A Dice")
    played(event, "Roll A Dice", roll)
    assert event.tickets == {A: 2, C: 2}  # A and C both rolled 7


def test_duels(cafe, event, only):
    def chose(first, second):
        async def moves(game, view):
            a, b = sorted(view.players)
            labels = [child.label for child in view.children]
            assert (await press(cafe, view, C)).send_message.await_args.args[
                0
            ] == rush.OUTSIDE
            await press(cafe, view, a, labels.index(first))
            await press(cafe, view, a, labels.index(second))  # no changing your mind
            await press(cafe, view, b, labels.index(second))

        return moves

    only("Rock Paper Scissors Duel")
    played(event, "Rock Paper Scissors Duel", chose("Rock", "Scissors"), (A, B))
    assert event.tickets == {A: 1}
    assert "tie" in played(
        event, "Rock Paper Scissors Duel", chose("Rock", "Rock"), (A, B)
    )
    played(event, "Rock Paper Scissors Duel", chose("Paper", "Scissors"), (A, B))
    assert event.tickets == {A: 1, B: 1}

    only("Split or Steal")
    played(event, "Split or Steal", chose("Split", "Split"), (A, B))
    assert event.tickets == {A: 2, B: 2}
    played(event, "Split or Steal", chose("Split", "Steal"), (A, B))
    assert event.tickets == {A: 2, B: 3}
    played(event, "Split or Steal", chose("Steal", "Steal"), (A, B))
    assert event.tickets == {A: 2, B: 3}

    async def away(game, view):
        await press(cafe, view, A)
        view.end()

    assert played(event, "Split or Steal", away, (A, B)) == rush.NO_DUEL


def test_tic_tac_tok(cafe, event, only):
    only("Tic Tac Tok")

    async def line(game, view):
        first, second = (A, B) if "<@11>'s turn" in shown(game) else (B, A)
        refused = await press(cafe, view, second, 0)
        assert "not your turn" in refused.send_message.await_args.args[0]
        for user_id, spot in (
            (first, 0),
            (second, 3),
            (first, 1),
            (second, 4),
            (first, 2),
        ):
            await press(cafe, view, user_id, spot)

    text = played(event, "Tic Tac Tok", line, (A, B))
    assert "got 3 in a line" in text and sum(event.tickets.values()) == 1

    async def draw(game, view):
        first, second = (A, B) if "<@11>'s turn" in shown(game) else (B, A)
        for turn, spot in enumerate((0, 1, 2, 4, 3, 5, 7, 6, 8)):
            await press(cafe, view, (first, second)[turn % 2], spot)

    assert "Nobody" in played(event, "Tic Tac Tok", draw, (A, B))
    assert sum(event.tickets.values()) == 1


def test_hangman(cafe, event, only, monkeypatch):
    only("Hangman")
    monkeypatch.setattr(rush, "WORDS", ["colt"])

    async def spell(game, view):
        for user_id, letter in ((A, "X"), (A, "C"), (B, "O"), (A, "L"), (C, "T")):
            await press(cafe, view, user_id, "ABCDEFGHIJKLMNOPQRSTUVWXY".index(letter))

    assert "<@13> finished `colt`" in played(event, "Hangman", spell)

    async def miss(game, view):
        for spot in (0, 1, 3, 4, 5, 6, 7):  # round(5 + 0.4 * 4) = 7 tries
            assert not view.done.is_set()
            await press(cafe, view, A, spot)

    assert "wasn't finished" in played(event, "Hangman", miss)
    assert event.tickets == {C: 1}


def test_who_said_that(cafe, event, only):
    only("Who Said That")

    async def write(view, user_id, words):
        modal = (await press(cafe, view, user_id)).send_modal.await_args.args[0]
        modal.phrase._value = words
        await modal.on_submit(cafe.interaction(user_id))

    async def moves(game, view):
        for user_id in (A, B, C):
            await write(view, user_id, f"I am {user_id}")
        for _ in range(50):
            await real_sleep(0)
            guess = game.channel.send.await_args.kwargs["view"]
            if guess is not view:
                break
        author = int(re.search(r"I am (\d+)", shown(game))[1])
        own = await press(cafe, guess, author, right(guess))
        assert "yours" in own.send_message.await_args.args[0]
        await press(cafe, guess, next(u for u in (A, B) if u != author), right(guess))

    assert "knew it was" in played(event, "Who Said That", moves)
    assert sum(event.tickets.values()) == 1

    async def alone(game, view):
        await write(view, C, "only me")
        view.end()

    assert "only one" in played(event, "Who Said That", alone)
    assert event.tickets.get(C, 0) >= 1


def test_blackjack(cafe, event, only, monkeypatch):
    only("Group Blackjack")
    # The deck is dealt from its end: member 10 and 9, dealer 10 and 7.
    cards = [("7", "♠"), ("10", "♠"), ("9", "♥"), ("10", "♥")]
    monkeypatch.setattr(
        rush.random, "sample", lambda deck, size: [("2", "♣")] * 20 + cards
    )

    async def moves(game, view):
        for user_id in (A, B):
            dealt = await press(cafe, view, user_id)
            hand = dealt.send_message.await_args.kwargs["view"]
            stand = next(child for child in hand.children if child.label == "Stand")
            hit = next(child for child in hand.children if child.label == "Hit")
            # A stands on 19 and beats 17. B hits to 21 and wins; C never sits.
            await (stand if user_id == A else hit).callback(cafe.interaction(user_id))
        twice = await press(cafe, view, A)
        assert "already have a game" in twice.send_message.await_args.args[0]
        view.end()

    played(event, "Group Blackjack", moves)
    assert event.tickets == {A: 1, B: 1}
    assert rush.value([("A", "♠"), ("K", "♠")]) == 21
    assert rush.value([("A", "♠"), ("K", "♠"), ("5", "♠")]) == 16


def test_the_board(cafe, event, clock):
    board = asyncio.run(event.standing(A))
    assert board["rows"] == [] and board["you"]["line"] == "You have no ticket yet"
    assert rush.draw_board(board)
    event.tickets = {user_id: user_id for user_id in range(1, 9)}
    board = asyncio.run(event.standing(2))
    assert [row[3] for row in board["rows"]] == [1, 2, 3, 4, 5]
    assert board["you"]["row"][:2] == ("member2", 2) and board["you"]["place"] == 7
    assert (
        board["you"]["line"] == "You have 2 tickets"
        and board["ends"] == "Draw in 12 days"
    )
    assert rush.draw_board(board)
    interaction = cafe.interaction(2)
    asyncio.run(event.rush.callback(event, interaction))
    sent = interaction.followup.send.await_args.kwargs
    assert (
        sent["content"]
        == "Today's games: Boss Battle Blitz, Quicktype Racer, Roll A Dice"
    )
    assert sent["ephemeral"]


def won(event, kind):
    return event.wins[kind]["id"]


def test_the_most_tickets_wins_one_and_a_ticket_is_drawn_for_the_other(
    cafe, event, clock
):
    event.tickets = {A: 9, B: 5, C: 5, D: 1}
    posts = cafe.bot.get_channel.return_value.send
    clock[0] = rush.END
    event.game = object()  # a game still being played finishes first
    asyncio.run(event.minute())
    assert event.wins is None
    event.game = None
    asyncio.run(event.minute())
    drawn = won(event, "draw")
    assert won(event, "top") == A and drawn in (B, C, D) and not event.running
    told = [call.kwargs["content"] for call in posts.await_args_list]
    assert [text.split(" ", 1)[0] for text in told] == [f"<@{A}>", f"<@{drawn}>"]
    assert all("open a ticket within 24 hours" in text for text in told)
    cafe.bot.get_channel.assert_called_with(rush.NEWS_CHANNEL)
    logged = {
        key[0]: [line[1] for line in group["lines"]]
        for key, group in record.groups.items()
    }
    assert logged == {
        A: ["had the most **Holiday Rush** tickets"],
        drawn: ["won the **Holiday Rush** draw"],
    }
    assert asyncio.run(event.standing(A))["ends"] == "Draw is over"


def test_each_winner_has_a_day_to_claim_or_the_prize_moves_on(cafe, event, clock):
    event.tickets = {A: 9, B: 5, C: 3, D: 1}
    posts = cafe.bot.get_channel.return_value.send
    clock[0] = rush.END
    asyncio.run(event.minute())
    drawn = won(event, "draw")
    cafe.bot.get_guild.return_value.text_channels = [
        MagicMock(category_id=rush.CLAIM_CATEGORY, topic=str(drawn))
    ]
    clock[0] += rush.CLAIM_SECONDS - 60
    asyncio.run(event.minute())
    assert event.wins["draw"]["claimed"] and not event.wins["top"]["claimed"]
    assert won(event, "top") == A and posts.await_count == 2 and not event.settled
    clock[0] += 60
    asyncio.run(event.minute())
    # the next most tickets among those who have not won or passed
    left = [user_id for user_id in (B, C, D) if user_id != drawn]
    assert won(event, "top") == left[0] and event.passed == [A]
    assert posts.await_count == 3 and won(event, "draw") == drawn
    again = rush.HolidayRush(cafe.bot)
    assert (again.wins, again.passed) == (event.wins, [A]) and not again.running
    cafe.bot.get_guild.return_value.text_channels.append(
        MagicMock(category_id=rush.CLAIM_CATEGORY, topic=str(left[0]))
    )
    asyncio.run(again.minute())
    assert again.settled and rush.HolidayRush(cafe.bot).settled
    assert posts.await_count == 3


def test_a_tie_for_the_most_is_broken_at_random(cafe, event, clock):
    tops = set()
    for _ in range(40):
        event.tickets, event.wins = {A: 5, B: 5, C: 1}, None
        clock[0] = rush.END
        asyncio.run(event.minute())
        tops.add(won(event, "top"))
        assert won(event, "draw") not in (0, won(event, "top"))
    assert tops == {A, B}


def test_members_who_left_are_not_drawn_and_nobody_is_fine(cafe, event, clock):
    event.tickets = {A: 5, B: 500}
    cafe.bot.get_guild.return_value.get_member = lambda user_id: (
        member(A) if user_id == A else None
    )
    clock[0] = rush.END
    asyncio.run(event.minute())
    assert (won(event, "top"), won(event, "draw")) == (A, 0) and not event.settled
    clock[0] += rush.CLAIM_SECONDS
    asyncio.run(event.minute())
    assert (won(event, "top"), won(event, "draw")) == (0, 0) and event.settled
    empty = rush.HolidayRush(cafe.bot)
    empty.tickets, empty.wins, empty.passed = {}, None, []
    asyncio.run(empty.minute())
    assert empty.settled


def test_the_cards_draw():
    win = {
        "name": "A very long member name " * 3,
        "avatar": None,
        "tickets": 1,
        "line": "Drawn from 1 ticket",
    }
    assert rush.draw_winner(win) and rush.draw_typed("Shelly Colt Bull Brock")


def test_a_guessing_game_ends_when_everyone_guessed_wrong(cafe, event, only):
    only("Simple Math Game")

    async def moves(game, view):
        wrong = next(n for n, child in enumerate(view.children) if not child.right)
        for user_id in (A, B, C):
            assert not view.done.is_set()
            await press(cafe, view, user_id, wrong)
        assert view.done.is_set()

    assert "Nobody got it" in played(event, "Simple Math Game", moves)
    assert event.tickets == {}


def test_games_end_when_time_runs_out(cafe, event, only, monkeypatch):
    """Nobody plays: every game ends by itself, with no ticket."""
    waits = []
    real_wait = asyncio.wait_for

    async def quick(awaitable, timeout):
        waits.append(timeout)
        return await real_wait(awaitable, 0.01 if timeout < rush.LIMIT_SECONDS else 5)

    monkeypatch.setattr(rush.asyncio, "wait_for", quick)
    monkeypatch.setattr(
        rush, "render", AsyncMock(return_value=MagicMock(filename="rush.jpg"))
    )
    channel = cafe.bot.get_channel.return_value
    for title in rush.GAMES:
        only(title)
        channel.send.return_value.reply.reset_mock()
        asyncio.run(event.play({"pool": [A, B, C], "channel": MAIN}))
        assert channel.send.return_value.reply.await_count == 1, title
        assert event.game is None
    assert event.tickets == {} and max(waits) == rush.LIMIT_SECONDS


def test_a_game_that_never_ends_is_cut_off(cafe, event, only, monkeypatch):
    async def stuck(game):
        await asyncio.Event().wait()

    monkeypatch.setitem(rush.GAMES, "Stuck", (stuck, 1))
    monkeypatch.setattr(rush, "LIMIT_SECONDS", 0.01)
    only("Stuck")
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(event.play({"pool": [A], "channel": MAIN}))
    assert event.game is None


def test_the_meter_matches_a_plain_count_over_a_long_chat(event):
    """A long random chat: what counts, who can play and when games start."""
    import random

    chance = random.Random(7)
    last, pool, count, games = None, set(), 0, []
    for number in range(1, 6000):
        author = chance.choice((A, B, C, D))
        channel = chance.choice(MAIN_CHAT_CHANNELS + [5])
        words = chance.choice(("here is a real message", ""))
        target = event.target
        counted = event.counts(said(author, number, channel, words))
        should = channel != 5 and bool(words) and author != last
        assert counted == should, number
        if should:
            last, count = author, count + 1
            pool.add(author)
            if count == target:
                games.append({"pool": sorted(pool), "channel": channel})
                pool, count = set(), 0
        assert (event.count, event.pool, event.last) == (count, pool, last)
        assert event.count < event.target
    assert event.queue == games and len(games) > 30
    assert all(len(entry["pool"]) >= 2 for entry in games)


def test_chat_to_ticket_from_end_to_end(cafe, event, only):
    """Messages fill the meter, the game starts by itself, the winner is paid."""
    only("Snatch The Watermelon")
    event.target = 4
    channel = cafe.bot.get_channel.return_value
    cafe.bot.wait_until_ready = AsyncMock()
    cafe.bot.is_closed.return_value = False

    async def run():
        loop = asyncio.ensure_future(event.play_loop())
        for number, author in enumerate((A, B, A, C), 1):
            message = said(author, number)
            message.guild = True
            await event.on_message(message)
        for _ in range(50):
            await real_sleep(0)
            if event.game and event.game.message:
                break
        # Chat goes on during the game and fills the next meter.
        event.target = 2
        for number, author in enumerate((D, C), 10):
            message = said(author, number)
            message.guild = True
            await event.on_message(message)
        assert len(event.queue) == 2
        view = channel.send.await_args.kwargs["view"]
        assert (await press(cafe, view, D)).send_message.await_args.args[
            0
        ] == rush.OUTSIDE
        await press(cafe, view, C)
        for _ in range(50):
            await real_sleep(0)
            if len(event.queue) == 1 and event.game and event.game.message:
                break
        second = channel.send.await_args.kwargs["view"]
        assert second is not view and event.game.pool == {C, D}
        assert (await press(cafe, second, A)).send_message.await_args.args[
            0
        ] == rush.OUTSIDE
        await press(cafe, second, D)
        for _ in range(50):
            await real_sleep(0)
        loop.cancel()

    asyncio.run(run())
    assert event.tickets == {C: 1, D: 1} and event.queue == []
    assert not event.ready.is_set()
    logged = [line[1] for group in record.groups.values() for line in group["lines"]]
    assert logged.count("won **Snatch The Watermelon**") == 2


def test_what_every_game_posts_fits_discord(cafe, event, only, monkeypatch):
    """Real buttons and embeds for every game: rows, labels and lengths."""
    monkeypatch.setattr(
        rush, "render", AsyncMock(return_value=MagicMock(filename="rush.jpg"))
    )
    channel = cafe.bot.get_channel.return_value
    pool = list(range(1, 41))  # a meter filled by forty members

    async def moves(game, view):
        sent = channel.send.await_args.kwargs
        assert len(sent["content"]) <= 2000
        assert len(sent["embed"].description) <= 4096
        if view:
            assert 1 <= len(view.to_components()) <= 5
            view.end()
        game.inbox.put_nowait(None)

    for title in rush.GAMES:
        only(title)
        played(event, title, moves, pool)


def test_a_taken_square_and_a_guessed_letter_stay_as_they_are(cafe, event, only):
    only("Tic Tac Tok")

    async def square(game, view):
        first, second = (A, B) if "<@11>'s turn" in shown(game) else (B, A)
        await press(cafe, view, first, 0)
        taken = await press(cafe, view, second, 0)
        assert "taken" in taken.send_message.await_args.args[0]
        assert view.children[0].emoji.name == "❌"
        view.end()

    played(event, "Tic Tac Tok", square, (A, B))
    only("Hangman")

    async def letter(game, view):
        await press(cafe, view, A, 23)  # X is in no Brawler's name here
        left = shown(game)
        again = await press(cafe, view, B, 23)
        assert "already guessed" in again.send_message.await_args.args[0]
        assert shown(game) == left
        view.end()

    played(event, "Hangman", letter)


def test_chat_outside_the_event_asks_for_no_level(cafe, event, clock):
    level = cafe.cogs["Leveling"].level_of
    level.reset_mock()
    elsewhere, late = said(A, 1, channel=5), said(A, 2)
    elsewhere.guild = late.guild = True
    asyncio.run(event.on_message(elsewhere))
    clock[0] = rush.END
    asyncio.run(event.on_message(late))
    assert not level.called and event.count == 0


def had(user_id):
    return u_star_drops(user_id).get() or 0, u_mega_boxes(user_id).get() or 0


def test_the_first_game_and_the_first_win_of_a_day_pay_once(cafe, event, only, clock):
    week = ledger.items[ledger.week_key()]
    before = week["star_drop"]["dropped"], week["mega_box"]["dropped"]
    only("Snatch The Watermelon")

    async def moves(game, view):
        await press(cafe, view, D)  # an outsider's press is not playing
        await press(cafe, view, B)
        await press(cafe, view, A)  # too late: the game is over

    text = played(event, "Snatch The Watermelon", moves)
    assert "First game today, +1 Star Drop:** <@12>" in text
    assert "First win today, +1 Mega Box:** <@12>" in text
    assert [had(u) for u in (A, B, C, D)] == [(0, 0), (1, 1), (0, 0), (0, 0)]

    only("Simple Math Game")

    async def guess(game, view):
        wrong = next(n for n, child in enumerate(view.children) if not child.right)
        await press(cafe, view, A, wrong)  # A plays and loses
        await press(cafe, view, B, right(view))

    text = played(event, "Simple Math Game", guess)
    assert "Star Drop:** <@11>" in text and "Mega Box" not in text
    assert [had(u) for u in (A, B)] == [(1, 0), (1, 1)] and event.tickets == {B: 2}

    # Still the same day after a restart; a new day at 4pm pays again.
    event = rush.HolidayRush(cafe.bot)
    only("Snatch The Watermelon")
    played(event, "Snatch The Watermelon", lambda game, view: press(cafe, view, A))
    assert had(A) == (1, 1)
    clock[0] = rush.START + 86400
    played(event, "Snatch The Watermelon", lambda game, view: press(cafe, view, A))
    assert had(A) == (2, 2) and had(B) == (1, 1)
    logged = [line[1] for group in record.groups.values() for line in group["lines"]]
    assert {"first game today", "first win today"} <= set(logged)
    after = week["star_drop"]["dropped"], week["mega_box"]["dropped"]
    assert (after[0] - before[0], after[1] - before[1]) == (3, 3)


def test_typing_an_answer_is_playing(cafe, event, only):
    only("Egg Walk")

    async def walk(game, view):
        for author, words in ((A, "1"), (B, "nice one everybody"), (C, "3")):
            message = said(author, 1, words="")
            message.content, message.guild = words, True
            await event.on_message(message)

    played(event, "Egg Walk", walk)
    assert [had(u) for u in (A, B, C)] == [(1, 0), (0, 0), (1, 0)]


def asks(event, words, admin=True, channel=rush.TEST_CHANNEL, others=(B,)):
    """An admin types a `-rush` line in the test channel; gives the message."""
    message = said(A, 1, channel, words=None)
    message.content = words
    message.author.guild_permissions.administrator = admin
    message.reply = AsyncMock()
    message.channel.send = AsyncMock()
    message.channel.send.return_value.reply = AsyncMock()
    message.channel.guild = event.bot.get_guild.return_value

    async def history(limit):
        for author in others:
            yield said(author, 2, channel)

    message.channel.history = history
    return message


def test_rush_alone_lists_every_game(cafe, event):
    for words in ("-rush", "-rush quicktype", "-rush 99", "-rush nothing"):
        message = asks(event, words)
        asyncio.run(event.on_message(message))
        listing = message.reply.await_args.kwargs["embed"].description
        assert all(title in listing for title in rush.GAMES)
        assert not message.channel.send.await_count


def test_rush_plays_the_named_game_for_no_reward(cafe, event, only, clock):
    clock[0] = rush.START - 86400  # works before the event starts
    for words in ("-rush 4", "-rush WATERMELON"):
        message = asks(event, words)

        async def run():
            task = asyncio.ensure_future(event.on_message(message))
            for _ in range(200):
                await real_sleep(0)
                if event.game and event.game.message:
                    break
            assert event.game.title == "Snatch The Watermelon"
            assert event.game.pool == {A, B}
            view = message.channel.send.await_args.kwargs["view"]
            await press(cafe, view, B)
            await asyncio.wait_for(task, 5)

        asyncio.run(run())
        result = message.channel.send.return_value.reply.await_args.kwargs["embed"]
        assert f"Test game, no rewards. Won by: <@{B}>" in result.description
    assert not event.tickets and event.ref.child("daily").get() is None
    assert u_star_drops(B).get() is None and u_mega_boxes(B).get() is None
    assert event.game is None and not event.table.locked()


def test_rush_is_for_admins_in_the_test_channel(cafe, event):
    for message in (
        asks(event, "-rush", admin=False),
        asks(event, "-rush 4", admin=False),
        asks(event, "-rush 4", channel=MAIN),
    ):
        asyncio.run(event.on_message(message))
        assert not message.reply.await_count and not message.channel.send.await_count
    alone = asks(event, "-rush tic tac", others=())
    asyncio.run(event.on_message(alone))
    assert "needs 2 members" in alone.reply.await_args.args[0]
    assert not alone.channel.send.await_count
