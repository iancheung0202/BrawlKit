import random
import secrets
import time

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import View

from brawl.Currency import ledger, record, wallet
from brawl.Currency.brewcard import draw_brewing, draw_sold
from brawl.Currency.card import BACKGROUND, GOLD, GREEN, MUTED, RED, render
from brawl.Currency.config import (
    PERFECT_BREW_BOOSTED_CHANCE,
    PERFECT_BREW_MULTIPLIER,
    REFERRAL_MASTER_BONUS,
)
from brawl.Currency.db import g_invites_member_data, sync_sell_alarm
from brawl.Currency.guide import guide as buttons
from brawl.Currency.helper import (
    BEAN_EMOTE,
    BRIDGE_ROLE_ID,
    EFFECT_EMOTE,
    MAIN_GUILD_ID,
    MASTER_ROLE_ID,
    NO_EMOTE,
    PERFECT_BREW_CHANCE,
    ROAST_TYPES,
    TRAINEE_ROLE_ID,
    ULTRA_TIER_ROLE_ID,
    UNLOCK_REQ,
)
from brawl.Currency.ladder import locked
from brawl.Currency.panel import framed, notice, reframed
from brawl.Currency.quests import report, update_quest
from brawl.Currency.tutorial import BREW_STEP, hint, step_of


def sold(name, tokens, perfect, saved, bonus):
    """How a brew was sold, as the log says it."""
    if not tokens:
        return f"burnt a **{name}**"
    return (
        f"sold a {'perfect ' * perfect}**{name}**"
        + ", saved from burning" * saved
        + ", with the Master Barista bonus" * bool(bonus)
    )


class Brewing(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def economy(self):
        return self.bot.get_cog("CurrencySystem")

    async def insure_brew(self, user_id: int, roast_type: str):
        """Insure an active brew and deduct insurance cost"""
        insurance_cost = ROAST_TYPES[roast_type]["insurance_cost"]
        active_effects = await self.economy.effect_manager.get_user_active_effects(
            user_id
        )
        free_insurance = "free_insurance" in active_effects

        guild = self.bot.get_guild(MAIN_GUILD_ID)
        if guild:
            member = guild.get_member(user_id)
            ultra_role = guild.get_role(ULTRA_TIER_ROLE_ID)
            if member and ultra_role and ultra_role in member.roles:
                free_insurance = True

        if not free_insurance:
            beans, tokens = await self.economy.get_balance(user_id)
            if beans < insurance_cost:
                return False

            await wallet.change(
                user_id,
                beans=-insurance_cost,
                reason="brew",
                what=f"insured a **{ROAST_TYPES[roast_type]['name']}**",
            )

        ref = self.economy._get_brew_ref(user_id)
        data = ref.get() or {}
        if "active_brew" in data:
            data["active_brew"]["insured"] = True
            data["active_brew"]["free_insurance"] = free_insurance
            ref.set(data)

            return True
        return False

    def get_min_nonzero_reward(self, roast_type: str) -> int:
        """Get the minimum non-zero reward for a roast type"""
        rewards = ROAST_TYPES[roast_type]["payout"]
        non_zero = [r for r in rewards if r > 0]
        return min(non_zero) if non_zero else 0

    class InsuranceView(View):
        def __init__(self, cog):
            super().__init__(timeout=None)
            self.cog = cog
            self.free = False

        async def free_for(self, user_id):
            effects = await self.cog.economy.effect_manager.get_user_active_effects(
                user_id
            )
            guild = self.cog.bot.get_guild(MAIN_GUILD_ID)
            member = guild.get_member(user_id) if guild else None
            role = guild.get_role(ULTRA_TIER_ROLE_ID) if guild else None
            return "free_insurance" in effects or bool(
                member and role and role in member.roles
            )

        async def update_button_for_user(self, user_id, roast):
            self.free = await self.free_for(user_id)
            cost = ROAST_TYPES[roast]["insurance_cost"]
            self.insure_button.label = f"Insure for {cost:,} Beans"
            if self.free:
                self.insure_button.label = "Insure for free"
                self.insure_button.emoji = EFFECT_EMOTE
                self.insure_button.style = discord.ButtonStyle.blurple

        @discord.ui.button(
            label="Insure with Beans",
            style=discord.ButtonStyle.green,
            emoji="🛡️",
            custom_id="insure_with_beans",
        )
        async def insure_button(
            self, interaction: discord.Interaction, button: discord.ui.Button
        ):
            user_id = interaction.user.id
            message = interaction.message
            shown = " ".join(
                [embed.image.url or "" for embed in message.embeds]
                + [file.filename for file in message.attachments]
            )
            if f"brew_{user_id}_" not in shown:
                return await interaction.response.send_message(
                    embed=notice(f"{NO_EMOTE} This is not your brew!", "bad"),
                    ephemeral=True,
                )
            active = await self.cog.economy.get_active_brew(user_id)
            if (
                not active
                or active.get("insured")
                or f"brew_{user_id}_{active['batch_id']}." not in shown
            ):
                return await interaction.response.send_message(
                    embed=notice(
                        f"{NO_EMOTE} This brew can no longer be insured.", "bad"
                    ),
                    ephemeral=True,
                )
            free = await self.free_for(user_id)
            roast = active["roast_type"]
            if not await self.cog.insure_brew(user_id, roast):
                return await interaction.response.send_message(
                    embed=notice(
                        f"{NO_EMOTE} You don't have enough Beans to insure this brew!",
                        "bad",
                    ),
                    ephemeral=True,
                )
            beans, _ = await self.cog.economy.get_balance(user_id)
            started = {
                "roast": roast,
                "time": active["end_time"] - active["start_time"],
                "insurance": "free" if free else "insured",
                "paid": ROAST_TYPES[roast]["cost"]
                + (0 if free else ROAST_TYPES[roast]["insurance_cost"]),
                "beans": beans,
                "background": BACKGROUND,
            }
            old = message.embeds[0] if message.embeds else None
            said = (old.description if old else message.content) or ""
            lines = [line for line in said.split("\n") if "nsur" not in line]
            await interaction.response.edit_message(
                **reframed(
                    await render(
                        draw_brewing,
                        started,
                        name=f"brew_{user_id}_{active['batch_id']}",
                    ),
                    (old and old.title) or f"{ROAST_TYPES[roast]['name']} brewing",
                    "\n".join(lines),
                ),
                content=None,
                view=buttons("brewing", "Use /sell when it is ready"),
            )

    @app_commands.command(
        name="brew", description="Brew a batch of coffee using your Beans"
    )
    @app_commands.choices(
        roast_type=[
            app_commands.Choice(name="Light Roast", value="light"),
            app_commands.Choice(name="Medium Roast", value="medium"),
            app_commands.Choice(name="Dark Roast", value="dark"),
            app_commands.Choice(name="Golden Roast", value="golden"),
        ]
    )
    @app_commands.checks.cooldown(rate=1, per=10.0)
    @app_commands.describe(
        roast_type="The roast to brew. /how shows what each one pays"
    )
    async def brew(
        self,
        interaction: discord.Interaction,
        roast_type: app_commands.Choice[str],
    ):
        if interaction.guild.id != MAIN_GUILD_ID:
            return await interaction.response.send_message(
                embed=notice(
                    f"{NO_EMOTE} You do not have permission to use this command.", "bad"
                ),
                ephemeral=True,
            )
        training = step_of(interaction.user.id) == BREW_STEP
        if not training and await locked(interaction, "brewing"):
            return
        user_id = interaction.user.id
        roast = roast_type.value

        active_brew = await self.economy.get_active_brew(user_id)
        if active_brew:
            current_time = time.time()
            if current_time < active_brew["end_time"]:
                return await interaction.response.send_message(
                    embed=notice(
                        f"{NO_EMOTE} You already have an active brew! You can </sell:1396588612790784071> it <t:{int(active_brew['end_time'])}:R>.",
                        "bad",
                    ),
                    ephemeral=True,
                )
            else:
                return await interaction.response.send_message(
                    embed=notice(
                        f"{NO_EMOTE} You have a brew ready to sell! Use </sell:1396588612790784071> first.",
                        "bad",
                    ),
                    ephemeral=True,
                )

        if roast == "golden":
            stats = await self.economy.get_brew_stats(user_id)
            total_brews = stats.get("total_brews", 0) if stats else 0
            if total_brews < UNLOCK_REQ:
                return await interaction.response.send_message(
                    embed=notice(
                        f"{NO_EMOTE} You need `{UNLOCK_REQ}` brews to unlock **Golden Roast**. You only have `{total_brews}`.",
                        "bad",
                    ),
                    ephemeral=True,
                )

        first = roast == "light" and step_of(user_id) == BREW_STEP
        cost = 0 if first else ROAST_TYPES[roast]["cost"]
        beans, tokens = await self.economy.get_balance(user_id)
        if beans < cost:
            return await interaction.response.send_message(
                embed=notice(
                    f"{NO_EMOTE} You need {BEAN_EMOTE} `{cost:,}` Beans for a **{ROAST_TYPES[roast]['name']}**. You only have `{beans:,}`.",
                    "bad",
                ),
                ephemeral=True,
            )

        await interaction.response.defer(thinking=True)

        new_beans, _ = await wallet.change(
            user_id,
            beans=-cost,
            reason="brew",
            what=f"started a **{ROAST_TYPES[roast]['name']}**",
        )

        current_time = time.time()
        brew_time = ROAST_TYPES[roast]["time"]

        active_effects = await self.economy.effect_manager.get_user_active_effects(
            user_id
        )
        if "half_brew_time" in active_effects:
            brew_time = brew_time // 2
        if first:
            brew_time = 0

        brew_data = {
            "roast_type": roast,
            "start_time": current_time,
            "end_time": current_time + brew_time,
            "batch_id": secrets.token_hex(4).upper(),
            "insured": first,
        }

        await self.economy.set_active_brew(user_id, brew_data)
        await self.economy.update_brew_stats_on_brew(user_id, roast)
        order = await update_quest(
            user_id, interaction.guild.id, {"brew_start": 1}, self.bot
        )

        guide = await self.economy.tutorial_manager.advance(user_id, "brew")

        if "sell_alarm" in active_effects:
            sync_sell_alarm(
                user_id,
                "set",
                {
                    "roast_type": roast,
                    "end_time": brew_data["end_time"],
                    "batch_id": brew_data["batch_id"],
                    "notified": False,
                },
                interaction.guild.id,
            )

        lines = []
        insurance = "safe"
        view = None
        if first:
            insurance = "first"
        elif roast != "golden" and ROAST_TYPES[roast]["insurance_cost"] > 0:
            insurance = "open"
            view = self.InsuranceView(self)
            await view.update_button_for_user(user_id, roast)
        if "half_brew_time" in active_effects and not first:
            lines.append(
                f"{EFFECT_EMOTE} Turbo Brewing Kit made this brew twice as fast."
            )

        ref_mapping = g_invites_member_data(interaction.guild.id, interaction.user.id)
        mapping = ref_mapping.get() or {}

        if (
            mapping
            and not mapping.get("brew_done", False)
            and mapping.get("is_new", False)
        ):
            log_entry, inviter = await self.economy.process_referral_milestone(
                interaction, "trainee", interaction.user
            )
            if log_entry:
                await self.economy.log_referral_milestone(log_entry)
                lines.append(
                    f"<:Information:855023058255478794> Your inviter {inviter.mention} earned <@&{TRAINEE_ROLE_ID}> too!"
                )

        title = f"{ROAST_TYPES[roast]['name']} brewing"
        if guide:
            title, step = hint(guide)
            lines.append(("\n" if lines else "") + step)

        started = {
            "roast": roast,
            "time": brew_time,
            "insurance": insurance,
            "paid": cost,
            "beans": new_beans,
            "background": BACKGROUND,
        }
        sent = {"view": view or buttons("brewing", "Use /sell when it is ready")}
        await interaction.followup.send(
            **framed(
                await render(
                    draw_brewing,
                    started,
                    name=f"brew_{user_id}_{brew_data['batch_id']}",
                ),
                title,
                *lines,
            ),
            **sent,
        )
        await report(interaction, order)

    @brew.error
    async def brew_error(self, interaction: discord.Interaction, error: Exception):
        try:
            await interaction.response.send_message(
                embed=notice(f"```{str(error)}```"), ephemeral=True
            )
        except Exception:
            await interaction.followup.send(
                embed=notice(f"```{str(error)}```"), ephemeral=True
            )

    async def settle(self, interaction, active_brew, item=""):
        """Sells a brew by the one set of rules, however it was sold, and gives the sale."""
        user_id = interaction.user.id
        roast_type = active_brew["roast_type"]
        payout_info = ROAST_TYPES[roast_type]
        base_payout = random.choices(
            payout_info["payout"], weights=payout_info["weights"]
        )[0]
        insured = active_brew.get("insured", False)
        saved_burn = False

        active_effects = await self.economy.effect_manager.get_user_active_effects(
            user_id
        )

        burnt_to_perfect = False
        if base_payout == 0:
            if "burnt_to_perfect" in active_effects:
                base_payout = max(payout_info["payout"])
                saved_burn = True
                burnt_to_perfect = True
            elif insured:
                base_payout = self.get_min_nonzero_reward(roast_type)
                saved_burn = True

        perfect_chance = PERFECT_BREW_CHANCE
        if "perfect_brew_boost" in active_effects:
            perfect_chance = PERFECT_BREW_BOOSTED_CHANCE

        perfect = random.random() < (perfect_chance / 100)

        if perfect or burnt_to_perfect:
            tokens = int(base_payout * PERFECT_BREW_MULTIPLIER)
        else:
            tokens = base_payout

        master_bonus = False
        if (
            base_payout != 0
            and interaction.guild.get_role(MASTER_ROLE_ID) in interaction.user.roles
        ):
            master_bonus = max(int(base_payout * REFERRAL_MASTER_BONUS), 1)
            tokens += master_bonus

        what = sold(
            payout_info["name"],
            tokens,
            perfect or burnt_to_perfect,
            saved_burn,
            master_bonus,
        ) + f" with **{item}**" * bool(item)
        if not tokens:
            record.log(user_id, ledger.SOURCES["brew"], what, "got nothing")
        new_tokens = await self.economy.add_tokens(
            user_id, tokens, reason="brew", what=what
        )
        order = await update_quest(
            user_id, interaction.guild.id, {"brew_sells": 1}, self.bot
        )

        await self.economy.update_brew_stats_on_sell(
            user_id, tokens, roast_type, perfect, insured, saved_burn
        )
        await self.economy.record_brew_history(
            user_id,
            {
                **active_brew,
                "sold_time": time.time(),
                "tokens_earned": tokens,
                "perfect": perfect,
                "insured": insured,
                "saved_burn": saved_burn,
            },
        )

        await self.economy.remove_active_brew(user_id)

        if sync_sell_alarm(user_id, "get"):
            sync_sell_alarm(user_id, "delete", guild_id=interaction.guild.id)

        return {
            "roast": roast_type,
            "tokens": tokens,
            "have": new_tokens,
            "order": order,
            "perfect": perfect,
            "revived": burnt_to_perfect,
            "insured": insured,
            "saved": saved_burn,
            "bonus": master_bonus,
            "inviter": await self.invitee_sold(interaction) if tokens else "",
        }

    async def invitee_sold(self, interaction):
        """Counts a sale toward the inviter's referral steps; gives the line to show."""
        ref_mapping = g_invites_member_data(interaction.guild.id, interaction.user.id)
        mapping = ref_mapping.get() or {}

        earned_rewards = ""
        if mapping and mapping.get("inviter") and mapping.get("is_new", False):
            if not mapping.get("brew_done", False):
                log_entry, inviter = await self.economy.process_referral_milestone(
                    interaction, "trainee", interaction.user
                )
                if log_entry:
                    earned_rewards = f"Your inviter {inviter.mention} earned <@&{TRAINEE_ROLE_ID}> too!"

            log_entry, inviter = await self.economy.process_referral_milestone(
                interaction, "bridge", interaction.user
            )
            if log_entry:
                await self.economy.log_referral_milestone(log_entry)
                earned_rewards = (
                    f"Your inviter {inviter.mention} earned <@&{BRIDGE_ROLE_ID}> too!"
                )

            master_log, inviter = await self.economy.process_referral_milestone(
                interaction, "sell", interaction.user
            )
            if master_log:
                await self.economy.log_referral_milestone(master_log)
                earned_rewards = (
                    f"Your inviter {inviter.mention} earned <@&{MASTER_ROLE_ID}> too!"
                )

        return earned_rewards

    @app_commands.command(name="sell", description="Sell your brewed coffee for Tokens")
    @app_commands.checks.cooldown(rate=1, per=10.0)
    async def sell(self, interaction: discord.Interaction):
        if interaction.guild.id != MAIN_GUILD_ID:
            return await interaction.response.send_message(
                embed=notice(
                    f"{NO_EMOTE} You do not have permission to use this command.", "bad"
                ),
                ephemeral=True,
            )
        user_id = interaction.user.id

        active_brew = await self.economy.get_active_brew(user_id)
        if not active_brew:
            return await interaction.response.send_message(
                embed=notice(
                    f"{NO_EMOTE} You don't have an active brew to sell.", "bad"
                ),
                ephemeral=True,
            )

        current_time = time.time()
        if current_time < active_brew["end_time"]:
            return await interaction.response.send_message(
                embed=notice(
                    f"{NO_EMOTE} Your brew isn't ready yet! You can sell it <t:{int(active_brew['end_time'])}:R>.",
                    "bad",
                ),
                ephemeral=True,
            )

        await interaction.response.defer(thinking=True)

        sale = await self.settle(interaction, active_brew)
        roast_type, tokens, new_tokens = sale["roast"], sale["tokens"], sale["have"]
        order, insured, saved_burn = sale["order"], sale["insured"], sale["saved"]
        perfect, burnt_to_perfect = sale["perfect"], sale["revived"]
        master_bonus = sale["bonus"]

        lines = []
        notes = []
        if tokens == 0:
            notes.append(("It burnt, so it paid nothing.", RED))
            if not insured:
                notes.append(("Insurance would have saved it.", MUTED))
        else:
            if burnt_to_perfect:
                notes.append(("Burnt, then revived as a perfect brew", GOLD))
            elif perfect:
                notes.append((f"Perfect brew, Tokens x{PERFECT_BREW_MULTIPLIER}", GOLD))
            if saved_burn and not burnt_to_perfect:
                notes.append(("Burnt, but insurance paid the minimum", GREEN))
            if master_bonus:
                notes.append((f"Master Barista bonus +{master_bonus}", GREEN))

        if tokens != 0:
            flavor_notes = {
                "light": [
                    "Bright and acidic with floral notes",
                    "Citrusy and tea-like with a crisp finish",
                    "Delicate and aromatic with hints of jasmine",
                    "Fruity and lively with a honey sweetness",
                ],
                "medium": [
                    "Balanced with caramel sweetness",
                    "Smooth and nutty with hints of cocoa",
                    "Well-rounded with brown sugar and spice tones",
                    "Rich and mellow with toffee notes",
                ],
                "dark": [
                    "Bold and smoky with chocolate undertones",
                    "Intense and full-bodied with molasses sweetness",
                    "Dark chocolate and roasted nut flavor",
                    "Earthy and strong with a slightly bitter finish",
                ],
                "golden": [
                    "Exotic and complex with fruity essence",
                    "Vibrant and layered with tropical fruit and spice",
                    "Smooth and buttery with floral aromatics",
                    "Sweet and lush with notes of mango and honey",
                ],
            }

            if len(notes) < 2:
                notes.append((random.choice(flavor_notes[roast_type]), MUTED))

            if sale["inviter"]:
                lines.append(f"<:Information:855023058255478794> {sale['inviter']}")

        guide = await self.economy.tutorial_manager.advance(user_id, "sell")
        title = f"{ROAST_TYPES[roast_type]['name']} {'sold' if tokens else 'burnt'}"
        if guide:
            title, step = hint(guide)
            lines.append(("\n" if lines else "") + step)
        sale = {
            "roast": roast_type,
            "tokens": tokens,
            "perfect": perfect or burnt_to_perfect,
            "notes": notes,
            "have": new_tokens,
            "background": BACKGROUND,
        }
        await interaction.followup.send(
            **framed(
                await render(draw_sold, sale, name="sold"),
                title,
                *lines,
                tone="good" if tokens else "bad",
            ),
            view=buttons("brewing", "Use /brew to start another"),
        )
        await report(interaction, order)

    @sell.error
    async def sell_error(self, interaction: discord.Interaction, error: Exception):
        try:
            await interaction.response.send_message(
                embed=notice(f"```{str(error)}```"), ephemeral=True
            )
        except Exception:
            await interaction.followup.send(
                embed=notice(f"```{str(error)}```"), ephemeral=True
            )


async def setup(bot):
    await bot.add_cog(Brewing(bot))
