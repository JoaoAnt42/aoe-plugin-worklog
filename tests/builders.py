import json

from worklog_terminal import model

DASH = "\u2013"


def own_pr(url: str, title: str = "My change", reason: str = "feedback not delivered: launch cap") -> dict:
    return {"url": url, "title": title, "reason": reason}


def repo(
    name: str,
    project: str,
    *prs: dict,
    error: str | None = None,
    mine: list[dict] | None = None,
    **settings: object,
) -> dict:
    entry = {"repo": name, "project": project, "error": error, "prs": list(prs), **settings}
    return entry if mine is None else {**entry, "mine": mine}


def listings_of(*repos: dict) -> list[model.Listing]:
    parsed = model.parse_to_review(json.dumps({"repos": list(repos)}))
    assert isinstance(parsed, list)
    return parsed


def overview_table(rows: list[str]) -> dict[str, dict[str, str]]:
    columns = rows[1].split()[1:]
    lines = (row[1:].split() for row in rows[2:-1])
    return {cells[0]: dict(zip(columns, cells[1:], strict=False)) for cells in lines if cells}


def column_values(rows: list[str], *columns: str) -> dict[str, tuple[str | None, ...]]:
    return {name: tuple(cells.get(column) for column in columns) for name, cells in overview_table(rows).items()}
