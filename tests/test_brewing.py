import asyncio
from unittest.mock import MagicMock

from discord import app_commands

from brawl.Currency import quests, settings
from brawl.Currency.helper import ROAST_TYPES
from tests.conftest import text

USER = 1
LIGHT = app_commands.Choice(name="Light Roast", value="light")

SELL = "Use /sell when it is ready"


def user(cafe, path):
    return cafe.ref(f"Cafe Economy/{USER}/{path}")


def brew(cafe):
    cog = cafe.cogs["Brewing"]
    sent = cafe.interaction(USER)
    asyncio.run(cog.brew.callback(cog, sent, LIGHT))
    return sent


def pressing(cafe, sent, who=USER):
    press = cafe.interaction(who)
    press.message.embeds = []
    press.message.content = ""
    press.message.attachments = [MagicMock(filename=sent["file"].filename)]
    return press


def test_only_the_brewer_can_insure(cafe):
    user(cafe, "balance").set({"Beans": 5000})
    sent = brew(cafe).followup.send.call_args.kwargs
    press = pressing(cafe, sent, who=USER + 1)
    asyncio.run(sent["view"].children[0].callback(press))
    assert "not your brew" in text(press.response.send_message.call_args)
    assert user(cafe, "inventory/brews/active_brew/insured").get() is False


def sell(cafe):
    cog = cafe.cogs["Brewing"]
    sent = cafe.interaction(USER)
    asyncio.run(cog.sell.callback(cog, sent))
    return sent


def test_brew_costs_beans_and_starts_a_batch(cafe):
    user(cafe, "balance").set({"Beans": 5000})
    brew(cafe)
    assert user(cafe, "balance/Beans").get() == 5000 - ROAST_TYPES["light"]["cost"]
    batch = user(cafe, "inventory/brews/active_brew").get()
    assert batch["roast_type"] == "light" and not batch["insured"]
    assert batch["end_time"] - batch["start_time"] == ROAST_TYPES["light"]["time"]


def test_brew_needs_enough_beans(cafe):
    user(cafe, "balance").set({"Beans": 10})
    brew(cafe)
    assert user(cafe, "balance/Beans").get() == 10
    assert user(cafe, "inventory/brews/active_brew").get() is None


def test_insurance_button_charges_and_marks_the_batch(cafe):
    user(cafe, "balance").set({"Beans": 5000})
    sent = brew(cafe).followup.send.call_args.kwargs
    view = sent["view"]
    press = pressing(cafe, sent)
    asyncio.run(view.children[0].callback(press))
    after = press.response.edit_message.call_args.kwargs["view"]
    assert after.children[-1].label == SELL
    cost = ROAST_TYPES["light"]["cost"] + ROAST_TYPES["light"]["insurance_cost"]
    assert user(cafe, "balance/Beans").get() == 5000 - cost
    assert user(cafe, "inventory/brews/active_brew/insured").get() is True


def test_insurance_button_ignores_an_older_brew(cafe):
    user(cafe, "balance").set({"Beans": 5000})
    sent = brew(cafe).followup.send.call_args.kwargs
    user(cafe, "inventory/brews/active_brew/batch_id").set("OTHER")
    press = pressing(cafe, sent)
    asyncio.run(sent["view"].children[0].callback(press))
    assert user(cafe, "balance/Beans").get() == 5000 - ROAST_TYPES["light"]["cost"]
    assert user(cafe, "inventory/brews/active_brew/insured").get() is False


def test_sell_waits_until_the_batch_is_ready(cafe):
    user(cafe, "balance").set({"Beans": 5000})
    brew(cafe)
    sell(cafe)
    assert user(cafe, "inventory/brews/active_brew").get() is not None
    assert user(cafe, "balance/Tokens").get() is None


def test_sell_pays_tokens_and_clears_the_batch(cafe, monkeypatch):
    monkeypatch.setattr("brawl.Currency.brewing.random.random", lambda: 1)
    user(cafe, "balance").set({"Beans": 5000})
    brew(cafe)
    user(cafe, "inventory/brews/active_brew/end_time").set(1)
    sent = sell(cafe)
    assert user(cafe, "inventory/brews/active_brew").get() is None
    tokens = user(cafe, "balance/Tokens").get() or 0
    assert tokens in ROAST_TYPES["light"]["payout"]
    assert user(cafe, "inventory/brews/stats/total_tokens").get() == tokens
    assert sent.followup.send.called


def test_first_brew_completes_the_daily_brew_quest(cafe, monkeypatch):
    monkeypatch.setattr(
        quests,
        "generate_order",
        lambda level=0: {"brew_start": {"current": 0, "goal": 1}},
    )
    user(cafe, "balance").set({"Beans": 5000})
    brew(cafe)
    spent = ROAST_TYPES["light"]["cost"]
    earned = settings.get("order_task") + settings.get("order_bonus")
    assert user(cafe, "balance/Beans").get() == 5000 - spent + earned


def test_the_first_tutorial_brew_is_free_ready_and_insured(cafe):
    from brawl.Currency import tutorial
    from brawl.Currency.db import u_tutorial

    u_tutorial(USER).set(tutorial.BREW_STEP)
    user(cafe, "balance").set({"Beans": 0, "Tokens": 0})
    sent = brew(cafe)
    active = user(cafe, "inventory/brews/active_brew").get()
    assert active["insured"] and active["end_time"] <= active["start_time"]
    assert user(cafe, "balance").get()["Beans"] == 0
    first = sent.followup.send.call_args_list[0].kwargs["view"]
    assert first.children[-1].label == SELL
    assert u_tutorial(USER).get() == tutorial.SELL_STEP

    assert "need" in brew_again(cafe)


def brew_again(cafe):
    user(cafe, "inventory/brews/active_brew").delete()
    return text(brew(cafe).response.send_message.call_args)


def test_the_log_says_how_a_brew_was_sold():
    from brawl.Currency.brewing import sold

    assert sold("Dark Roast", 0, False, False, 0) == "burnt a **Dark Roast**"
    assert sold("Dark Roast", 4, False, False, 0) == "sold a **Dark Roast**"
    assert sold("Dark Roast", 9, True, True, 2) == (
        "sold a perfect **Dark Roast**, saved from burning, "
        "with the Master Barista bonus"
    )


def rolls(monkeypatch, payout):
    """Fixes the dice: the brew pays `payout` and is never perfect."""
    from brawl.Currency import brewing

    monkeypatch.setattr(brewing.random, "choices", lambda *a, **k: [payout])
    monkeypatch.setattr(brewing.random, "random", lambda: 1)


def express(cafe, roast, master=False, **brew):
    """Buys an Express Order on a waiting brew; gives the Tokens it paid and the reply."""
    from brawl.Currency.db import u_shop_cooldowns
    from brawl.Currency.helper import MASTER_ROLE_ID

    u_shop_cooldowns(USER, "instant_brew").delete()
    user(cafe, "balance").set({"Beans": 9000, "Tokens": 0})
    user(cafe, "inventory/brews/active_brew").set(
        {"roast_type": roast, "end_time": 9e12, "start_time": 1, **brew}
    )
    sent = cafe.interaction(USER)
    if master:
        role = MagicMock(id=MASTER_ROLE_ID)
        sent.guild.get_role.side_effect = lambda id: role if id == role.id else None
        sent.user.roles = [role]
    shop = cafe.cogs["Shop"]
    asyncio.run(shop._process_effect_purchase(sent, USER, "instant_brew"))
    assert user(cafe, "inventory/brews/active_brew").get() is None
    return user(cafe, "balance/Tokens").get() or 0, sent


def test_express_order_pays_the_master_barista_bonus(cafe, monkeypatch):
    rolls(monkeypatch, 25)
    assert express(cafe, "golden")[0] == 25
    assert express(cafe, "golden", master=True)[0] == 25 + 12


def test_express_order_sells_by_the_same_rules_as_sell(cafe, monkeypatch):
    rolls(monkeypatch, 0)
    assert express(cafe, "dark")[0] == 0
    saved = cafe.cogs["Brewing"].get_min_nonzero_reward("dark")
    assert express(cafe, "dark", insured=True)[0] == saved


def test_express_order_says_what_the_sale_paid():
    from brawl.Currency.shop import sold_now

    sale = {"tokens": 0, "perfect": False, "revived": False, "saved": False, "bonus": 0}
    assert sold_now(sale) == "Your brew burnt, so it paid nothing."
    sale.update(tokens=37, bonus=12)
    assert sold_now(sale) == "Your brew sold for 37 Tokens. Master Barista bonus +12."
