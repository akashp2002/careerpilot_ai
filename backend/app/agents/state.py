"""
The search graph's state.

Nodes return only the fields they change. Lists that grow over a search
have reducers, so a node adds its entries instead of copying the whole list:

- search_log: each node appends its own entries
- seen_listing_keys: merged (a broadened round adds the listings it found)
- analyzed_jobs: a broadened round adds the jobs it analyzed

A new search starts these over: the node returns `replace([...])`, which the
reducers take as the new value instead of adding to the old one. (A marker
dict rather than a list subclass, so it survives being saved in a checkpoint
as a pending write.)
"""

from typing import Annotated, Optional, TypedDict

REPLACE = "__replace__"


def replace(values: list) -> dict:
    """An update that replaces a reduced list instead of adding to it."""
    return {REPLACE: list(values)}


def entries(update) -> list:
    """The items in an update, whether it adds or replaces."""
    if isinstance(update, dict) and REPLACE in update:
        return update[REPLACE]
    return list(update or [])


def append(current: list | None, update) -> list:
    if isinstance(update, dict) and REPLACE in update:
        return list(update[REPLACE])
    return [*(current or []), *(update or [])]


def merge_unique(current: list | None, update) -> list:
    if isinstance(update, dict) and REPLACE in update:
        return sorted(set(update[REPLACE]))
    return sorted(set(current or []) | set(update or []))


class GraphState(TypedDict, total=False):
    candidate_profile: dict
    preferences: dict
    plan: dict                    # the planner's current search plan
    search_round: int             # 0 for the first search, +1 per broadening
    seen_listing_keys: Annotated[list[str], merge_unique]  # listings found in earlier rounds
    search_log: Annotated[list[dict], append]  # plan / search / read / reflect / feedback steps, shown to the user
    next_step: str                # reflection's decision
    raw_listings: list[dict]      # this round's new listings
    pending_listings: list[dict]  # found but not read yet; a broadened round chooses from these too
    analyzed_jobs: Annotated[list[dict], append]
    ranked_jobs: list[dict]
    explanations: dict[str, str]  # unused since explanations are written on demand; kept for old checkpoints
    iteration: int                # +1 for each refinement after review
    user_feedback: Optional[dict]
