import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))
import sync_pr_to_slack as sync


class SyncHelpersTest(unittest.TestCase):
    def setUp(self):
        self.columns = {key: f"Col_{key}" for key in sync.COLUMN_KEYS}
        self.status_options = {value: f"Opt_{value}" for value in sync.STATUS_VALUES}
        self.values = {
            "title": "Fix issue",
            "pr_number": "17",
            "repository": "owner/repo",
            "author": "octocat",
            "description": "Details",
            "state": "Open",
            "url": "https://github.com/owner/repo/pull/17",
            "created_at": "2026-01-02",
            "updated_at": "2026-01-03",
            "branch": "fix -> main",
            "reviewers": "reviewer (approved)",
            "changed_files": 3,
        }

    def test_fields_use_slack_lists_column_types(self):
        fields = sync._fields(self.values, self.columns, self.status_options)
        by_column = {field["column_id"]: field for field in fields}

        self.assertEqual(by_column[self.columns["state"]]["select"], ["Opt_Open"])
        self.assertEqual(by_column[self.columns["created_at"]]["date"], ["2026-01-02"])
        self.assertEqual(by_column[self.columns["changed_files"]]["number"], [3])
        self.assertEqual(
            by_column[self.columns["title"]]["rich_text"][0]["elements"][0]["elements"][0]["text"],
            "Fix issue",
        )

    def test_find_existing_item_matches_repository_and_pr_number(self):
        item = {
            "id": "Rec1",
            "fields": [
                {"column_id": self.columns["repository"], "text": "OWNER/repo"},
                {"column_id": self.columns["pr_number"], "text": "17"},
            ],
        }
        self.assertIs(
            sync._find_existing_item([item], self.columns, "owner/repo", 17), item
        )

    def test_find_existing_item_rejects_duplicate_rows(self):
        item = {
            "id": "Rec1",
            "fields": [
                {"column_id": self.columns["repository"], "text": "owner/repo"},
                {"column_id": self.columns["pr_number"], "text": "17"},
            ],
        }
        with self.assertRaisesRegex(RuntimeError, "Multiple Slack List rows"):
            sync._find_existing_item([item, dict(item, id="Rec2")], self.columns, "owner/repo", 17)

    def test_reviewer_summary_uses_latest_review_and_pending_requests(self):
        pull = {
            "requested_reviewers": [{"login": "waiting"}],
            "requested_teams": [{"slug": "backend"}],
        }
        reviews = [
            {"user": {"login": "reviewer"}, "state": "APPROVED", "submitted_at": "2026-01-02"},
            {"user": {"login": "reviewer"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-01-03"},
        ]
        self.assertEqual(
            sync._reviewer_summary(pull, reviews),
            "reviewer (changes requested), team:backend (requested), waiting (requested)",
        )

    def test_sync_creates_new_row_and_updates_existing_row(self):
        with patch.object(sync, "_get_reviews", return_value=[]), patch.object(
            sync, "_pull_values", return_value=self.values
        ), patch.object(sync, "_all_slack_items", return_value=[]), patch.object(
            sync, "_slack_call"
        ) as slack_call:
            sync._sync_pull_request(
                "gh-token", "slack-token", "List1", self.columns, self.status_options, "owner/repo", 17
            )
        self.assertEqual(slack_call.call_args.args[1], "slackLists.items.create")
        self.assertEqual(slack_call.call_args.args[2]["list_id"], "List1")

        existing = {
            "id": "Rec1",
            "fields": [
                {"column_id": self.columns["repository"], "text": "owner/repo"},
                {"column_id": self.columns["pr_number"], "text": "17"},
            ],
        }
        with patch.object(sync, "_get_reviews", return_value=[]), patch.object(
            sync, "_pull_values", return_value=self.values
        ), patch.object(sync, "_all_slack_items", return_value=[existing]), patch.object(
            sync, "_slack_call"
        ) as slack_call:
            sync._sync_pull_request(
                "gh-token", "slack-token", "List1", self.columns, self.status_options, "owner/repo", 17
            )
        self.assertEqual(slack_call.call_args.args[1], "slackLists.items.update")
        cells = slack_call.call_args.args[2]["cells"]
        self.assertEqual(len(cells), len(sync.COLUMN_KEYS))
        self.assertTrue(all(cell["row_id"] == "Rec1" for cell in cells))

    def test_column_and_status_configuration_validation(self):
        with self.assertRaisesRegex(RuntimeError, "missing column IDs"):
            sync._validate_columns("{}")
        duplicate_columns = {key: "same" for key in sync.COLUMN_KEYS}
        with self.assertRaisesRegex(RuntimeError, "distinct column ID"):
            sync._validate_columns(__import__("json").dumps(duplicate_columns))
        with self.assertRaisesRegex(RuntimeError, "Open, Draft, Merged, and Closed"):
            sync._validate_status_options("{}")


if __name__ == "__main__":
    unittest.main()
