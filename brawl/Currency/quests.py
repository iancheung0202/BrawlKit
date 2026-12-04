import datetime
import random
import time

from brawl.Currency import events, settings
from brawl.Currency.card import BACKGROUND, render
from brawl.Currency.config import (
    ORDER_FILLER,
    ORDER_LABELS,
    ORDER_STAMP_WORD,
    ORDER_STAMPS,
    ORDER_STATION_TASKS,
    ORDER_TASK_LEVELS,
    STAMP_GOALS,
)
from brawl.Currency.db import u_daily_checkin_streaks, u_quests, u_veteran
from brawl.Currency.guide import guide
from brawl.Currency.helper import (
    BEAN_EMOTE,
    STAMP_EMOTE,
    YES_EMOTE,
)
from brawl.Currency.ladder import level_of
from brawl.Currency.rewardcard import draw_order

QUEST_TYPES = list(ORDER_LABELS)


class Progress(list):
    """The lines a finished task prints, with the Beans and Stamp they came with."""

    beans = 0
    stamp = False
    # Mega Boxes the Stamp came with, when it was a fifth Stamp.
    boxes = 0
    # The pass the member can redeem now, named once their Stamps reach its goal.
    redeem = None


ARROW = "<:fastforward:1351972114433048719>"


def midnight(day):
    return int(day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def get_next_daily_reset():
    now = datetime.datetime.now(datetime.timezone.utc)
    return midnight(now + datetime.timedelta(days=1))


async def order_level(bot, user_id, guild_id):
    """Veterans have every station, so every task can be on their order."""
    if u_veteran(user_id).get():
        return max(ORDER_TASK_LEVELS.values())
    return await level_of(bot, user_id, guild_id)


def generate_order(level):
    unlocked = [task for task, need in ORDER_TASK_LEVELS.items() if level >= need]
    tasks = random.sample(unlocked, min(ORDER_STATION_TASKS, len(unlocked)))
    if len(tasks) < ORDER_STATION_TASKS:
        tasks.append(ORDER_FILLER)
    order = {task: {"current": 0, "goal": 1} for task in tasks}
    order["chat_earnings"] = {"current": 0, "goal": settings.get("order_chat")}
    return order


def label(task, goal):
    return ORDER_LABELS[task].format(goal=goal)


def clocked_in(user_id):
    last = (u_daily_checkin_streaks(user_id).get() or {}).get("last_claim", 0)
    return int(last // 86400) == int(time.time() // 86400)


def order_tasks(user_id):
    """Today's Order. A member takes it by clocking in, so it is empty before that."""
    if not clocked_in(user_id):
        return []
    daily = u_quests(user_id).child("daily").get() or {}
    if time.time() >= daily.get("end_time", 0):
        return []
    quests = daily.get("quests", {})
    done = daily.get("completed", {})
    return [
        (task, label(task, quests[task]["goal"]), quests[task], task in done)
        for task in ORDER_LABELS
        if task in quests
    ]


def order_lines(user_id):
    return [
        (
            f"{YES_EMOTE} ~~{name}~~"
            if done
            else f"▫️ {name} `{data['current']:,}/{data['goal']:,}`"
        )
        for _, name, data, done in order_tasks(user_id)
    ]


async def update_quest(
    user_id, guild_id, quest_dict, bot, refresh_only=False, chat=None
):
    """Moves Today's Order forward and pays for what got finished.

    chat is (Beans earned from chat today, the member's daily chat limit): the chat
    task follows both, so its goal is always the limit this member has right now.
    """
    ref = u_quests(user_id).child("daily")
    data = ref.get() or {}
    if time.time() >= data.get("end_time", 0):
        data = {
            "quests": generate_order(await order_level(bot, user_id, guild_id)),
            "end_time": get_next_daily_reset(),
            "completed": {},
        }
        ref.set(data)
    if refresh_only:
        return []

    quests = data.get("quests", {})
    completed = data.get("completed", {})
    if not clocked_in(user_id):
        # Work done before clocking in is kept, and paid when the member clocks in.
        for quest, amount in quest_dict.items():
            if quest in quests and quest not in completed:
                quests[quest]["current"] = min(
                    quests[quest]["current"] + amount, quests[quest]["goal"]
                )
        if quest_dict:
            ref.child("quests").set(quests)
        return []
    each, bonus = settings.get("order_task"), settings.get("order_bonus")
    beans, done, whole = 0, [], False
    messages = Progress()
    updated = False
    moves = {quest: 0 for quest in quests} | dict(quest_dict)
    if chat and "chat_earnings" in quests and "chat_earnings" not in completed:
        earned, limit = chat
        quests["chat_earnings"] = {"current": min(earned, limit), "goal": limit}
        moves["chat_earnings"] = 0
    for quest, amount in moves.items():
        if quest not in quests or quest in completed:
            continue
        quests[quest]["current"] += amount
        if quests[quest]["current"] < quests[quest]["goal"]:
            updated = updated or bool(amount) or quest == "chat_earnings"
            continue
        updated = True
        completed[quest] = True
        beans += each
        done.append(label(quest, quests[quest]["goal"]))
        messages.append(
            f"{YES_EMOTE} **{label(quest, quests[quest]['goal'])}** ‎ {ARROW} ‎ "
            f"{BEAN_EMOTE} `+{each}`"
        )
    if not updated:
        return []

    if len(completed) == len(quests) and "bonus_awarded" not in data:
        data["bonus_awarded"] = whole = True
        messages.stamp = True
        from brawl.Currency.stampcard import TIERS, boxes, stamps

        before = stamps(user_id)
        await events.emit("order", user_id)
        have = stamps(user_id)
        messages.boxes = boxes(before, have)
        messages.redeem = next(
            (
                TIERS[tier]
                for tier in reversed(list(TIERS))
                if have >= STAMP_GOALS[tier]
            ),
            None,
        )
        messages.append(
            f"<a:tada:1227425729654820885> **Order complete!** ‎ {ARROW} ‎ "
            f"{STAMP_EMOTE} **{ORDER_STAMPS} {ORDER_STAMP_WORD}** and {BEAN_EMOTE} `+{bonus}`"
        )
    data["quests"] = quests
    data["completed"] = completed
    ref.set(data)

    currency = bot.get_cog("CurrencySystem")
    for amount, what in (
        (beans, f"worked on **Today's Order** ({', '.join(done)})"),
        (bonus * whole, None),
    ):
        if amount and currency:
            await currency.add_beans(
                user_id, amount, skip_quest_check=True, reason="order", what=what
            )
    messages.beans = beans + bonus * whole
    return messages


def standing(user_id):
    """Today's Order as the rows a card draws."""
    return [
        (
            name,
            "Done" if done else f"{task['current']:,} / {task['goal']:,}",
            done,
            1 if done else task["current"] / task["goal"],
        )
        for _, name, task, done in order_tasks(user_id)
    ]


async def order_card(user_id, messages):
    progress = {
        "tasks": standing(user_id),
        "beans": getattr(messages, "beans", 0),
        "stamp": getattr(messages, "stamp", False),
        "redeem": getattr(messages, "redeem", None),
        "boxes": getattr(messages, "boxes", 0),
        "background": BACKGROUND,
    }
    return await render(draw_order, progress, name="order")


def order_guide(messages):
    """The buttons under an order strip: redeem when a pass is ready."""
    name = getattr(messages, "redeem", None)
    return guide(
        "order",
        (
            f"Use /redeem to claim your {name}"
            if name
            else "Use /balance to view your Stamp Card"
        ),
    )


async def report(interaction, messages):
    """After a station reply: Today's Order, if the reply moved it."""
    if messages:
        await interaction.followup.send(
            file=await order_card(interaction.user.id, messages),
            view=order_guide(messages),
            ephemeral=True,
        )


async def setup(bot):
    pass
