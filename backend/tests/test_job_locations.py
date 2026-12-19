import pytest

from app.core.job_locations import location_matches, open_to_market, place_key, remote_open_to_market


@pytest.mark.parametrize("location, remote, country, expected", [
    ("Bengaluru, India", False, None, True),
    ("Gurugram", False, None, True),
    ("Remote - India", True, None, True),
    ("Remote", True, None, True),
    ("Remote - Anywhere", False, None, True),
    ("Remote, APAC", False, None, True),
    ("Remote, United Kingdom", True, None, False),
    ("San Francisco, CA", False, None, False),
    ("Remote (US)", True, None, False),
    ("Hybrid", False, None, False),
    ("Some Office", False, "IN", True),
    ("Indianapolis, IN", False, None, False),
    ("Poland (Distributed, Global)", True, None, False),
    ("Remote Global (US, EU)", True, None, False),
    ("Asia | South Korea", True, None, False),
    ("Remote, APAC (UK Remote)", True, None, False),
    ("Anywhere, EMEA, North America (AMER)", True, None, False),
    ("Europe, Middle East, Africa, Asia Pacific", True, None, True),
    ("Remote, Global", True, None, True),
    ("Remote - Bengaluru or US", True, None, True),
])
def test_open_to_market(location, remote, country, expected):
    assert open_to_market(location, remote, country) is expected


@pytest.mark.parametrize("job, remote, wanted, expected", [
    ("Bengaluru, Karnataka", False, "Bangalore", True),
    ("Bangalore", False, "bengaluru", True),
    ("Gurugram, Haryana", False, "Gurgaon", True),
    ("Pune, India", False, "Mumbai", False),
    ("Navi Mumbai", False, "Mumbai", True),
    ("Remote", True, "Remote", True),
    ("Remote, United States", True, "Remote", False),
    ("Bengaluru", False, "Remote", False),
    ("Hyderabad, India", False, "India", True),
    ("Remote, Worldwide", True, "India", False),
    ("Anywhere", False, "", True),
])
def test_location_matches(job, remote, wanted, expected):
    assert location_matches(job, remote, wanted) is expected


@pytest.mark.parametrize("location, remote, expected", [
    ("Bengaluru, India", False, "bangalore"),
    ("Bangalore, Karnataka", False, "bangalore"),
    ("Kenchanahalli, Bangalore", False, "bangalore"),
    ("IN-Bangalore-MSO", False, "bangalore"),
    ("Bangalore, India (Office - Bengaluru)", False, "bangalore"),
    ("Bangalore - Remote", True, "bangalore"),
    ("New Delhi, India", False, "delhi"),
    ("Gurugram, Haryana", False, "gurgaon"),
    ("Mumbai, India; Bengaluru, India", False, "bangalore+mumbai"),
    ("Bengaluru, Mumbai", False, "bangalore+mumbai"),
    ("Remote - India", False, "remote"),
    ("Remote, Global", True, "remote"),
    ("Worldwide", True, "remote"),
    ("Remote, United States", True, "remote abroad"),
    ("Surat, Gujarat", False, "surat"),
    ("Surat", False, "surat"),
    ("India", False, ""),
    ("", False, ""),
    (None, False, ""),
])
def test_place_key(location, remote, expected):
    assert place_key(location, remote) == expected


def test_remote_with_only_work_style_words_is_open():
    assert remote_open_to_market("Remote - Full-time")
    assert not remote_open_to_market("Remote - Germany")
