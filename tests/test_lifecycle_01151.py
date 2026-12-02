"""0.1.151: a unit that deploys several apps to one environment keeps every app's tag, so a PR released in the first
app's tag still counts as deployed after a second app goes to the same environment."""

import test_lifecycle_01100 as inv


class SeveralAppsOneEnv(inv.Inventory):
    def test_a_second_app_does_not_hide_the_first_apps_prod_deploy(self):
        self.foundry("unit", "new", "--id", "u1", "--title", "U1", "--repo", "o/app")
        self.record("pr.state", unit="u1", repo="o/app", number=5, state="MERGED", title="t5")
        self.record("pr.state", unit="u1", repo="o/app", number=7, state="OPEN", title="t7")  # keeps the stock non-empty
        self.record("pr.released", unit="u1", repo="o/app", number=5, tag="app-rel-3")
        self.record("deploy.done", unit="u1", app="app", env="development", tag="app-rel-3")
        self.record("deploy.done", unit="u1", app="app", env="production", tag="app-rel-3")
        self.record("deploy.done", unit="u1", app="other", env="production", tag="other-rel-3")
        stock = self.inventory()
        self.assertIn("o/app#7", stock)
        self.assertNotIn("o/app#5", stock)
        prod = self.snap()["units"]["u1"]["deployed"]["prod"]
        self.assertEqual((prod["tag"], prod["apps"]), ("other-rel-3", {"app": "app-rel-3", "other": "other-rel-3"}))



def load_tests(loader, tests, pattern):  # only this case, not the Inventory cases it inherits
    return loader.loadTestsFromNames(["test_a_second_app_does_not_hide_the_first_apps_prod_deploy"], SeveralAppsOneEnv)
