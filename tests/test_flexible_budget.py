"""Contract tests for the top-level Flexible budget tools."""

import json
from unittest.mock import AsyncMock

import pytest

from monarch_mcp_server.server import mcp
from monarch_mcp_server.tools import flexible_budget as flex

MONTH = "2030-12-01"


def plan(amount=700):
    def rows(value):
        return [
            {
                "month": MONTH,
                "plannedCashFlowAmount": value,
                "actualAmount": 321,
                "remainingAmount": value - 321,
            }
        ]

    return {
        "budgetSystem": "fixed_and_flex",
        "budgetData": {
            "monthlyAmountsForFlexExpense": {
                "budgetVariability": "flexible",
                "monthlyAmounts": rows(amount),
            },
            "monthlyAmountsByCategory": [
                {"category": {"id": key}, "monthlyAmounts": rows(value)}
                for key, value in [
                    ("a", 420),
                    ("b", 260),
                    ("fixed", 200),
                    ("pay", 1000),
                ]
            ],
            "totalsByMonth": [
                {
                    "month": MONTH,
                    "totalIncome": {"plannedAmount": 1000},
                    "totalExpenses": {"plannedAmount": 200 + amount},
                    "totalFlexibleExpenses": {"plannedAmount": amount},
                }
            ],
        },
        "categoryGroups": [
            {
                "type": "expense",
                "groupLevelBudgetingEnabled": False,
                "categories": [
                    {"id": "a", "budgetVariability": "flexible"},
                    {"id": "b", "budgetVariability": "flexible"},
                    {"id": "fixed", "budgetVariability": "fixed"},
                ],
            },
            {
                "type": "income",
                "groupLevelBudgetingEnabled": False,
                "categories": [{"id": "pay", "budgetVariability": "flexible"}],
            },
        ],
        "savingsGoalMonthlyBudgetAmounts": [
            {
                "savingsGoal": {"archivedAt": None},
                "monthlyAmounts": [
                    {"month": MONTH, "totalPlannedAmount": 90, "plannedAmount": 85}
                ],
            },
            {"savingsGoal": {"archivedAt": "2025-01-01"}, "monthlyAmounts": []},
        ],
        "debtPaydownMonthlyBudgetAmounts": [
            {"monthlyAmounts": [{"month": MONTH, "plannedAmount": 30}]}
        ],
    }


def schedule(amount):
    rows = [
        {"month": f"{year}-{month:02}-01", "plannedCashFlowAmount": amount}
        for year in range(2031, 2041)
        for month in range(1, 13)
    ]
    return {"budgetData": {"monthlyAmountsForFlexExpense": {"monthlyAmounts": rows}}}


@pytest.fixture
def client(monkeypatch):
    mock = AsyncMock()
    mock.gql_call.return_value = plan()
    mock.update_flexible_budget.return_value = {
        "updateOrCreateFlexBudgetItem": {"budgetItem": {"budgetAmount": 680}}
    }
    monkeypatch.setattr(flex, "get_monarch_client", AsyncMock(return_value=mock))
    return mock


async def test_discovery():
    schemas = {t.name: t.inputSchema for t in await mcp.list_tools()}
    assert schemas["get_flexible_budget"]["required"] == ["month"]
    write = schemas["set_flexible_budget"]
    assert set(write["required"]) == {"month", "amount"}
    assert write["properties"]["apply_to_future"]["default"] is False
    assert "category_id" not in write["properties"]
    assert "category_id" in schemas["set_budget_amount"]["properties"]


async def test_read_parent_not_children_or_remaining(client):
    assert json.loads(await flex.get_flexible_budget(MONTH)) == {
        "month": MONTH,
        "planned": 700,
        "actual": 321,
        "remaining": 379,
        "unallocated": 20,
        "left_to_budget": -20,
    }
    assert client.gql_call.await_args.kwargs["variables"] == {"month": MONTH}
    client.gql_call.return_value["categoryGroups"][0][
        "groupLevelBudgetingEnabled"
    ] = True
    assert json.loads(await flex.get_flexible_budget(MONTH))["unallocated"] is None


async def test_default_is_one_month_with_readback(client):
    client.gql_call.side_effect = [plan(), plan(680)]
    result = json.loads(await flex.set_flexible_budget(MONTH, 680, expected_amount=700))
    assert result["success"] and result["changed"]
    assert result["previous"] == 700 and result["planned"] == 680
    assert result["left_to_budget"] == result["unallocated"] == 0
    client.update_flexible_budget.assert_awaited_once_with(
        start_date=MONTH, amount=680, apply_to_future=False
    )
    assert client.gql_call.await_count == 2
    client.set_budget_amount.assert_not_called()
    client.set_savings_goal_budget_amount.assert_not_called()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"month": "2030-12-02"},
        {"month": "2030-13-01"},
        {"month": "20301201"},
        {"month": ""},
        {"month": None},
        {"amount": -1},
        {"amount": 0.001},
        {"amount": float("nan")},
        {"amount": float("inf")},
        {"amount": True},
        {"amount": "680"},
        {"amount": 1_000_000_001},
        {"expected_amount": -1},
        {"apply_to_future": "false"},
        {"apply_to_future": 1},
    ],
)
async def test_invalid_inputs_do_not_call_monarch(client, kwargs):
    args = {"month": MONTH, "amount": 680, **kwargs}
    assert json.loads(await flex.set_flexible_budget(**args))["error"]
    client.gql_call.assert_not_called()
    client.update_flexible_budget.assert_not_called()


async def test_stale_and_repeat_are_safe(client):
    assert json.loads(await flex.set_flexible_budget(MONTH, 680, expected_amount=720))[
        "error"
    ]
    repeat = json.loads(await flex.set_flexible_budget(MONTH, 700))
    assert repeat["success"] and not repeat["changed"]
    client.update_flexible_budget.assert_not_called()


@pytest.mark.parametrize("problem", ["system", "month", "duplicate", "totals"])
async def test_unreliable_preflight_never_writes(client, problem):
    data = plan()
    budget = data["budgetData"]
    rows = budget["monthlyAmountsForFlexExpense"]["monthlyAmounts"]
    if problem == "system":
        data["budgetSystem"] = "category"
    elif problem == "month":
        rows[0]["month"] = "2030-11-01"
    elif problem == "duplicate":
        rows.extend(rows)
    else:
        budget["totalsByMonth"][0]["totalFlexibleExpenses"]["plannedAmount"] = 600
    client.gql_call.return_value = data
    assert json.loads(await flex.set_flexible_budget(MONTH, 680))["error"]
    client.update_flexible_budget.assert_not_called()


async def test_explicit_future_checks_schedule_before_and_after(client):
    client.gql_call.side_effect = [plan(), schedule(700), plan(680), schedule(680)]
    result = json.loads(
        await flex.set_flexible_budget(MONTH, 680, apply_to_future=True)
    )
    assert result["success"] and result["apply_to_future"]
    client.update_flexible_budget.assert_awaited_once_with(
        amount=680, start_date=MONTH, apply_to_future=True
    )
    assert client.gql_call.await_args.kwargs["variables"] == {
        "start": "2031-01-01",
        "end": "2040-12-01",
    }


@pytest.mark.parametrize("missing", [False, True])
async def test_decline_future_override_or_incomplete_schedule(client, missing):
    later = schedule(700)
    rows = later["budgetData"]["monthlyAmountsForFlexExpense"]["monthlyAmounts"]
    if missing:
        rows.pop()
    else:
        rows[15]["plannedCashFlowAmount"] = 750
    client.gql_call.side_effect = [plan(), later]
    assert json.loads(await flex.set_flexible_budget(MONTH, 680, apply_to_future=True))[
        "error"
    ]
    client.update_flexible_budget.assert_not_called()


@pytest.mark.parametrize("problem", ["readback", "response", "timeout", "future"])
async def test_unverified_write_not_retried_or_reported_as_success(client, problem):
    if problem == "response":
        client.update_flexible_budget.return_value = {"errors": ["private detail"]}
        client.gql_call.side_effect = [plan(), plan(680)]
    if problem == "timeout":
        client.update_flexible_budget.side_effect = TimeoutError("private detail")
    if problem == "future":
        client.gql_call.side_effect = [plan(), schedule(700), plan(680), schedule(700)]
    result = await flex.set_flexible_budget(
        MONTH, 680, apply_to_future=problem == "future"
    )
    assert not json.loads(result)["success"]
    assert "private detail" not in result
    client.update_flexible_budget.assert_awaited_once()


@pytest.mark.parametrize("target", [0, 679.93])
async def test_clear_and_cents(client, target):
    client.gql_call.side_effect = [plan(), plan(target)]
    client.update_flexible_budget.return_value = {
        "updateOrCreateFlexBudgetItem": {"budgetItem": {"budgetAmount": target}}
    }
    result = json.loads(await flex.set_flexible_budget(MONTH, target))
    assert result["success"] and result["planned"] == target
    client.update_flexible_budget.assert_awaited_once_with(
        amount=target, start_date=MONTH, apply_to_future=False
    )


async def test_mcp_dispatch_uses_single_month_default(client):
    await mcp.call_tool("set_flexible_budget", {"month": MONTH, "amount": 680})
    client.update_flexible_budget.assert_awaited_once_with(
        amount=680, start_date=MONTH, apply_to_future=False
    )
