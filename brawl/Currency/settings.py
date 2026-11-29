"""Numbers and on/off switches staff can change from /economy without a deploy."""

from firebase_admin import db

from brawl.Currency import config
from brawl.Currency.db import G_ROOT
from brawl.Currency.helper import MAIN_GUILD_ID, NO_EMOTE
from brawl.Currency.panel import notice

# Each setting: its group, its name, and the number it has when nobody changed it.
SETTINGS = {
    "chat_member": ("Chat", "Daily Bean limit", config.CHAT_LIMITS["member"]),
    "chat_booster": ("Chat", "Booster limit", config.CHAT_LIMITS["booster"]),
    "chat_ultra": ("Chat", "Ultra Tier limit", config.CHAT_LIMITS["ultra"]),
    "chat_weekend": ("Chat", "Weekend multiplier", config.CHAT_WEEKEND_MULTIPLIER),
    "clock_in": ("Clock In", "Beans", config.DAILY_BEANS),
    "clock_in_booster": ("Clock In", "Booster Beans", config.BOOSTER_DAILY_BEANS),
    "clock_in_ultra": ("Clock In", "Ultra Tier bonus", config.ULTRA_DAILY_BONUS),
    "order_task": ("Today's Order", "Beans a task", config.QUEST_BEAN_REWARDS["daily"]),
    "order_bonus": ("Today's Order", "Bonus Beans", config.QUEST_BONUS_BEANS["daily"]),
    "order_chat": ("Today's Order", "Chat Beans target", config.ORDER_CHAT_BEANS),
    "boss_visits": ("Boss", "Visits a day", config.BOSS_VISITS),
    "token_drops": (
        "Thermometer",
        "Token drops a day",
        config.THERMOMETER_DAILY_TOKEN_DROPS,
    ),
    "coinflip": ("Games", "Coinflips a day", config.DAILY_GAMBLING_LIMITS["coinflip"]),
    "blackjack": (
        "Games",
        "Blackjacks a day",
        config.DAILY_GAMBLING_LIMITS["blackjack"],
    ),
    "passes": ("Stamp Card", "Passes a month", config.STAMP_MONTHLY_LIMIT),
    "table_tokens": ("Tables", "Top table Tokens", config.TABLE_WINNER_TOKENS),
    "topic": ("Topics", "Beans for a topic", config.TOPIC_BEANS),
    "welcome": ("Welcome", "Beans a welcome", config.WELCOME_BUTTON_REWARD),
}
# Each system that can be closed, and what members are told is closed.
SWITCHES = {
    "boss": "Boss visits",
    "token_drops": "Thermometer Token drops",
    "games": "Games",
    "brewing": "Brewing",
    "buying": "Buying in the shop",
    "poll": "The daily poll",
}

saved = None  # what staff changed, read once and kept in memory


def ref():
    return db.reference(f"{G_ROOT}/{MAIN_GUILD_ID}/settings")


def load():
    global saved
    if saved is None:
        found = ref().get() or {}
        saved = {
            "values": found.get("values") or {},
            "closed": found.get("closed") or {},
        }
    return saved


def get(key):
    """A setting as it is now."""
    return load()["values"].get(key, SETTINGS[key][2])


def change(key, value=None):
    """Sets a number for everyone at once; None puts the default back."""
    values = load()["values"]
    if value is None or value == SETTINGS[key][2]:
        values.pop(key, None)
    else:
        values[key] = value
    ref().child("values").set(values)
    return get(key)


def paused(system):
    return bool(load()["closed"].get(system))


def pause(system, closed):
    """Closes a system or opens it again."""
    switches = load()["closed"]
    switches.pop(system, None)
    if closed:
        switches[system] = True
    ref().child("closed").set(switches)


def closed_line(system):
    return f"{NO_EMOTE} {SWITCHES[system]} can't be used right now. Please come back later."


async def closed(interaction, system):
    """Tells the member a closed system is closed. True when it is."""
    if not paused(system):
        return False
    send = (
        interaction.followup.send
        if interaction.response.is_done()
        else interaction.response.send_message
    )
    await send(embed=notice(closed_line(system), "bad"), ephemeral=True)
    return True


async def setup(bot):
    pass
