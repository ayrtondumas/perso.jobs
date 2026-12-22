import copy
import os
from typing import Any


class ConflictError(Exception):
    pass


class MemoryStore:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], dict[str, Any]] = {}

    def get_item(self, pk: str, sk: str) -> dict[str, Any] | None:
        item = self._items.get((pk, sk))
        return copy.deepcopy(item) if item is not None else None

    def put_item(self, item: dict[str, Any]) -> None:
        stored = copy.deepcopy(item)
        self._items[(stored["pk"], stored["sk"])] = stored

    def put_if_absent(self, item: dict[str, Any]) -> bool:
        key = (item["pk"], item["sk"])
        if key in self._items:
            return False
        self.put_item(item)
        return True

    def delete_item(self, pk: str, sk: str) -> None:
        self._items.pop((pk, sk), None)

    def query(
        self,
        pk: str,
        *,
        sk_begins: str | None = None,
        limit: int | None = None,
        start_key: dict[str, Any] | None = None,
        reverse: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        keys = [sk for (item_pk, sk) in self._items if item_pk == pk]
        keys.sort(reverse=reverse)
        if sk_begins:
            keys = [sk for sk in keys if sk.startswith(sk_begins)]
        if start_key:
            start_sk = start_key["sk"]
            if reverse:
                keys = [sk for sk in keys if sk < start_sk]
            else:
                keys = [sk for sk in keys if sk > start_sk]
        items = [copy.deepcopy(self._items[(pk, sk)]) for sk in keys]
        last_key = None
        if limit is not None and len(items) > limit:
            items = items[:limit]
            last_key = {"pk": pk, "sk": items[-1]["sk"]}
        return items, last_key

    def query_all(self, pk: str, *, sk_begins: str | None = None, reverse: bool = False) -> list[dict[str, Any]]:
        items, _ = self.query(pk, sk_begins=sk_begins, reverse=reverse)
        return items

    def transact_write(self, operations: list[dict[str, Any]]) -> None:
        snapshot = copy.deepcopy(self._items)
        try:
            for operation in operations:
                if "put" in operation:
                    item = operation["put"]
                    if operation.get("if_absent") and (item["pk"], item["sk"]) in self._items:
                        raise ConflictError("conditional put failed")
                    self.put_item(item)
                elif "delete" in operation:
                    key = operation["delete"]
                    self.delete_item(key["pk"], key["sk"])
                else:
                    raise ValueError("unknown transact operation")
        except Exception:
            self._items = snapshot
            raise


class DynamoStore:
    def __init__(self, table_name: str) -> None:
        import boto3
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "eu-north-1"
        self._table_name = table_name
        self._resource = boto3.resource("dynamodb", region_name=region)
        self._table = self._resource.Table(table_name)
        self._client = boto3.client("dynamodb", region_name=region)
        self._serializer = TypeSerializer()
        self._deserializer = TypeDeserializer()

    def get_item(self, pk: str, sk: str) -> dict[str, Any] | None:
        response = self._table.get_item(Key={"pk": pk, "sk": sk})
        item = response.get("Item")
        return _plain(item) if item else None

    def put_item(self, item: dict[str, Any]) -> None:
        self._table.put_item(Item=item)

    def put_if_absent(self, item: dict[str, Any]) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._table.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def delete_item(self, pk: str, sk: str) -> None:
        self._table.delete_item(Key={"pk": pk, "sk": sk})

    def query(
        self,
        pk: str,
        *,
        sk_begins: str | None = None,
        limit: int | None = None,
        start_key: dict[str, Any] | None = None,
        reverse: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        from boto3.dynamodb.conditions import Key

        condition = Key("pk").eq(pk)
        if sk_begins:
            condition = condition & Key("sk").begins_with(sk_begins)
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": condition,
            "ScanIndexForward": not reverse,
        }
        if limit is not None:
            kwargs["Limit"] = limit
        if start_key:
            kwargs["ExclusiveStartKey"] = start_key
        response = self._table.query(**kwargs)
        items = [_plain(item) for item in response.get("Items", [])]
        return items, response.get("LastEvaluatedKey")

    def query_all(self, pk: str, *, sk_begins: str | None = None, reverse: bool = False) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        start_key = None
        while True:
            page, start_key = self.query(pk, sk_begins=sk_begins, start_key=start_key, reverse=reverse)
            items.extend(page)
            if not start_key:
                return items

    def transact_write(self, operations: list[dict[str, Any]]) -> None:
        from botocore.exceptions import ClientError

        transact_items = []
        for operation in operations:
            if "put" in operation:
                put: dict[str, Any] = {
                    "TableName": self._table_name,
                    "Item": {key: self._serializer.serialize(value) for key, value in operation["put"].items()},
                }
                if operation.get("if_absent"):
                    put["ConditionExpression"] = "attribute_not_exists(pk)"
                transact_items.append({"Put": put})
            elif "delete" in operation:
                key = operation["delete"]
                transact_items.append(
                    {
                        "Delete": {
                            "TableName": self._table_name,
                            "Key": {
                                "pk": self._serializer.serialize(key["pk"]),
                                "sk": self._serializer.serialize(key["sk"]),
                            },
                        }
                    }
                )
            else:
                raise ValueError("unknown transact operation")
        try:
            self._client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"TransactionCanceledException", "ConditionalCheckFailedException"}:
                raise ConflictError("transaction cancelled") from exc
            raise


def _plain(value: Any) -> Any:
    from decimal import Decimal

    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    return value


_store: MemoryStore | DynamoStore | None = None


def get_store() -> MemoryStore | DynamoStore:
    global _store
    if _store is None:
        table_name = os.environ.get("TABLE_NAME")
        _store = DynamoStore(table_name) if table_name else MemoryStore()
    return _store


def set_store(store: MemoryStore | DynamoStore | None) -> None:
    global _store
    _store = store


def reset_store() -> MemoryStore:
    store = MemoryStore()
    set_store(store)
    return store
