"""
Where a job is, and whether a job seeker in the app's market can take it.

The app searches one market (India). Company job boards list jobs worldwide,
and "Remote" often means "remote within the US", so:

- a job is open to the market if it's in an Indian city, says India, or is
  remote with no country attached ("Remote", "Remote - Anywhere", "Remote,
  APAC") rather than remote somewhere else ("Remote, United Kingdom")
- two postings are in the same place when they name the same city, however
  it's spelled (place_key)
- a city search matches the city's other spellings (Bangalore/Bengaluru,
  Gurgaon/Gurugram) and places within commuting distance are not assumed
"""

import re

# Spellings of the same place; the first is the name shown to the user
_CITY_GROUPS = [
    ["bangalore", "bengaluru"],
    ["gurgaon", "gurugram"],
    ["mumbai", "bombay", "navi mumbai", "thane"],
    ["delhi", "new delhi", "delhi ncr", "ncr"],
    ["noida", "greater noida"],
    ["chennai", "madras"],
    ["kolkata", "calcutta"],
    ["kochi", "cochin"],
    ["trivandrum", "thiruvananthapuram"],
    ["mysore", "mysuru"],
    ["hyderabad", "secunderabad"],
    ["pune"], ["ahmedabad"], ["jaipur"], ["coimbatore"], ["indore"], ["chandigarh"], ["nagpur"],
    ["vadodara", "baroda"], ["visakhapatnam", "vizag"], ["bhubaneswar"], ["lucknow"],
]
_ALIASES = {name: group for group in _CITY_GROUPS for name in group}

_MARKET = re.compile(r"(?<![a-z])(?:india|" + "|".join(sorted({re.escape(n) for g in _CITY_GROUPS for n in g}, key=len, reverse=True)) + r")(?![a-z])")
_CITY = re.compile(r"(?<![a-z])(?:" + "|".join(map(re.escape, _ALIASES)) + r")(?![a-z])")
_COUNTRY = re.compile(r"(?<![a-z])(?:india|ind|in)(?![a-z])|[^a-z]+")
# A remote job that names another country is remote within that country
_FOREIGN = re.compile(r"(?<![a-z])(?:" + "|".join([
    "united states", "usa", "us", "u\\.s\\.", "canada", "mexico", "brazil", "argentina", "colombia",
    "chile", "peru", "united kingdom", "uk", "england", "scotland", "ireland", "germany",
    "france", "spain", "portugal", "italy", "netherlands", "belgium", "switzerland", "austria", "poland", "czech",
    "hungary", "romania", "bulgaria", "greece", "croatia", "serbia", "ukraine", "sweden", "norway", "denmark",
    "finland", "estonia", "lithuania", "latvia", "israel", "turkey", "uae", "dubai", "saudi", "qatar", "egypt",
    "nigeria", "kenya", "south africa", "japan", "korea", "china", "hong kong", "taiwan", "singapore", "malaysia",
    "indonesia", "philippines", "vietnam", "thailand", "australia", "new zealand", "pakistan", "bangladesh", "sri lanka",
]) + r")(?![a-z])")
# Regions that leave India out, unless listed alongside Asia or "global"
_OTHER_REGIONS = re.compile(r"(?<![a-z])(?:europe|eu|emea|amer|americas?|latam|north america|south america|africa|middle east)(?![a-z])")
_ASIA_OR_GLOBAL = re.compile(r"worldwide|global|apac|asia")
_ANYWHERE = re.compile(r"anywhere|worldwide|global|apac|asia|international|any location|distributed")
_REMOTE = re.compile(r"remote|work from home|wfh|home[- ]based|distributed")
# Words that say how, not where, someone works
_NOT_A_PLACE = re.compile(r"remote|hybrid|on-?site|in-?office|full[- ]time|part[- ]time|home[- ]based|work from home|wfh|"
                          r"first|friendly|only|based|optional|team|[^a-z]+")


def is_remote_text(location: str) -> bool:
    return bool(_REMOTE.search((location or "").lower()))


def in_market(location: str) -> bool:
    """The location names India or an Indian city."""
    return bool(_MARKET.search((location or "").lower()))


def remote_open_to_market(location: str) -> bool:
    """A remote job that doesn't tie the worker to another country."""
    text = (location or "").lower()
    if in_market(text):
        return True
    if _FOREIGN.search(text):
        return False
    if _OTHER_REGIONS.search(text):
        return bool(_ASIA_OR_GLOBAL.search(text))
    if _ANYWHERE.search(text):
        return True
    return not _NOT_A_PLACE.sub(" ", text).strip()


def open_to_market(location: str, is_remote: bool = False, country: str | None = None) -> bool:
    if in_market(location) or (country or "").upper() == "IN":
        return True
    return (is_remote or is_remote_text(location)) and remote_open_to_market(location)


def place_key(location: str, is_remote: bool = False) -> str:
    """
    One name for where a job is, so two postings can be compared.

    "Bengaluru, India", "Bangalore, Karnataka" and "Agara, Bangalore" are all
    "bangalore"; a job in several cities names them all, in a fixed order.
    Without a known city it's "remote" (kept apart from a remote job tied to
    another country), or else the first place named ("Surat, Gujarat" is
    "surat"), or "" when there is none ("India").
    """
    text = (location or "").lower()
    cities = sorted({_ALIASES[name][0] for name in _CITY.findall(text)})
    if cities:
        return "+".join(cities)
    if is_remote or is_remote_text(text):
        return "remote" if remote_open_to_market(text) else "remote abroad"
    places = (" ".join(_COUNTRY.sub(" ", part).split()) for part in re.split(r"[,;(/|]", text))
    return next((place for place in places if place), "")


def location_matches(job_location: str, is_remote: bool, wanted: str) -> bool:
    """Whether a job fits one location the user asked for ("Pune", "Remote", "India")."""
    wanted = (wanted or "").strip().lower()
    job = (job_location or "").lower()
    if not wanted:
        return True
    if wanted in ("remote", "anywhere", "work from home", "wfh"):
        return (is_remote or is_remote_text(job)) and remote_open_to_market(job)
    if wanted == "india":
        return in_market(job)
    names = _ALIASES.get(wanted, [wanted])
    return any(re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", job) for name in names)
