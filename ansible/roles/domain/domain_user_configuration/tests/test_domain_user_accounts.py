import importlib.util
import unittest
from pathlib import Path


PLUGIN_PATH = Path(__file__).parents[1] / "filter_plugins" / "domain_user_accounts.py"
SPEC = importlib.util.spec_from_file_location("domain_user_accounts", PLUGIN_PATH)
PLUGIN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PLUGIN)


def make_user(firstname="John", surname="Smith", **overrides):
    user = {
        "firstname": firstname,
        "surname": surname,
        "name": f"{firstname} {surname}",
        "path": "OU=Users,DC=example,DC=com",
        "state": "present",
        "enabled": True,
        "password": "test-only",
    }
    user.update(overrides)
    return user


class GenerateDomainUserAccountsTests(unittest.TestCase):
    def generate(self, users, existing_users=None, existing_containers=None):
        return PLUGIN.generate_domain_user_accounts(
            users,
            "example.com",
            existing_users or [],
            existing_containers or [],
        )

    def test_duplicate_names_use_stable_disambiguator_and_unique_cn(self):
        first = make_user(record_id="first")
        second = make_user(
            record_id="second",
            username_disambiguator="2",
        )

        generated = self.generate([first, second])
        by_record = {user["record_id"]: user for user in generated}

        self.assertEqual(by_record["first"]["sam_account_name"], "jsmith")
        self.assertEqual(by_record["second"]["sam_account_name"], "jsmith2")
        self.assertEqual(by_record["first"]["name"], "John Smith (jsmith)")
        self.assertEqual(by_record["second"]["name"], "John Smith (jsmith2)")
        self.assertEqual(by_record["first"]["display_name"], "John Smith")
        self.assertEqual(by_record["second"]["display_name"], "John Smith")

        reordered = self.generate([second, first])
        reordered_by_record = {user["record_id"]: user for user in reordered}
        self.assertEqual(
            {
                key: value["sam_account_name"]
                for key, value in reordered_by_record.items()
            },
            {"first": "jsmith", "second": "jsmith2"},
        )

    def test_duplicate_base_without_stable_disambiguator_fails(self):
        with self.assertRaisesRegex(
            PLUGIN.AnsibleFilterError,
            "username_disambiguator",
        ):
            self.generate([make_user(), make_user()])

    def test_existing_sam_and_cn_conflicts_get_safe_suffixes(self):
        existing = {
            "sAMAccountName": "jsmith",
            "userPrincipalName": "other@example.com",
            "givenName": "John",
            "sn": "Smith",
            "Name": "John Smith",
            "DistinguishedName": "CN=John Smith,OU=Users,DC=example,DC=com",
        }

        user = self.generate(
            [make_user()],
            existing_users=[existing],
            existing_containers=[{"objects": [existing]}],
        )[0]

        self.assertEqual(user["sam_account_name"], "jsmith2")
        self.assertEqual(user["upn"], "jsmith2@example.com")
        self.assertEqual(user["name"], "John Smith (jsmith2)")

    def test_existing_matching_upn_is_reused_on_rerun(self):
        existing = {
            "sAMAccountName": "jsmith",
            "userPrincipalName": "jsmith@example.com",
            "givenName": "John",
            "sn": "Smith",
            "Name": "John Smith",
            "DistinguishedName": "CN=John Smith,OU=Users,DC=example,DC=com",
        }

        user = self.generate(
            [make_user()],
            existing_users=[existing],
            existing_containers=[{"objects": [existing]}],
        )[0]

        self.assertEqual(user["sam_account_name"], "jsmith")
        self.assertEqual(user["identity"], "jsmith@example.com")
        self.assertEqual(user["name"], "John Smith")

    def test_duplicate_common_names_with_different_usernames_are_suffixed(self):
        users = self.generate(
            [
                make_user(name="Shared Name"),
                make_user(
                    firstname="Peter",
                    surname="Jones",
                    name="Shared Name",
                ),
            ]
        )

        self.assertEqual(
            {user["name"] for user in users},
            {"Shared Name (jsmith)", "Shared Name (pjones)"},
        )
        self.assertEqual({user["display_name"] for user in users}, {"John Smith", "Peter Jones"})

    def test_duplicate_explicit_upns_fail_before_account_changes(self):
        with self.assertRaisesRegex(PLUGIN.AnsibleFilterError, "Duplicate UPN"):
            self.generate(
                [
                    make_user(upn="shared@example.com"),
                    make_user(firstname="Jane", surname="Doe", upn="SHARED@example.com"),
                ]
            )

    def test_explicit_upn_for_different_existing_person_fails(self):
        existing = {
            "sAMAccountName": "other",
            "userPrincipalName": "john@example.com",
            "givenName": "Jane",
            "sn": "Doe",
        }

        with self.assertRaisesRegex(PLUGIN.AnsibleFilterError, "Unable to generate"):
            self.generate(
                [make_user(upn="john@example.com")],
                existing_users=[existing],
            )

    def test_long_sam_name_reserves_space_for_disambiguator(self):
        user = self.generate(
            [
                make_user(
                    surname="abcdefghijklmnopqrst",
                    username_disambiguator=2,
                )
            ]
        )[0]

        self.assertEqual(len(user["sam_account_name"]), 20)
        self.assertTrue(user["sam_account_name"].endswith("2"))

    def test_unicode_names_are_transliterated_for_sam_name(self):
        user = self.generate([make_user(firstname="José", surname="García")])[0]

        self.assertEqual(user["sam_account_name"], "jgarcia")
        self.assertEqual(user["display_name"], "José García")


if __name__ == "__main__":
    unittest.main()
