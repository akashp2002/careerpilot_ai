from typing import Optional, TypedDict


class GraphState(TypedDict, total=False):
    candidate_profile: dict
    preferences: dict
    plan: dict                    # the planner's current search plan
    search_round: int             # 0 for the first search, +1 per broadening
    seen_listing_keys: list[str]  # listings found in earlier rounds
    search_log: list[dict]        # plan / search / reflect / feedback steps, shown to the user
    next_step: str                # reflection's decision
    raw_listings: list[dict]
    analyzed_jobs: list[dict]
    ranked_jobs: list[dict]
    explanations: dict[str, str]
    iteration: int
    user_feedback: Optional[dict]
