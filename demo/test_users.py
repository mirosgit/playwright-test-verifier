from playwright.sync_api import expect


def test_create_user(page, app_url):
    page.goto(app_url)
    page.get_by_label("Name").fill("Ivan")
    save = page.get_by_role("button", name="Save", exact=True)
    save.click()
    heading = page.get_by_role("heading", name="Users")
    expect(heading).to_be_visible()
