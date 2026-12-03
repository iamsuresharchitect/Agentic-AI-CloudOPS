"""Incident workflow state (DynamoDB), transcripts (S3) and per-resource rate limits."""
from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import Literal

import boto3
from botocore.exceptions import ClientError
from pydantic import BaseModel

Status = Literal["investigating", "awaiting_info", "awaiting_approval", "executing", "verifying", "done",
                 "yielded", "handed_over"]
TERMINAL = {"done", "yielded", "handed_over"}
_WAIT_FIELDS = ("wait_kind", "task_token")


class IncidentState(BaseModel):
    sys_id: str
    number: str = ""
    status: str = "investigating"
    execution_name: str = ""
    execution_arn: str | None = None
    attempts: int = 0
    yielded: bool = False
    last_result: dict | None = None
    proposal_id: str | None = None
    proposal_sys_id: str | None = None
    action_hash: str | None = None
    proposal: list[dict] | None = None
    questions: int = 0
    wait_kind: str | None = None
    task_token: str | None = None
    approver: str | None = None
    execution: list[dict] | None = None  # per-action results saved by the Execute step


class WaitRecord(BaseModel):
    kind: str
    task_token: str
    proposal_id: str | None = None
    proposal_sys_id: str | None = None
    action_hash: str | None = None


def _plain(v):
    """DynamoDB returns Decimals; convert back to int/float."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def _ddb(v):
    return json.loads(json.dumps(v), parse_float=Decimal)


class StateStore:
    def __init__(self, table: str, bucket: str, dynamodb=None, s3=None):
        self._t = (dynamodb or boto3.resource("dynamodb")).Table(table)
        self._s3 = s3 or boto3.client("s3")
        self._bucket = bucket

    @staticmethod
    def _key(sys_id: str) -> dict:
        return {"pk": f"inc#{sys_id}"}

    def start_if_absent(self, sys_id: str, number: str, execution_name: str) -> bool:
        try:
            self._t.put_item(Item={**self._key(sys_id), "sys_id": sys_id, "number": number,
                                   "status": "investigating", "execution_name": execution_name, "attempts": 0,
                                   "yielded": False, "created": int(time.time())},
                             ConditionExpression="attribute_not_exists(pk)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def get(self, sys_id: str) -> IncidentState | None:
        item = self._t.get_item(Key=self._key(sys_id), ConsistentRead=True).get("Item")
        if not item:
            return None
        return IncidentState.model_validate({k: _plain(v) for k, v in item.items() if k not in ("pk", "created")})

    def update(self, sys_id: str, **fields) -> None:
        if not fields:
            return
        names = {f"#{k}": k for k in fields}
        values = {f":{k}": _ddb(v) for k, v in fields.items()}
        self._t.update_item(Key=self._key(sys_id), UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                            ExpressionAttributeNames=names, ExpressionAttributeValues=values)

    def set_wait(self, sys_id: str, kind: str, task_token: str, proposal_id: str | None = None,
                 action_hash: str | None = None, proposal: list[dict] | None = None,
                 proposal_sys_id: str | None = None) -> None:
        fields = {"wait_kind": kind, "task_token": task_token}
        if kind == "approval":
            fields.update(proposal_id=proposal_id, action_hash=action_hash, proposal=proposal,
                          proposal_sys_id=proposal_sys_id, status="awaiting_approval")
        else:
            fields["status"] = "awaiting_info"
        self.update(sys_id, **fields)

    def take_wait(self, sys_id: str, kind: str, proposal_id: str | None = None,
                  action_hash: str | None = None) -> WaitRecord | None:
        cond = "wait_kind = :k"
        vals: dict = {":k": kind}
        if proposal_id is not None:
            cond += " AND proposal_id = :p"
            vals[":p"] = proposal_id
        if action_hash is not None:
            cond += " AND action_hash = :h"
            vals[":h"] = action_hash
        try:
            old = self._t.update_item(Key=self._key(sys_id), UpdateExpression="REMOVE wait_kind, task_token",
                                      ConditionExpression=cond, ExpressionAttributeValues=vals,
                                      ReturnValues="ALL_OLD")["Attributes"]
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return WaitRecord(kind=kind, task_token=old["task_token"], proposal_id=old.get("proposal_id"),
                          proposal_sys_id=old.get("proposal_sys_id"), action_hash=old.get("action_hash"))

    def mark_yielded(self, sys_id: str) -> None:
        self.update(sys_id, yielded=True)

    def finish(self, sys_id: str, status: str) -> None:
        self._t.update_item(Key=self._key(sys_id), UpdateExpression="SET #s = :s REMOVE wait_kind, task_token",
                            ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":s": status})

    def claim_execution(self, sys_id: str) -> bool:
        """awaiting_approval -> executing, exactly once per approval."""
        try:
            self._t.update_item(Key=self._key(sys_id), UpdateExpression="SET #s = :e",
                                ConditionExpression="#s = :a", ExpressionAttributeNames={"#s": "status"},
                                ExpressionAttributeValues={":e": "executing", ":a": "awaiting_approval"})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def delete(self, sys_id: str) -> None:
        self._t.delete_item(Key=self._key(sys_id))

    def put_transcript(self, sys_id: str, execution_name: str, transcript: dict) -> str:
        key = f"transcripts/{sys_id}/{execution_name}/{int(time.time() * 1000)}.json"
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=json.dumps(transcript, default=str).encode(),
                            ServerSideEncryption="AES256")
        return f"s3://{self._bucket}/{key}"

    def consume_rate(self, arn: str, day: str, limit: int) -> bool:
        try:
            self._t.update_item(Key={"pk": f"rate#{arn}#{day}"}, UpdateExpression="ADD n :one",
                                ConditionExpression="attribute_not_exists(n) OR n < :limit",
                                ExpressionAttributeValues={":one": 1, ":limit": limit})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
