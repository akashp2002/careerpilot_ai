from app.agents.state import GraphState

# Changing any of these changes what should be searched, so the planner
# plans again; anything else (the salary, ranking remote jobs first, the
# user's thumbs up/down) only re-ranks the jobs found.
SOURCE_AFFECTING_FIELDS = {"role", "locations", "remote_ok", "seniority", "exclude", "must_have_skills",
                           "avoid_industries"}


def route_after_hitl(state: GraphState) -> str:
    feedback = state.get("user_feedback") or {}

    if feedback.get("approved"):
        return "end"

    updated = feedback.get("updated_preferences", {})
    changed_source_fields = {
        field for field in SOURCE_AFFECTING_FIELDS
        if field in updated and updated[field] not in (None, "")
    }
    if changed_source_fields:
        return "planner"
    return "matching_ranking"
