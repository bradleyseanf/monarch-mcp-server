"""Savings Goal tools backed by MMC's merged goal API."""

import math
from datetime import date as calendar_date
from typing import Optional
from gql import gql

from monarch_mcp_server.app import mcp
from monarch_mcp_server.client import get_monarch_client
from monarch_mcp_server.helpers import json_error, json_success


def _id(value: str, name: str = "goal_id") -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{name} must be a non-empty ID of at most 256 characters")
    return value.strip()


def _date(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)")
    try:
        parsed = calendar_date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)")
    return value


@mcp.tool()
async def get_savings_goals() -> str:
    """List household savings goals, including archived goals."""
    try:
        return json_success(await (await get_monarch_client()).get_savings_goals())
    except Exception as exc:
        return json_error("get_savings_goals", exc)


@mcp.tool()
async def get_savings_goal(goal_id: str) -> str:
    """Read a savings goal by ID, including progress and allocations."""
    try:
        return json_success(
            await (await get_monarch_client()).get_savings_goal(_id(goal_id))
        )
    except Exception as exc:
        return json_error("get_savings_goal", exc)


@mcp.tool()
async def get_goal_options() -> str:
    """Read Monarch's preset savings-goal templates."""
    try:
        return json_success(await (await get_monarch_client()).get_goal_options())
    except Exception as exc:
        return json_error("get_goal_options", exc)


@mcp.tool()
async def get_goal_accounts_allocation_summary() -> str:
    """Read account balances allocated and available for savings goals."""
    try:
        return json_success(
            await (await get_monarch_client()).get_goal_accounts_allocation_summary()
        )
    except Exception as exc:
        return json_error("get_goal_accounts_allocation_summary", exc)


@mcp.tool()
async def get_savings_goal_budget_amounts(
    goal_id: str, start_month: str, end_month: str
) -> str:
    """Read planned, actual, and remaining amounts for an inclusive month range."""
    try:
        goal_id = _id(goal_id)
        start_month = _date(start_month, "start_month")
        end_month = _date(end_month, "end_month")
        if start_month > end_month:
            raise ValueError("start_month must not be after end_month")
        client = await get_monarch_client()
        return json_success(
            await client.get_savings_goal_budget_amounts(
                goal_id=goal_id, start_month=start_month, end_month=end_month
            )
        )
    except Exception as exc:
        return json_error("get_savings_goal_budget_amounts", exc)


@mcp.tool()
async def get_savings_goal_events(
    goal_id: str,
    limit: int = 50,
    offset: int = 0,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> str:
    """Read paginated contribution and withdrawal history for a savings goal."""
    try:
        goal_id = _id(goal_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if start_date is not None:
            start_date = _date(start_date, "start_date")
        if end_date is not None:
            end_date = _date(end_date, "end_date")
        if start_date and end_date and start_date > end_date:
            raise ValueError("start_date must not be after end_date")
        client = await get_monarch_client()
        return json_success(
            await client.get_savings_goal_events(
                goal_id=goal_id,
                limit=limit,
                offset=offset,
                start_date=start_date,
                end_date=end_date,
            )
        )
    except Exception as exc:
        return json_error("get_savings_goal_events", exc)


@mcp.tool()
async def set_savings_goal_budget_amount(
    goal_id: str,
    month: str,
    amount: float,
    apply_to_future: bool = False,
    account_id: Optional[str] = None,
) -> str:
    """Set a nonnegative planned contribution, not a withdrawal. Defaults to this month only."""
    try:
        goal_id = _id(goal_id)
        month = _date(month, "month")
        if (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(amount)
            or amount < 0
        ):
            raise ValueError("amount must be a finite non-negative number")
        if type(apply_to_future) is not bool:
            raise ValueError("apply_to_future must be a boolean")
        if account_id is not None:
            account_id = _id(account_id, "account_id")
        client = await get_monarch_client()
        result = await client.set_savings_goal_budget_amount(
            goal_id=goal_id,
            month=month,
            amount=amount,
            apply_to_future=apply_to_future,
            account_id=account_id,
        )
        return json_success(result)
    except Exception as exc:
        return json_error("set_savings_goal_budget_amount", exc)


@mcp.tool()
async def archive_savings_goal(
    goal_id: str, confirm_withdraw_allocations: bool = False
) -> str:
    """Archive a goal, withdrawing allocations and removing future budgets.

    Requires confirm_withdraw_allocations=true. Unarchiving does not restore allocations.
    """
    try:
        goal_id = _id(goal_id)
        if confirm_withdraw_allocations is not True:
            raise ValueError(
                "confirm_withdraw_allocations=true is required; archiving withdraws allocations"
            )
        return json_success(
            await (await get_monarch_client()).archive_savings_goal(goal_id)
        )
    except Exception as exc:
        return json_error("archive_savings_goal", exc)


@mcp.tool()
async def unarchive_savings_goal(goal_id: str) -> str:
    """Unarchive a goal; previously withdrawn allocations are not restored."""
    try:
        return json_success(
            await (await get_monarch_client()).unarchive_savings_goal(_id(goal_id))
        )
    except Exception as exc:
        return json_error("unarchive_savings_goal", exc)


# Same operation and input used by Monarch's manual goal-to-account form.
_WITHDRAW = gql(
    """
mutation Common_WithdrawFromSavingsGoal($input: CreateSavingsGoalWithdrawalInput!) {
  createSavingsGoalWithdrawal(input: $input) {
    goalEvent { id goal { id } account { id } }
  }
}
"""
)


@mcp.tool()
async def withdraw_from_savings_goal(
    goal_id: str, account_id: str, amount: float, date: str, include_in_budget: bool
) -> str:
    """Release a positive amount from a savings goal's existing account allocation.

    Date is YYYY-MM-DD. Set include_in_budget=true to affect that month's budget
    actuals, not its planned Left to budget figure. This does not transfer money,
    edit a planned contribution, or create a bank transaction. Accounts assigned
    in full to a goal are ineligible. Check goal activity before retrying.
    """
    try:
        goal_id = _id(goal_id)
        account_id = _id(account_id, "account_id")
        date = _date(date, "date")
        if (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(amount)
            or amount < 0.01
        ):
            raise ValueError("amount must be finite and at least 0.01")
        if type(include_in_budget) is not bool:
            raise ValueError("include_in_budget must be a boolean")

        client = await get_monarch_client()
        goal = (await client.get_savings_goal(goal_id)).get("savingsGoal")
        if not goal or goal.get("id") != goal_id or goal.get("archivedAt"):
            raise ValueError("An active savings goal is required")

        # Match the browser's eligible goal-to-account choices and amount limits.
        allocations = [
            row
            for row in goal.get("allocationAmountsByAccount") or []
            if row and (row.get("account") or {}).get("id") == account_id
        ]
        if len(allocations) != 1:
            raise ValueError(
                "No unique savings goal allocation for the specified account"
            )
        allocation = allocations[0]
        if allocation["account"].get("linkedGoal"):
            raise ValueError(
                "Cannot manually withdraw from an account assigned in full to a goal"
            )
        if amount > min(
            allocation.get("totalAmount") or 0, goal.get("currentBalance") or 0
        ):
            raise ValueError(
                "amount exceeds the available savings in the goal or account allocation"
            )

        result = await client.gql_call(
            operation="Common_WithdrawFromSavingsGoal",
            variables={
                "input": {
                    "id": goal_id,
                    "accountId": account_id,
                    "amount": amount,
                    "date": date,
                    "includeInBudget": include_in_budget,
                }
            },
            graphql_query=_WITHDRAW,
        )
        event = (result.get("createSavingsGoalWithdrawal") or {}).get("goalEvent")
        if (
            not event
            or not event.get("id")
            or (event.get("goal") or {}).get("id") != goal_id
            or (event.get("account") or {}).get("id") != account_id
        ):
            raise ValueError(
                "Withdrawal not confirmed; check goal activity before retrying"
            )
        return json_success(result)
    except Exception as exc:
        return json_error("withdraw_from_savings_goal", exc)
