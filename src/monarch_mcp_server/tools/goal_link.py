"""Modern Monarch savings-goal transaction linking and account allocation."""

import math
from typing import Optional
from gql import gql
from gql.transport.exceptions import TransportQueryError
from monarch_mcp_server.app import mcp
from monarch_mcp_server.client import get_monarch_client
from monarch_mcp_server.helpers import json_error, json_success


def _id(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{name} must be a non-empty ID of at most 256 characters")
    return value.strip()


_LINK = gql(
    """
mutation Common_LinkTransactionToGoal($input: LinkTransactionToGoalInput!) {
 linkTransactionToGoal(input: $input) {
  goalEvent { id transaction { id savingsGoalEvent { id goal { id } } } }
  errors { message fieldErrors { field messages } }
 }
}
"""
)
_READ = gql(
    """
query GoalTransactionReadback($id: UUID!) {
 getTransaction(id: $id, redirectPosted: false) {
  id savingsGoalEvent { id goal { id } }
 }
}
"""
)


def _payload(result, name):
    payload = result.get(name)
    if not isinstance(payload, dict):
        raise ValueError(f"{name} returned no payload")
    if payload.get("errors"):
        raise ValueError(f"{name} failed: {payload['errors']}")
    return payload


async def _link_goal_transaction(client, transaction_id, goal_id, account_id=None):
    transaction_id = _id(transaction_id, "transaction_id")
    if goal_id is not None:
        goal_id = _id(goal_id, "goal_id")
    data = {"transactionId": transaction_id, "goalId": goal_id}
    if account_id is not None:
        data["accountId"] = _id(account_id, "account_id")
    result = await client.gql_call(
        operation="Common_LinkTransactionToGoal",
        variables={"input": data},
        graphql_query=_LINK,
    )
    payload = _payload(result, "linkTransactionToGoal")
    if goal_id is not None and not isinstance(payload.get("goalEvent"), dict):
        raise ValueError("linkTransactionToGoal returned no goal event")
    readback = await client.gql_call(
        operation="GoalTransactionReadback",
        variables={"id": transaction_id},
        graphql_query=_READ,
    )
    transaction = readback.get("getTransaction")
    if (
        not isinstance(transaction, dict)
        or str(transaction.get("id")) != transaction_id
    ):
        raise ValueError("Unable to verify transaction goal association")
    event = transaction.get("savingsGoalEvent")
    actual = (event.get("goal") or {}).get("id") if isinstance(event, dict) else None
    if (str(actual) if actual is not None else None) != goal_id:
        raise ValueError("Transaction goal read-back did not match requested goal")
    return {"mutation": result, "transaction": transaction, "verified": True}


@mcp.tool()
async def link_transaction_to_savings_goal(
    transaction_id: str, goal_id: str, account_id: Optional[str] = None
) -> str:
    """Link a transaction, including a split child, to a savings goal. For an expense, account_id can select the goal funding account. Expense linking records goal spending, not a budget-included manual withdrawal."""
    try:
        return json_success(
            await _link_goal_transaction(
                await get_monarch_client(), transaction_id, goal_id, account_id
            )
        )
    except Exception as exc:
        return json_error("link_transaction_to_savings_goal", exc)


@mcp.tool()
async def unlink_transaction_from_savings_goal(transaction_id: str) -> str:
    """Unlink a transaction, including a split child, from its savings goal."""
    try:
        return json_success(
            await _link_goal_transaction(
                await get_monarch_client(), transaction_id, None
            )
        )
    except Exception as exc:
        return json_error("unlink_transaction_from_savings_goal", exc)


_CREATE_ALLOCATION = gql(
    """
mutation CreateGoalAccountAllocation($input: CreateGoalAccountAllocationInput!) {
 createGoalAccountAllocation(input: $input) {
  goalAccountAllocation { id account { id } goal { id } amount useEntireAccountBalance }
  errors { message fieldErrors { field messages } }
 }
}
"""
)
_LEGACY_ALLOCATIONS = gql(
    """
query GoalSelectAccounts($goalId: ID!) {
 goalV2(id: $goalId) {
  id
  accountAllocations { account { id } }
 }
}
"""
)
_UPDATE_ALLOCATION = gql(
    """
mutation Common_UpdateGoalAccountAllocation($input: UpdateGoalAccountAllocationInput!) {
 updateGoalAccountAllocation(input: $input) {
  goalAccountAllocation { id account { id } goal { id } amount useEntireAccountBalance }
  errors { message fieldErrors { field messages } }
 }
}
"""
)
_DELETE_ALLOCATION = gql(
    """
mutation DeleteGoalAccountAllocation($input: DeleteGoalAccountAllocationInput!) {
 deleteGoalAccountAllocation(input: $input) {
  success errors { message fieldErrors { field messages } }
 }
}
"""
)


def _allocation_input(goal_id, account_id, amount, use_entire_account_balance):
    goal_id = _id(goal_id, "goal_id")
    account_id = _id(account_id, "account_id")
    if type(use_entire_account_balance) is not bool:
        raise ValueError("use_entire_account_balance must be a boolean")
    if amount is not None and (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or amount < 0
    ):
        raise ValueError("amount must be a finite non-negative number")
    if use_entire_account_balance and amount is not None:
        raise ValueError("amount must be omitted when using the entire account balance")
    if not use_entire_account_balance and amount is None:
        raise ValueError("amount is required unless using the entire account balance")
    return {
        "goalId": goal_id,
        "accountId": account_id,
        "useEntireAccountBalance": use_entire_account_balance,
        "amount": amount,
    }


async def _allocation_call(operation, key, query, data, *, client=None):
    if client is None:
        client = await get_monarch_client()
    result = await client.gql_call(
        operation=operation, variables={"input": data}, graphql_query=query
    )
    payload = _payload(result, key)
    if key == "deleteGoalAccountAllocation" and payload.get("success") is not True:
        raise ValueError("deleteGoalAccountAllocation did not confirm success")
    if key != "deleteGoalAccountAllocation" and not isinstance(
        payload.get("goalAccountAllocation"), dict
    ):
        raise ValueError(f"{key} returned no allocation")
    return json_success(result)


@mcp.tool()
async def create_goal_account_allocation(
    goal_id: str,
    account_id: str,
    amount: Optional[float] = None,
    use_entire_account_balance: bool = False,
) -> str:
    """Allocate an account balance to a savings goal; no money transfer."""
    try:
        data = _allocation_input(
            goal_id, account_id, amount, use_entire_account_balance
        )
        return await _allocation_call(
            "CreateGoalAccountAllocation",
            "createGoalAccountAllocation",
            _CREATE_ALLOCATION,
            data,
        )
    except Exception as exc:
        return json_error("create_goal_account_allocation", exc)


@mcp.tool()
async def update_goal_account_allocation(
    goal_id: str,
    account_id: str,
    amount: Optional[float] = None,
    use_entire_account_balance: bool = False,
) -> str:
    """Set an existing legacy GoalV2 allocation to an absolute amount.

    Current Savings Goals use dated events instead. To release part of an
    existing Savings Goal allocation, use withdraw_from_savings_goal.
    """
    try:
        data = _allocation_input(
            goal_id, account_id, amount, use_entire_account_balance
        )
        client = await get_monarch_client()
        unavailable = (
            "No legacy GoalV2 found for that ID. Current Savings Goals do not support "
            "absolute allocation updates; use withdraw_from_savings_goal for a dated release."
        )
        try:
            read = await client.gql_call(
                operation="GoalSelectAccounts",
                graphql_query=_LEGACY_ALLOCATIONS,
                variables={"goalId": data["goalId"]},
            )
        except TransportQueryError as exc:
            errors = exc.errors or []
            if errors and all(
                error.get("path") == ["goalV2"] and error.get("message") == "Not found"
                for error in errors
            ):
                raise ValueError(unavailable) from exc
            raise
        goal = read.get("goalV2")
        if not goal or goal.get("id") != data["goalId"]:
            raise ValueError(unavailable)
        if not any(
            (row.get("account") or {}).get("id") == data["accountId"]
            for row in goal.get("accountAllocations") or []
            if row
        ):
            raise ValueError("No existing legacy allocation for the specified account")
        return await _allocation_call(
            "Common_UpdateGoalAccountAllocation",
            "updateGoalAccountAllocation",
            _UPDATE_ALLOCATION,
            data,
            client=client,
        )
    except Exception as exc:
        return json_error("update_goal_account_allocation", exc)


@mcp.tool()
async def delete_goal_account_allocation(goal_id: str, account_id: str) -> str:
    """Remove an account allocation from a savings goal; no money transfer."""
    try:
        data = {
            "goalId": _id(goal_id, "goal_id"),
            "accountId": _id(account_id, "account_id"),
        }
        return await _allocation_call(
            "DeleteGoalAccountAllocation",
            "deleteGoalAccountAllocation",
            _DELETE_ALLOCATION,
            data,
        )
    except Exception as exc:
        return json_error("delete_goal_account_allocation", exc)
