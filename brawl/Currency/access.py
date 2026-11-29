"""Which staff roles may see, adjust and manage the economy."""

from brawl.Currency.helper import (
    COMMUNITY_LEAD,
    COMMUNITY_MANAGER,
    MODERATOR,
    SUPER_MODERATOR,
    TRIAL_STAFF,
)
from brawl.Utility.style import NO

VIEW, ADJUST, MANAGE = 1, 2, 3
TIERS = {
    TRIAL_STAFF: VIEW,
    MODERATOR: VIEW,
    SUPER_MODERATOR: ADJUST,
    COMMUNITY_MANAGER: MANAGE,
    COMMUNITY_LEAD: MANAGE,
}
# The lowest role of each tier, named when a member is turned away.
NEEDS = {VIEW: TRIAL_STAFF, ADJUST: SUPER_MODERATOR, MANAGE: COMMUNITY_MANAGER}


def tier(member):
    """The highest tier a member's roles give them; 0 for no staff role."""
    return max((TIERS.get(role.id, 0) for role in member.roles), default=0)


def denied(need):
    return f"{NO} You need <@&{NEEDS[need]}> or higher for this."


async def setup(bot):
    pass
