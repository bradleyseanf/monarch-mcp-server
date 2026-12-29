"""Savings Goal MCP wrappers; every write is mocked."""

import json
from graphql import print_ast
import pytest
from monarch_mcp_server.app import mcp
from monarch_mcp_server.tools.goals import (
    get_savings_goals,
    get_savings_goal,
    get_goal_options,
    get_goal_accounts_allocation_summary,
    get_savings_goal_budget_amounts,
    get_savings_goal_events,
    set_savings_goal_budget_amount,
    archive_savings_goal,
    unarchive_savings_goal,
    withdraw_from_savings_goal,
)


async def test_registration():
    names = {tool.name for tool in await mcp.list_tools()}
    assert {
        "get_savings_goals",
        "get_savings_goal",
        "get_goal_options",
        "get_goal_accounts_allocation_summary",
        "get_savings_goal_budget_amounts",
        "get_savings_goal_events",
        "set_savings_goal_budget_amount",
        "archive_savings_goal",
        "unarchive_savings_goal",
        "withdraw_from_savings_goal",
    } <= names


@pytest.mark.parametrize(
    "func,method,args",
    [
        (get_savings_goals, "get_savings_goals", ()),
        (get_savings_goal, "get_savings_goal", ("goal-1",)),
        (get_goal_options, "get_goal_options", ()),
        (
            get_goal_accounts_allocation_summary,
            "get_goal_accounts_allocation_summary",
            (),
        ),
        (
            get_savings_goal_budget_amounts,
            "get_savings_goal_budget_amounts",
            ("goal-1", "2032-10-01", "2032-11-01"),
        ),
        (get_savings_goal_events, "get_savings_goal_events", ("goal-1",)),
    ],
)
async def test_reads(func, method, args, mock_monarch_client):
    getattr(mock_monarch_client, method).return_value = {"sample": method}
    assert json.loads(await func(*args)) == {"sample": method}
    getattr(mock_monarch_client, method).assert_awaited_once()


@pytest.mark.parametrize(
    "func,args,method",
    [
        (get_savings_goal, (" ",), "get_savings_goal"),
        (
            get_savings_goal_budget_amounts,
            ("goal-1", "2032-11-01", "2032-10-01"),
            "get_savings_goal_budget_amounts",
        ),
        (
            get_savings_goal_budget_amounts,
            ("goal-1", "not-date", "2032-10-01"),
            "get_savings_goal_budget_amounts",
        ),
        (get_savings_goal_events, ("goal-1", 101), "get_savings_goal_events"),
        (get_savings_goal_events, ("goal-1", True), "get_savings_goal_events"),
    ],
)
async def test_invalid_reads_do_not_call_client(
    func, args, method, mock_monarch_client
):
    assert json.loads(await func(*args))["error"] is True
    getattr(mock_monarch_client, method).assert_not_awaited()


async def test_set_goal_budget_mocked(mock_monarch_client):
    mock_monarch_client.set_savings_goal_budget_amount.return_value = {
        "setSavingsGoalBudgetAmount": {"success": True}
    }
    result = json.loads(
        await set_savings_goal_budget_amount("goal-1", "2032-10-31", 20.5)
    )
    assert result["setSavingsGoalBudgetAmount"]["success"] is True
    mock_monarch_client.set_savings_goal_budget_amount.assert_awaited_once_with(
        goal_id="goal-1",
        month="2032-10-31",
        amount=20.5,
        apply_to_future=False,
        account_id=None,
    )


@pytest.mark.parametrize("amount", [-10.25, -1, float("nan"), float("inf"), True, "10"])
async def test_invalid_amount_never_writes(amount, mock_monarch_client):
    assert (
        json.loads(
            await set_savings_goal_budget_amount("goal-1", "2032-10-01", amount)
        )["error"]
        is True
    )
    mock_monarch_client.set_savings_goal_budget_amount.assert_not_awaited()


async def test_invalid_goal_budget_fields_never_write(mock_monarch_client):
    assert (
        json.loads(await set_savings_goal_budget_amount("", "2032-10-01", 1))["error"]
        is True
    )
    assert (
        json.loads(await set_savings_goal_budget_amount("goal-1", "2032-02-30", 1))[
            "error"
        ]
        is True
    )
    assert (
        json.loads(
            await set_savings_goal_budget_amount(
                "goal-1", "2032-10-01", 1, account_id=" "
            )
        )["error"]
        is True
    )
    mock_monarch_client.set_savings_goal_budget_amount.assert_not_awaited()


async def test_archive_requires_explicit_acknowledgement(mock_monarch_client):
    assert json.loads(await archive_savings_goal("goal-1"))["error"] is True
    mock_monarch_client.archive_savings_goal.assert_not_awaited()
    mock_monarch_client.archive_savings_goal.return_value = {
        "archiveSavingsGoal": {"savingsGoal": {"id": "goal-1"}}
    }
    result = json.loads(await archive_savings_goal("goal-1", True))
    assert result["archiveSavingsGoal"]["savingsGoal"]["id"] == "goal-1"
    mock_monarch_client.archive_savings_goal.assert_awaited_once_with("goal-1")


async def test_unarchive_mocked(mock_monarch_client):
    mock_monarch_client.unarchive_savings_goal.return_value = {
        "unarchiveSavingsGoal": {"savingsGoal": {"id": "goal-1"}}
    }
    result = json.loads(await unarchive_savings_goal("goal-1"))
    assert result["unarchiveSavingsGoal"]["savingsGoal"]["id"] == "goal-1"
    mock_monarch_client.unarchive_savings_goal.assert_awaited_once_with("goal-1")


async def test_upstream_failure_is_not_reported_as_success(mock_monarch_client):
    mock_monarch_client.set_savings_goal_budget_amount.side_effect = RuntimeError(
        "Monarch unavailable"
    )
    result = json.loads(await set_savings_goal_budget_amount("goal-1", "2032-10-01", 1))
    assert result["error"] is True
    assert "Monarch unavailable" in result["message"]


@pytest.fixture
def funded_goal(mock_monarch_client):
    goal = {
        "id": "goal-1",
        "archivedAt": None,
        "currentBalance": 100,
        "allocationAmountsByAccount": [
            {"account": {"id": "account-1", "linkedGoal": None}, "totalAmount": 25},
        ],
    }
    mock_monarch_client.get_savings_goal.return_value = {"savingsGoal": goal}
    return goal


@pytest.mark.parametrize("include_in_budget", [True, False])
async def test_withdrawal_matches_monarch_web_contract(
    funded_goal, mock_monarch_client, include_in_budget
):
    mock_monarch_client.gql_call.return_value = {
        "createSavingsGoalWithdrawal": {
            "goalEvent": {
                "id": "withdrawal-1",
                "goal": {"id": "goal-1"},
                "account": {"id": "account-1"},
            },
        },
    }
    result = json.loads(
        await withdraw_from_savings_goal(
            "goal-1", "account-1", 10.25, "2032-03-05", include_in_budget
        )
    )
    assert result["createSavingsGoalWithdrawal"]["goalEvent"]["id"] == "withdrawal-1"
    mock_monarch_client.get_savings_goal.assert_awaited_once_with("goal-1")
    mock_monarch_client.set_savings_goal_budget_amount.assert_not_awaited()
    mock_monarch_client.create_transaction.assert_not_awaited()
    mock_monarch_client.gql_call.assert_awaited_once()
    call = mock_monarch_client.gql_call.await_args.kwargs
    assert call["operation"] == "Common_WithdrawFromSavingsGoal"
    assert call["variables"] == {
        "input": {
            "id": "goal-1",
            "accountId": "account-1",
            "amount": 10.25,
            "date": "2032-03-05",
            "includeInBudget": include_in_budget,
        }
    }
    query = print_ast(call["graphql_query"].document)
    assert (
        "mutation Common_WithdrawFromSavingsGoal($input: CreateSavingsGoalWithdrawalInput!)"
        in query
    )
    assert "createSavingsGoalWithdrawal(input: $input)" in query


@pytest.mark.parametrize(
    "condition",
    ["archived", "missing", "fully_allocated", "insufficient", "goal_insufficient"],
)
async def test_ineligible_withdrawal_never_writes(
    condition, funded_goal, mock_monarch_client
):
    allocation = funded_goal["allocationAmountsByAccount"][0]
    if condition == "archived":
        funded_goal["archivedAt"] = "2032-03-04"
    elif condition == "missing":
        allocation["account"]["id"] = "other"
    elif condition == "fully_allocated":
        allocation["account"]["linkedGoal"] = {"id": "goal-1"}
    elif condition == "insufficient":
        allocation["totalAmount"] = 5
    elif condition == "goal_insufficient":
        funded_goal["currentBalance"] = 5

    result = json.loads(
        await withdraw_from_savings_goal(
            "goal-1", "account-1", 10.25, "2032-03-05", True
        )
    )
    assert result["error"] is True
    mock_monarch_client.gql_call.assert_not_awaited()


async def test_withdrawal_missing_event_is_not_retried(
    funded_goal, mock_monarch_client
):
    mock_monarch_client.gql_call.return_value = {
        "createSavingsGoalWithdrawal": {"goalEvent": None}
    }
    result = json.loads(
        await withdraw_from_savings_goal(
            "goal-1", "account-1", 10.25, "2032-03-05", True
        )
    )
    assert result["error"] is True
    assert "check goal activity before retrying" in result["message"]
    mock_monarch_client.gql_call.assert_awaited_once()


@pytest.mark.parametrize(
    "amount,date,include",
    [
        (0, "2032-03-05", True),
        (-10.25, "2032-03-05", True),
        (float("nan"), "2032-03-05", True),
        (True, "2032-03-05", True),
        (0.001, "2032-03-05", True),
        (1, "2032-02-30", True),
        (1, "2032-03-05", "false"),
    ],
)
async def test_invalid_withdrawal_fails_before_read(
    amount, date, include, mock_monarch_client
):
    result = json.loads(
        await withdraw_from_savings_goal("goal-1", "account-1", amount, date, include)
    )
    assert result["error"] is True
    mock_monarch_client.get_savings_goal.assert_not_awaited()
    mock_monarch_client.gql_call.assert_not_awaited()
