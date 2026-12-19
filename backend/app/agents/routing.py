from app.agents.state import GraphState

# Changing any of these changes what should be searched, so the planner
# plans again; anything else (the salary, ranking remote jobs first, the
# user's thumbs up/down) only re-ranks the jobs found.
SOURCE_AFFECTING_FIELDS = {"role", "locations", "remote_ok", "seniority", "exclude", "must_have_skills",
                           "avoid_industries"}


# Jobs these skip aren't read at all, so skipping fewer has to search again;
# skipping more only hides jobs already found
SKIPPING_FIELDS = ("avoid_locations", "avoid_companies")


def route_after_hitl(state: GraphState) -> str:
    feedback = state.get("user_feedback") or {}

    if feedback.get("approved"):
        return "end"

    updated = feedback.get("updated_preferences", {})
    changed_source_fields = {
        field for field in SOURCE_AFFECTING_FIELDS
        if field in updated and updated[field] not in (None, "")
    }
    before = feedback.get("previous_preferences") or {}
    skips_fewer = any(set(before.get(field) or []) - set(updated[field] or [])
                      for field in SKIPPING_FIELDS if field in updated)
    if changed_source_fields or skips_fewer:
        return "planner"
    return "matching_ranking"
