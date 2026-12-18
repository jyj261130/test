# GitHub PR to Slack Lists

This repository contains a GitHub Actions workflow that keeps one Slack List row in sync with pull requests in this repository. It syncs PR title, number, repository, author, description, state, URL, dates, branches, reviewers, and changed-file count. PR review status is refreshed by review events and by a 15-minute reconciliation run.

## Slack List setup

Create a List and add these columns. Use text columns except where noted; the PR URL is stored as text.

| Column | Type |
| --- | --- |
| PR 제목 | Text (primary column) |
| PR 번호 | Text |
| 저장소 | Text |
| 작성자 | Text |
| PR 설명 | Text |
| 상태 | Single select: Open, Draft, Merged, Closed |
| PR URL | Text |
| 생성일 | Date |
| 마지막 업데이트 | Date |
| 브랜치 | Text |
| 리뷰어 | Text |
| 변경 파일 수 | Number |

Install a dedicated Slack app bot with `lists:read` and `lists:write`, then grant it access to the List. Do not use or repost a personal `xoxp` token.

## GitHub Actions configuration

In **Settings > Secrets and variables > Actions**, add:

- Secret `SLACK_BOT_TOKEN`: the dedicated bot token.
- Variable `SLACK_LIST_ID`: the Slack List ID.
- Variable `SLACK_COLUMN_IDS_JSON`: a JSON object mapping the keys below to the corresponding Slack column IDs.
- Variable `SLACK_STATUS_OPTION_IDS_JSON`: a JSON object mapping each status label to its select-option ID.

Example formats (replace every placeholder with the IDs from your List):

```json
{"title":"Col...","pr_number":"Col...","repository":"Col...","author":"Col...","description":"Col...","state":"Col...","url":"Col...","created_at":"Col...","updated_at":"Col...","branch":"Col...","reviewers":"Col...","changed_files":"Col..."}
```

```json
{"Open":"Opt...","Draft":"Opt...","Merged":"Opt...","Closed":"Opt..."}
```

The List column IDs and select-option IDs are available from the List schema returned by `slackLists.items.list` with `include_list: true`. Never put the bot token in a variable, commit it, or send it in chat.

## Security and behavior

The workflow reads GitHub event metadata and the GitHub API; it never checks out or executes pull request code. The `pull_request_target` job explicitly checks out the trusted default branch. Fork review events are reconciled on the scheduled run because GitHub does not expose repository secrets to those events. Until the Slack List and Actions settings above are configured, workflow runs will fail with a clear missing-setting or Slack API error.
