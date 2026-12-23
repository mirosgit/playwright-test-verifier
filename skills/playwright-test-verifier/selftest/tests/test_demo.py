"""Good tests and tests with deliberate defects. Expected verdicts are in expected.json."""
import os
import uuid

import pytest
from playwright.sync_api import expect
from users_page import UsersPage


# --- good ---
def test_good_create_user(page, app_url):
    name = f"user-{uuid.uuid4().hex[:6]}"
    p = UsersPage(page, app_url).open()
    p.fill(name)
    p.save()
    expect(page.get_by_role("status")).to_have_text("Saved")
    p.should_have_user(name)


def test_good_list_plain_assert(page, app_url):
    p = UsersPage(page, app_url).open()
    assert p.names()[:2] == ["Anna", "Boris"]


def test_good_empty_name(page, app_url):
    UsersPage(page, app_url).open().save()
    expect(page.get_by_text("Name is required")).to_be_visible()


# --- with defects ---
def test_bad_no_check(page, app_url):
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    p.save()


def test_bad_checks_only_heading(page, app_url):
    """The heading is visible before saving too, so the save is never checked."""
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    p.save()
    expect(page.get_by_role("heading", name="Users")).to_be_visible()


def test_bad_swallowed(page, app_url):
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    p.save()
    try:
        expect(page.get_by_role("status")).to_have_text("Saved")
    except AssertionError:
        print("not saved")


def test_bad_expect_without_matcher(page, app_url):
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    p.save()
    expect(page.get_by_role("status"))


def test_bad_visible_not_called(page, app_url):
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    p.save()
    assert page.get_by_text("Saved").is_visible


def test_bad_server_error_unnoticed(page, app_url):
    """The message appears before the server answers: the test is green even if the server returned 500."""
    p = UsersPage(page, app_url).open()
    p.fill("Ivan")
    with page.expect_response("**/api/users"):
        page.get_by_role("button", name="Quick save").click()
    expect(page.get_by_role("status")).to_have_text("Saved")


def test_bad_email_unchecked(page, app_url):
    """The name is checked, the typed email is never checked."""
    name = f"user-{uuid.uuid4().hex[:6]}"
    p = UsersPage(page, app_url).open()
    p.fill(name, "a@example.com")
    p.save()
    p.should_have_user(name)


def test_bad_page_without_data(page, app_url):
    """Opens the list but does not notice that it is empty."""
    UsersPage(page, app_url).open()
    expect(page.get_by_role("heading", name="Users")).to_be_visible()


def test_bad_flaky(page, app_url):
    path = os.environ["TV_SELFTEST_COUNTER"]
    n = int(open(path).read() or 0) if os.path.exists(path) else 0
    open(path, "w").write(str(n + 1))
    UsersPage(page, app_url).open()
    expect(page.get_by_role("heading")).to_have_text("Users" if n % 3 != 1 else "Other", timeout=1000)


def test_bad_depends_1(page, app_url):
    p = UsersPage(page, app_url).open()
    p.fill("Shared")
    p.save()
    p.should_have_user("Shared")


def test_bad_depends_2(page, app_url):
    """Expects the user created by the previous test."""
    p = UsersPage(page, app_url).open()
    expect(page.get_by_text("Shared")).to_be_visible(timeout=1500)
    p.fill("Shared-2")
    p.save()
    p.should_have_user("Shared-2")


def test_bad_broken(page, app_url):
    UsersPage(page, app_url).open()
    expect(page.get_by_role("heading")).to_have_text("Customers", timeout=1000)


@pytest.mark.skip
def test_skipped(page):
    pass
