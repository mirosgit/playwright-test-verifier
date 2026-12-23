from playwright.sync_api import expect


class UsersPage:
    def __init__(self, page, url):
        self.page, self.url = page, url

    def open(self):
        self.page.goto(self.url)
        return self

    def fill(self, name, email=""):
        self.page.get_by_label("Name").fill(name)
        if email:
            self.page.get_by_label("Email").fill(email)

    def save(self):
        self.page.get_by_role("button", name="Save", exact=True).click()

    def should_have_user(self, name):
        expect(self.page.get_by_role("listitem").filter(has_text=name)).to_be_visible()

    def names(self):
        self.page.get_by_role("listitem").first.wait_for()
        return self.page.get_by_role("listitem").all_inner_texts()
