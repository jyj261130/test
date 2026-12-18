#!/usr/bin/env python3
"""Synchronize GitHub pull request metadata to one Slack List."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

COLUMN_KEYS = (
    "title",
    "pr_number",
    "repository",
    "author",
    "description",
    "state",
    "url",
    "created_at",
    "updated_at",
    "branch",
    "reviewers",
    "changed_files",
)
DATE_COLUMNS = {"created_at", "updated_at"}
NUMBER_COLUMNS = {"changed_files"}
STATUS_VALUES = {"Open", "Draft", "Merged", "Closed"}


def _request_json(url: str, token: str, payload: dict[str, Any], service: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "github-pr-slack-list-sync",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{service} returned HTTP {error.code}: {detail}") from error
    if not isinstance(result, dict):
        raise RuntimeError(f"{service} returned an invalid JSON response")
    return result


def _github_get(token: str, path: str, params: dict[str, str] | None = None) -> Any:
    query = urllib.parse.urlencode(params or {})
    url = f"https://api.github.com{path}"
    if query:
        url = f"{url}?{query}"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "github-pr-slack-list-sync",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API returned HTTP {error.code}: {detail}") from error


def _slack_call(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = _request_json(f"https://slack.com/api/{method}", token, payload, method)
    if response.get("ok") is not True:
        raise RuntimeError(f"{method} failed: {response.get('error', 'unknown_error')}")
    return response


def _all_slack_items(token: str, list_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = ""
    while True:
        payload: dict[str, Any] = {"list_id": list_id, "limit": 500, "include_list": False}
        if cursor:
            payload["cursor"] = cursor
        response = _slack_call(token, "slackLists.items.list", payload)
        items.extend(response.get("items", []))
        metadata = response.get("response_metadata", {})
        cursor = metadata.get("next_cursor") or response.get("next_cursor") or ""
        if not cursor:
            return items


def _plain_text(field: dict[str, Any]) -> str:
    if isinstance(field.get("text"), str):
        return field["text"]
    parts: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("type") == "text" and isinstance(value.get("text"), str):
                parts.append(value["text"])
            else:
                for child in value.values():
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(field.get("rich_text", []))
    if parts:
        return "".join(parts)
    value = field.get("value", "")
    return str(value) if value is not None else ""


def _text_field(column_id: str, value: str) -> dict[str, Any]:
    block = {
        "type": "rich_text",
        "block_id": uuid.uuid4().hex[:8],
        "elements": [
            {
                "type": "rich_text_section",
                "elements": [{"type": "text", "text": value or "No description"}],
            }
        ],
    }
    return {"column_id": column_id, "rich_text": [block]}


def _fields(
    values: dict[str, Any], columns: dict[str, str], status_options: dict[str, str]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for key in COLUMN_KEYS:
        value = values[key]
        if key == "state":
            field = {"column_id": columns[key], "select": [status_options[value]]}
        elif key in DATE_COLUMNS:
            field = {"column_id": columns[key], "date": [str(value)[:10]]}
        elif key in NUMBER_COLUMNS:
            field = {"column_id": columns[key], "number": [int(value)]}
        else:
            field = _text_field(columns[key], str(value))
        result.append(field)
    return result


def _get_reviews(github_token: str, repository: str, number: int) -> list[dict[str, Any]]:
    encoded_repository = urllib.parse.quote(repository, safe="/")
    path = f"/repos/{encoded_repository}/pulls/{number}/reviews"
    reviews: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = _github_get(github_token, path, {"per_page": "100", "page": str(page)})
        if not isinstance(batch, list):
            raise RuntimeError("GitHub returned an invalid pull request reviews response")
        reviews.extend(batch)
        if len(batch) < 100:
            return reviews
        page += 1


def _reviewer_summary(pull: dict[str, Any], reviews: list[dict[str, Any]]) -> str:
    requested: set[str] = {
        reviewer["login"]
        for reviewer in pull.get("requested_reviewers", []) or []
        if isinstance(reviewer, dict) and reviewer.get("login")
    }
    requested.update(
        f"team:{team['slug']}"
        for team in pull.get("requested_teams", []) or []
        if isinstance(team, dict) and team.get("slug")
    )
    latest: dict[str, tuple[str, str]] = {}
    for review in reviews:
        user = review.get("user") or {}
        login = user.get("login")
        if not login:
            continue
        submitted = review.get("submitted_at") or ""
        state = (review.get("state") or "commented").replace("_", " ").lower()
        if login not in latest or submitted >= latest[login][0]:
            latest[login] = (submitted, state)
    entries = {f"{login} (requested)" for login in requested if login not in latest}
    entries.update(f"{login} ({state})" for login, (_, state) in latest.items())
    return ", ".join(sorted(entries, key=str.casefold)) or "None"


def _pull_values(
    github_token: str,
    repository: str,
    number: int,
    reviews: list[dict[str, Any]],
) -> dict[str, Any]:
    encoded_repository = urllib.parse.quote(repository, safe="/")
    pull = _github_get(github_token, f"/repos/{encoded_repository}/pulls/{number}")
    if not isinstance(pull, dict):
        raise RuntimeError("GitHub returned an invalid pull request response")
    if pull.get("merged"):
        state = "Merged"
    elif pull.get("state") == "closed":
        state = "Closed"
    elif pull.get("draft"):
        state = "Draft"
    else:
        state = "Open"
    head = (pull.get("head") or {}).get("ref", "")
    base = (pull.get("base") or {}).get("ref", "")
    author = (pull.get("user") or {}).get("login", "Unknown")
    return {
        "title": pull.get("title") or "(untitled)",
        "pr_number": str(number),
        "repository": repository,
        "author": author,
        "description": pull.get("body") or "No description",
        "state": state,
        "url": pull.get("html_url") or "",
        "created_at": pull.get("created_at", "")[:10],
        "updated_at": pull.get("updated_at", "")[:10],
        "branch": f"{head} -> {base}",
        "reviewers": _reviewer_summary(pull, reviews),
        "changed_files": int(pull.get("changed_files") or 0),
    }


def _find_existing_item(
    items: list[dict[str, Any]], columns: dict[str, str], repository: str, number: int
) -> dict[str, Any] | None:
    matches = []
    for item in items:
        fields = {field.get("column_id"): field for field in item.get("fields", [])}
        if (
            _plain_text(fields.get(columns["repository"], {})).casefold() == repository.casefold()
            and _plain_text(fields.get(columns["pr_number"], {})) == str(number)
        ):
            matches.append(item)
    if len(matches) > 1:
        raise RuntimeError(f"Multiple Slack List rows exist for {repository}#{number}")
    return matches[0] if matches else None


def _sync_pull_request(
    github_token: str,
    slack_token: str,
    list_id: str,
    columns: dict[str, str],
    status_options: dict[str, str],
    repository: str,
    number: int,
) -> None:
    reviews = _get_reviews(github_token, repository, number)
    values = _pull_values(github_token, repository, number, reviews)
    fields = _fields(values, columns, status_options)
    existing = _find_existing_item(_all_slack_items(slack_token, list_id), columns, repository, number)
    if existing:
        cells = [{"row_id": existing["id"], **field} for field in fields]
        _slack_call(slack_token, "slackLists.items.update", {"list_id": list_id, "cells": cells})
        print(f"Updated Slack List row for {repository}#{number}")
    else:
        _slack_call(
            slack_token,
            "slackLists.items.create",
            {"list_id": list_id, "initial_fields": fields},
        )
        print(f"Created Slack List row for {repository}#{number}")


def _required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"Required GitHub Actions setting is missing: {name}")
    return value


def _validate_columns(raw: str) -> dict[str, str]:
    columns = json.loads(raw)
    if not isinstance(columns, dict):
        raise RuntimeError("SLACK_COLUMN_IDS_JSON must be a JSON object")
    missing = [key for key in COLUMN_KEYS if not isinstance(columns.get(key), str) or not columns[key]]
    if missing:
        raise RuntimeError(f"SLACK_COLUMN_IDS_JSON is missing column IDs for: {', '.join(missing)}")
    if len({columns[key] for key in COLUMN_KEYS}) != len(COLUMN_KEYS):
        raise RuntimeError("Each Slack List field must have a distinct column ID")
    return columns


def _validate_status_options(raw: str) -> dict[str, str]:
    options = json.loads(raw)
    if not isinstance(options, dict) or any(not isinstance(options.get(value), str) for value in STATUS_VALUES):
        raise RuntimeError("SLACK_STATUS_OPTION_IDS_JSON must map Open, Draft, Merged, and Closed to option IDs")
    return options


def main() -> None:
    slack_token = _required_env("SLACK_BOT_TOKEN")
    github_token = _required_env("GITHUB_TOKEN")
    list_id = _required_env("SLACK_LIST_ID")
    columns = _validate_columns(_required_env("SLACK_COLUMN_IDS_JSON"))
    status_options = _validate_status_options(_required_env("SLACK_STATUS_OPTION_IDS_JSON"))
    with open(_required_env("GITHUB_EVENT_PATH"), encoding="utf-8") as event_file:
        event = json.load(event_file)
    repository = event["repository"]["full_name"]
    pull = event.get("pull_request")
    if pull:
        numbers = [int(pull["number"])]
    else:
        encoded_repository = urllib.parse.quote(repository, safe="/")
        numbers = []
        page = 1
        while True:
            batch = _github_get(
                github_token,
                f"/repos/{encoded_repository}/pulls",
                {"state": "open", "per_page": "100", "page": str(page)},
            )
            if not isinstance(batch, list):
                raise RuntimeError("GitHub returned an invalid pull requests response")
            numbers.extend(int(item["number"]) for item in batch)
            if len(batch) < 100:
                break
            page += 1
    for number in numbers:
        _sync_pull_request(
            github_token, slack_token, list_id, columns, status_options, repository, number
        )


if __name__ == "__main__":
    main()
