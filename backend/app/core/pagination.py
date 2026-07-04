from typing import Any


def page_out(items: list[Any], total: int | None = None) -> dict:
    return {"items": items, "count": len(items), "total": total if total is not None else len(items)}
