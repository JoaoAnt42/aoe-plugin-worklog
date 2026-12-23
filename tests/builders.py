def repo(name: str, project: str, *prs: dict, error: str | None = None) -> dict:
    return {"repo": name, "project": project, "error": error, "prs": list(prs)}
