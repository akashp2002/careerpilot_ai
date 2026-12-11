from app.core.pii import first_of, mask_contact_details, restore_contact_details


def test_masks_emails_and_phone_numbers_but_not_years_or_figures():
    text = (
        "Priya Sharma | priya.sharma+jobs@example.co.in | +91 90000 00000 | (555) 123-4567\n"
        "Software Engineer, Jan 2019 - 2021 2022. Handled 2,000,000 requests; pin 560001.\n"
        "Contact again: priya.sharma+jobs@example.co.in"
    )
    masked, mapping = mask_contact_details(text)

    assert "example.co.in" not in masked and "90000" not in masked and "123-4567" not in masked
    assert masked.count("[EMAIL_1]") == 2  # the same address gets the same placeholder
    assert "[PHONE_1]" in masked and "[PHONE_2]" in masked
    assert "2019 - 2021 2022" in masked and "2,000,000" in masked and "560001" in masked
    assert first_of("EMAIL", mapping) == "priya.sharma+jobs@example.co.in"
    assert first_of("PHONE", mapping) == "+91 90000 00000"


def test_restores_placeholders_anywhere_in_the_result():
    _, mapping = mask_contact_details("a@b.io 9876543210")
    parsed = {"basics": {"email": "[EMAIL_1]", "phone": "[PHONE_1]"}, "projects": [{"bullets": ["mail [EMAIL_1]"]}]}
    restored = restore_contact_details(parsed, mapping)
    assert restored == {"basics": {"email": "a@b.io", "phone": "9876543210"}, "projects": [{"bullets": ["mail a@b.io"]}]}
