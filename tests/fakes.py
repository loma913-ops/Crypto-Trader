"""In-memory Firestore fake for deterministic unit and integration testing."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable

from firebase_admin import firestore


class FakeDocumentSnapshot:
    def __init__(self, ref: FakeDocumentReference, data: dict[str, Any] | None) -> None:
        self.reference = ref
        self.id = ref.id
        self.exists = data is not None
        self._data = deepcopy(data)

    def to_dict(self) -> dict[str, Any] | None:
        return deepcopy(self._data)


class FakeDocumentReference:
    def __init__(self, db: FakeFirestoreClient, path: str) -> None:
        self._db = db
        self.path = path
        self.id = path.rsplit("/", 1)[-1]

    def collection(self, name: str) -> FakeCollectionReference:
        return FakeCollectionReference(self._db, f"{self.path}/{name}")

    def get(self, transaction: FakeTransaction | None = None) -> FakeDocumentSnapshot:
        data = self._db._docs.get(self.path)
        return FakeDocumentSnapshot(self, data)

    def set(self, data: dict[str, Any]) -> None:
        self._db._docs[self.path] = self._db._materialize(data)

    def update(self, data: dict[str, Any]) -> None:
        if self.path not in self._db._docs:
            raise KeyError(f"Document {self.path} does not exist")
        existing = self._db._docs[self.path]
        existing.update(self._db._materialize(data))


class FakeQuery:
    def __init__(
        self,
        db: FakeFirestoreClient,
        col_path: str,
        order_field: str | None = None,
        descending: bool = False,
        limit_n: int | None = None,
    ) -> None:
        self._db = db
        self._col_path = col_path
        self._order_field = order_field
        self._descending = descending
        self._limit_n = limit_n

    def order_by(self, field_path: str, direction: str = "ASCENDING") -> FakeQuery:
        return FakeQuery(
            self._db,
            self._col_path,
            order_field=field_path,
            descending=(str(direction).upper() == "DESCENDING"),
            limit_n=self._limit_n,
        )

    def limit(self, count: int) -> FakeQuery:
        return FakeQuery(
            self._db,
            self._col_path,
            order_field=self._order_field,
            descending=self._descending,
            limit_n=count,
        )

    def stream(self) -> list[FakeDocumentSnapshot]:
        prefix = f"{self._col_path}/"
        snaps: list[FakeDocumentSnapshot] = []
        for path, data in self._db._docs.items():
            if not path.startswith(prefix):
                continue
            rest = path[len(prefix) :]
            if "/" in rest:
                continue
            snaps.append(FakeDocumentSnapshot(FakeDocumentReference(self._db, path), data))

        if self._order_field:
            snaps.sort(
                key=lambda s: (s.to_dict() or {}).get(self._order_field)
                or datetime.min.replace(tzinfo=timezone.utc),
                reverse=self._descending,
            )
        if self._limit_n is not None:
            snaps = snaps[: self._limit_n]
        return snaps


class FakeCollectionReference:
    def __init__(self, db: FakeFirestoreClient, path: str) -> None:
        self._db = db
        self.path = path

    def document(self, doc_id: str) -> FakeDocumentReference:
        return FakeDocumentReference(self._db, f"{self.path}/{doc_id}")

    def order_by(self, field_path: str, direction: str = "ASCENDING") -> FakeQuery:
        return FakeQuery(self._db, self.path).order_by(field_path, direction=direction)


class FakeTransaction:
    def __init__(self, db: FakeFirestoreClient) -> None:
        self._db = db
        self._ops: list[tuple[str, FakeDocumentReference, dict[str, Any]]] = []
        self._in_progress = False
        self._read_only = False
        self._max_attempts = 5
        self._id = "fake_tx"

    def _begin(self, retry_id: Any = None) -> None:
        self._in_progress = True
        self._ops.clear()

    def _commit(self) -> list[Any]:
        for kind, ref, data in self._ops:
            if kind == "set":
                ref.set(data)
            elif kind == "update":
                ref.update(data)
        self._in_progress = False
        return []

    def _rollback(self) -> None:
        self._ops.clear()
        self._in_progress = False

    def _clean_up(self) -> None:
        self._in_progress = False

    @property
    def in_progress(self) -> bool:
        return self._in_progress

    def set(self, ref: FakeDocumentReference, data: dict[str, Any]) -> None:
        self._ops.append(("set", ref, data))

    def update(self, ref: FakeDocumentReference, data: dict[str, Any]) -> None:
        self._ops.append(("update", ref, data))


class FakeFirestoreClient:
    """Minimal synchronous in-memory Firestore client supporting batched get_all and transactions."""

    def __init__(self, clock_fn: Callable[[], datetime] | None = None) -> None:
        self._docs: dict[str, dict[str, Any]] = {}
        self._clock_fn = clock_fn or (lambda: datetime.now(tz=timezone.utc))
        self._seq = 0

    def _materialize(self, obj: Any) -> Any:
        if obj is firestore.SERVER_TIMESTAMP:
            self._seq += 1
            return self._clock_fn()
        if isinstance(obj, dict):
            return {k: self._materialize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._materialize(v) for v in obj]
        return deepcopy(obj)

    def collection(self, name: str) -> FakeCollectionReference:
        return FakeCollectionReference(self, name)

    def get_all(self, refs: list[FakeDocumentReference]) -> list[FakeDocumentSnapshot]:
        return [ref.get() for ref in refs]

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)
