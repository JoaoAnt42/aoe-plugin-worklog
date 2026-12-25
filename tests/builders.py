import json

from worklog_terminal import model


def own_pr(url: str, title: str = "My change", reason: str = "feedback not delivered: launch cap") -> dict:
    return {"url": url, "title": title, "reason": reason}


def repo(name: str, project: str, *prs: dict, error: str | None = None, mine: list[dict] | None = None) -> dict:
    entry = {"repo": name, "project": project, "error": error, "prs": list(prs)}
    return entry if mine is None else {**entry, "mine": mine}


def listings_of(*repos: dict) -> list[model.Listing]:
    parsed = model.parse_to_review(json.dumps({"repos": list(repos)}))
    assert isinstance(parsed, list)
    return parsed
