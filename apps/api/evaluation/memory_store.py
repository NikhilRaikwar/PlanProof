"""Eval-only in-memory stand-in for the Mongo collections the workflow touches.

Production runs still use MongoDB. This store exists so CI can execute the
same VerificationWorkflow class without a database. It implements the filter
and update operations those call sites use, and nothing else.
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any


def _matches(document: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        if key == "$and":
            if not all(_matches(document, clause) for clause in expected):
                return False
            continue
        value = document.get(key)
        if isinstance(expected, dict):
            if "$gt" in expected and not (value is not None and value > expected["$gt"]):
                return False
            if "$in" in expected and value not in expected["$in"]:
                return False
            if "$regex" in expected:
                flags = re.IGNORECASE if "i" in str(expected.get("$options", "")) else 0
                if value is None or re.search(expected["$regex"], str(value), flags) is None:
                    return False
            if not any(operator in expected for operator in ("$gt", "$in", "$regex")):
                return False
        elif value != expected:
            return False
    return True


class _Descending:
    """Sort helper so descending order works for datetimes and strings, not only numbers."""

    def __init__(self, value: Any) -> None:
        self.value = value

    def __lt__(self, other: _Descending) -> bool:
        return self.value > other.value


def _sort_key(document: dict[str, Any], spec: list[tuple[str, int]]):
    key = []
    for field, direction in spec:
        value = document.get(field)
        if value is None:
            key.append((1, 0))
        elif direction >= 0:
            key.append((0, value))
        else:
            key.append((0, _Descending(value)))
    return key


class MemoryCursor:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self._documents = documents
        self._spec: list[tuple[str, int]] | None = None
        self._limit: int | None = None

    def sort(self, key: str | list[tuple[str, int]], direction: int = 1) -> MemoryCursor:
        if isinstance(key, list):
            self._spec = [(field, order) for field, order in key]
        else:
            self._spec = [(key, direction)]
        return self

    def limit(self, count: int) -> MemoryCursor:
        self._limit = count
        return self

    def _materialize(self) -> list[dict[str, Any]]:
        documents = list(self._documents)
        if self._spec:
            documents.sort(key=lambda item: _sort_key(item, self._spec or []))
        if self._limit is not None:
            documents = documents[: self._limit]
        return documents

    def __aiter__(self):
        async def iterate():
            for document in self._materialize():
                yield document

        return iterate()


class MemoryCollection:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    async def insert_one(self, document: dict[str, Any]) -> None:
        self.documents.append(deepcopy(document))

    async def insert_many(self, documents: list[dict[str, Any]]) -> None:
        for document in documents:
            await self.insert_one(document)

    async def find_one(
        self,
        query: dict[str, Any],
        projection: dict[str, Any] | None = None,
        sort: list[tuple[str, int]] | None = None,
    ) -> dict[str, Any] | None:
        cursor = self.find(query, projection)
        if sort:
            cursor.sort(sort)
        rows = cursor._materialize()
        return deepcopy(rows[0]) if rows else None

    def find(
        self, query: dict[str, Any], projection: dict[str, Any] | None = None
    ) -> MemoryCursor:
        del projection
        matched = [deepcopy(document) for document in self.documents if _matches(document, query)]
        return MemoryCursor(matched)

    async def update_one(
        self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> None:
        for document in self.documents:
            if _matches(document, query):
                if "$set" in update:
                    document.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for field, amount in update["$inc"].items():
                        document[field] = document.get(field, 0) + amount
                return
        if not upsert:
            return
        created: dict[str, Any] = {}
        if "$setOnInsert" in update:
            created.update(deepcopy(update["$setOnInsert"]))
        if "$set" in update:
            created.update(deepcopy(update["$set"]))
        self.documents.append(created)

    async def delete_one(self, query: dict[str, Any]) -> None:
        for index, document in enumerate(self.documents):
            if _matches(document, query):
                del self.documents[index]
                return

    async def delete_many(self, query: dict[str, Any]) -> None:
        self.documents = [document for document in self.documents if not _matches(document, query)]

    async def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for document in self.documents if _matches(document, query))


class MemoryDatabase:
    def __init__(self) -> None:
        self._collections: dict[str, MemoryCollection] = {}

    def __getattr__(self, name: str) -> MemoryCollection:
        if name.startswith("_"):
            raise AttributeError(name)
        return self._collections.setdefault(name, MemoryCollection())


class MemoryMongo:
    """Duck-typed MongoManager for RunRepository."""

    def __init__(self) -> None:
        self._database = MemoryDatabase()

    def database(self) -> MemoryDatabase:
        return self._database
