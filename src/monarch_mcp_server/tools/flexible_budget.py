"""Month-specific tools for Monarch's top-level Fixed + Flex allowance."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from gql import gql
from monarchmoney import MonarchMoney
from pydantic import Field, StrictBool

from monarch_mcp_server.app import mcp
from monarch_mcp_server.client import get_monarch_client
from monarch_mcp_server.helpers import json_success

Money = Annotated[
    float, Field(strict=True, ge=0, le=1_000_000_000, allow_inf_nan=False)
]

# Keep the category-only query independent. The parent is not a category
# group, nor is it the sum of its children when there is an allocation gap.
FLEX_QUERY = gql(
    """
    query MCPFlexibleBudget($month: Date!) {
      budgetSystem
      budgetData(startMonth: $month, endMonth: $month) {
        monthlyAmountsForFlexExpense {
          budgetVariability
          monthlyAmounts { month plannedCashFlowAmount actualAmount remainingAmount }
        }
        monthlyAmountsByCategory {
          category { id }
          monthlyAmounts { month plannedCashFlowAmount }
        }
        totalsByMonth {
          month
          totalIncome { plannedAmount }
          totalExpenses { plannedAmount }
          totalFlexibleExpenses { plannedAmount }
        }
      }
      categoryGroups {
        type
        groupLevelBudgetingEnabled
        categories { id budgetVariability }
      }
      savingsGoalMonthlyBudgetAmounts(startMonth: $month, endMonth: $month) {
        savingsGoal { archivedAt }
        monthlyAmounts { month totalPlannedAmount plannedAmount }
      }
      debtPaydownMonthlyBudgetAmounts(startMonth: $month, endMonth: $month) {
        monthlyAmounts { month plannedAmount }
      }
    }
"""
)

# Monarch's applyToFuture overwrites subsequent budgets. Check a rolling
# ten years for differing plans, without fetching ten years of category data.
SCHEDULE_QUERY = gql(
    """
    query MCPFlexSchedule($start: Date!, $end: Date!) {
      budgetData(startMonth: $start, endMonth: $end) {
        monthlyAmountsForFlexExpense {
          monthlyAmounts { month plannedCashFlowAmount }
        }
      }
    }
"""
)


def _valid_month(month: str) -> bool:
    try:
        value = date.fromisoformat(month)
        return value.isoformat() == month and value.day == 1
    except (ValueError, TypeError):
        return False


def _valid_amount(value: float) -> bool:
    return (
        type(value) in (int, float)
        and 0 <= value <= 1_000_000_000
        and Decimal(str(value)) * 100 % 1 == 0
    )


def _number(value: Any) -> Decimal:
    if type(value) not in (int, float) or not Decimal(str(value)).is_finite():
        raise ValueError("Missing or invalid budget figure")
    return Decimal(str(value))


def _row(rows: list[dict[str, Any]], month: str) -> dict[str, Any]:
    (row,) = [r for r in rows if r["month"] == month]
    return row


def _error(message: str) -> str:
    return json_success({"success": False, "error": True, "message": message})


def _unallocated(data: dict[str, Any], month: str, planned: Decimal) -> float | None:
    kinds = {}
    for group in data["categoryGroups"]:
        expense = group["type"] == "expense"
        if expense and group["groupLevelBudgetingEnabled"]:
            # Category rows alone cannot account for group-level plans.
            return None
        for cat in group["categories"]:
            if expense and not cat["budgetVariability"]:
                return None
            kinds[cat["id"]] = expense and cat["budgetVariability"] == "flexible"

    for entry in data["budgetData"]["monthlyAmountsByCategory"]:
        key = entry["category"]["id"]
        if key not in kinds:
            return None
        if kinds[key]:
            row = _row(entry["monthlyAmounts"], month)
            planned -= _number(row["plannedCashFlowAmount"])
    return float(planned)


async def _read(client: MonarchMoney, month: str) -> dict[str, Any]:
    data = await client.gql_call(
        operation="MCPFlexibleBudget",
        graphql_query=FLEX_QUERY,
        variables={"month": month},
    )
    budget = data["budgetData"]
    flex = budget["monthlyAmountsForFlexExpense"]
    if (
        data["budgetSystem"] != "fixed_and_flex"
        or flex["budgetVariability"] != "flexible"
    ):
        raise ValueError("Not a flexible budget")
    row = _row(flex["monthlyAmounts"], month)
    totals = _row(budget["totalsByMonth"], month)
    planned = _number(row["plannedCashFlowAmount"])
    if planned != _number(totals["totalFlexibleExpenses"]["plannedAmount"]):
        raise ValueError("Inconsistent Flexible totals")

    # Planned cash flow, not spending or rollover-adjusted remaining amounts.
    left = _number(totals["totalIncome"]["plannedAmount"]) - _number(
        totals["totalExpenses"]["plannedAmount"]
    )
    for goal in data["savingsGoalMonthlyBudgetAmounts"]:
        if not goal["savingsGoal"]["archivedAt"]:
            amount = _row(goal["monthlyAmounts"], month)
            total = amount["totalPlannedAmount"]
            left -= _number(amount["plannedAmount"] if total is None else total)
    for debt in data["debtPaydownMonthlyBudgetAmounts"]:
        left -= _number(_row(debt["monthlyAmounts"], month)["plannedAmount"])

    return {
        "month": month,
        "planned": float(planned),
        "actual": row["actualAmount"],
        "remaining": row["remainingAmount"],
        "unallocated": _unallocated(data, month, planned),
        "left_to_budget": float(left),
    }


async def _uniform_future(client: MonarchMoney, month: str, amount: float) -> bool:
    start = date.fromisoformat(month)
    months = []
    for offset in range(1, 121):
        years, index = divmod(start.month - 1 + offset, 12)
        months.append(date(start.year + years, index + 1, 1).isoformat())
    data = await client.gql_call(
        operation="MCPFlexSchedule",
        graphql_query=SCHEDULE_QUERY,
        variables={"start": months[0], "end": months[-1]},
    )
    rows = data["budgetData"]["monthlyAmountsForFlexExpense"]["monthlyAmounts"]
    return sorted(r["month"] for r in rows) == months and all(
        _number(r["plannedCashFlowAmount"]) == _number(amount) for r in rows
    )


@mcp.tool()
async def get_flexible_budget(month: str) -> str:
    """Read the top-level Flexible budget (not a category) for YYYY-MM-01.

    Includes planned, actual, remaining and calculated left_to_budget and
    unallocated (null if category allocations cannot be determined).
    """
    if not _valid_month(month):
        return _error("Specify a real first-of-month date as YYYY-MM-01.")
    try:
        return json_success(await _read(await get_monarch_client(), month))
    except Exception:
        return _error("Could not verify this month's Fixed + Flex budget.")


@mcp.tool()
async def set_flexible_budget(
    month: str,
    amount: Money,
    expected_amount: Money | None = None,
    apply_to_future: StrictBool = False,
) -> str:
    """Set the absolute top-level Flexible amount for YYYY-MM-01 only by default.

    Read get_flexible_budget first. expected_amount guards against stale plans.
    Amount is nonnegative (zero unsets), up to 1 billion and two decimal places.
    True for apply_to_future replaces ALL later plans; only the next 120 months
    are checked for overrides. Does not edit categories or goals.
    """
    if not _valid_month(month):
        return _error("Specify a real first-of-month date as YYYY-MM-01.")
    if not _valid_amount(amount) or (
        expected_amount is not None and not _valid_amount(expected_amount)
    ):
        return _error("Use an amount from 0 to 1 billion with at most two decimals.")
    if type(apply_to_future) is not bool:
        return _error("apply_to_future must be a boolean.")

    try:
        client = await get_monarch_client()
        previous = (await _read(client, month))["planned"]
        if expected_amount is not None and previous != expected_amount:
            return _error("Flexible budget changed. Read it again before updating.")
        if apply_to_future and not await _uniform_future(client, month, previous):
            return _error(
                "Future plans differ or are incomplete. Use single-month edits."
            )
        if previous == amount:
            return json_success(
                {"success": True, "changed": False, "month": month, "planned": previous}
            )
    except Exception:
        return _error(
            "Could not verify the existing Fixed + Flex plan. No write attempted."
        )

    try:
        result = await client.update_flexible_budget(
            amount=amount, start_date=month, apply_to_future=apply_to_future
        )
        current = await _read(client, month)
        payload = result["updateOrCreateFlexBudgetItem"]
        if (
            result.get("errors")
            or payload.get("errors")
            or _number(payload["budgetItem"]["budgetAmount"]) != _number(amount)
            or current["planned"] != amount
            or (apply_to_future and not await _uniform_future(client, month, amount))
        ):
            raise ValueError("Update not verified")
    except Exception:
        # A transport error may occur after a successful mutation. Never replay it
        # here or include the original exception/session details in the response.
        return _error(
            "Update unconfirmed. Read the budget before attempting another write."
        )
    return json_success(
        {
            "success": True,
            "changed": True,
            "previous": previous,
            "apply_to_future": apply_to_future,
            **current,
        }
    )
