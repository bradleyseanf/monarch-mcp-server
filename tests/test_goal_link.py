"""Mock-only regression tests for modern savings-goal linking."""

import json
from graphql import print_ast
import pytest
from monarch_mcp_server.app import mcp
from monarch_mcp_server.tools.goal_link import (
    link_transaction_to_savings_goal,
    unlink_transaction_from_savings_goal,
    create_goal_account_allocation,
    update_goal_account_allocation,
    delete_goal_account_allocation,
)
from monarch_mcp_server.tools.transactions import update_transaction


async def test_goal_link_tools_registered():
    names = {tool.name for tool in await mcp.list_tools()}
    assert {
        "link_transaction_to_savings_goal",
        "unlink_transaction_from_savings_goal",
        "create_goal_account_allocation",
        "update_goal_account_allocation",
        "delete_goal_account_allocation",
    } <= names


@pytest.mark.parametrize("transaction_id", ["ordinary-1", "split-child-1"])
async def test_link_and_readback(mock_monarch_client, transaction_id):
    mock_monarch_client.gql_call.side_effect = [
        {"linkTransactionToGoal": {"goalEvent": {"id": "event-1"}, "errors": None}},
        {
            "getTransaction": {
                "id": transaction_id,
                "savingsGoalEvent": {"id": "event-1", "goal": {"id": "goal-1"}},
            }
        },
    ]
    result = json.loads(
        await link_transaction_to_savings_goal(transaction_id, "goal-1", "account-1")
    )
    assert result["verified"] is True
    first, second = mock_monarch_client.gql_call.await_args_list
    assert first.kwargs["variables"] == {
        "input": {
            "transactionId": transaction_id,
            "goalId": "goal-1",
            "accountId": "account-1",
        }
    }
    assert "linkTransactionToGoal" in print_ast(first.kwargs["graphql_query"].document)
    assert second.kwargs["variables"] == {"id": transaction_id}
    assert "savingsGoalEvent" in print_ast(second.kwargs["graphql_query"].document)
    mock_monarch_client.update_transaction.assert_not_awaited()
    mock_monarch_client.update_transaction_splits.assert_not_awaited()


async def test_unlink_and_readback(mock_monarch_client):
    mock_monarch_client.gql_call.side_effect = [
        {"linkTransactionToGoal": {"goalEvent": None, "errors": None}},
        {"getTransaction": {"id": "split-child-1", "savingsGoalEvent": None}},
    ]
    result = json.loads(await unlink_transaction_from_savings_goal("split-child-1"))
    assert result["verified"] is True
    assert mock_monarch_client.gql_call.await_args_list[0].kwargs["variables"] == {
        "input": {"transactionId": "split-child-1", "goalId": None}
    }


async def test_payload_error_and_readback_mismatch_are_failures(mock_monarch_client):
    mock_monarch_client.gql_call.return_value = {
        "linkTransactionToGoal": {
            "goalEvent": None,
            "errors": {"message": "Not eligible"},
        }
    }
    result = json.loads(
        await link_transaction_to_savings_goal("split-child-1", "goal-1")
    )
    assert result["error"] is True
    assert mock_monarch_client.gql_call.await_count == 1
    mock_monarch_client.gql_call.reset_mock()
    mock_monarch_client.gql_call.side_effect = [
        {"linkTransactionToGoal": {"goalEvent": {"id": "event-1"}, "errors": None}},
        {"getTransaction": {"id": "split-child-1", "savingsGoalEvent": None}},
    ]
    result = json.loads(
        await link_transaction_to_savings_goal("split-child-1", "goal-1")
    )
    assert result["error"] is True


async def test_existing_update_goal_routes_to_modern_mutation(mock_monarch_client):
    mock_monarch_client.gql_call.side_effect = [
        {"linkTransactionToGoal": {"goalEvent": {"id": "event-1"}, "errors": None}},
        {
            "getTransaction": {
                "id": "split-child-1",
                "savingsGoalEvent": {"id": "event-1", "goal": {"id": "goal-1"}},
            }
        },
    ]
    result = json.loads(await update_transaction("split-child-1", goal_id="goal-1"))
    assert result["goal_link"]["verified"] is True
    mock_monarch_client.update_transaction.assert_not_awaited()


@pytest.mark.parametrize(
    "tool,key",
    [
        (create_goal_account_allocation, "createGoalAccountAllocation"),
    ],
)
async def test_allocation_writes_mocked(tool, key, mock_monarch_client):
    mock_monarch_client.gql_call.return_value = {
        key: {"goalAccountAllocation": {"id": "allocation-1"}, "errors": None}
    }
    result = json.loads(await tool("goal-1", "account-1", 25.0))
    assert result[key]["goalAccountAllocation"]["id"] == "allocation-1"
    assert mock_monarch_client.gql_call.await_args.kwargs["variables"] == {
        "input": {
            "goalId": "goal-1",
            "accountId": "account-1",
            "amount": 25.0,
            "useEntireAccountBalance": False,
        }
    }


async def test_delete_allocation_mocked(mock_monarch_client):
    mock_monarch_client.gql_call.return_value = {
        "deleteGoalAccountAllocation": {"success": True, "errors": None}
    }
    result = json.loads(await delete_goal_account_allocation("goal-1", "account-1"))
    assert result["deleteGoalAccountAllocation"]["success"] is True


async def test_invalid_allocation_never_writes(mock_monarch_client):
    for amount in (-1, float("nan"), True, None):
        result = json.loads(
            await create_goal_account_allocation("goal-1", "account-1", amount)
        )
        assert result["error"] is True
    mock_monarch_client.gql_call.assert_not_awaited()


async def test_modern_allocation_is_not_a_legacy_goal(mock_monarch_client):
    from gql.transport.exceptions import TransportQueryError

    mock_monarch_client.gql_call.side_effect = TransportQueryError(
        "Not found", errors=[{"message": "Not found", "path": ["goalV2"]}]
    )
    result = json.loads(
        await update_goal_account_allocation("goal-1", "account-1", 15.50)
    )
    assert result["error"] is True
    assert "withdraw_from_savings_goal" in result["message"]
    call = mock_monarch_client.gql_call.await_args.kwargs
    assert mock_monarch_client.gql_call.await_count == 1
    assert call["operation"] == "GoalSelectAccounts"
    assert "query GoalSelectAccounts" in print_ast(call["graphql_query"].document)


async def test_legacy_allocation_update_uses_existing_pair(mock_monarch_client):
    mock_monarch_client.gql_call.side_effect = [
        {
            "goalV2": {
                "id": "goal-1",
                "accountAllocations": [{"account": {"id": "account-1"}}],
            }
        },
        {
            "updateGoalAccountAllocation": {
                "goalAccountAllocation": {"id": "allocation-1"},
                "errors": None,
            }
        },
    ]
    result = json.loads(
        await update_goal_account_allocation("goal-1", "account-1", 25.0)
    )
    assert (
        result["updateGoalAccountAllocation"]["goalAccountAllocation"]["id"]
        == "allocation-1"
    )
    read, write = mock_monarch_client.gql_call.await_args_list
    assert read.kwargs["variables"] == {"goalId": "goal-1"}
    assert write.kwargs["operation"] == "Common_UpdateGoalAccountAllocation"
    assert write.kwargs["variables"] == {
        "input": {
            "goalId": "goal-1",
            "accountId": "account-1",
            "amount": 25.0,
            "useEntireAccountBalance": False,
        }
    }


async def test_legacy_update_missing_account_does_not_create(mock_monarch_client):
    mock_monarch_client.gql_call.return_value = {
        "goalV2": {"id": "goal-1", "accountAllocations": [{"account": {"id": "other"}}]}
    }
    result = json.loads(await update_goal_account_allocation("goal-1", "account-1", 25))
    assert result["error"] is True
    assert "No existing legacy allocation" in result["message"]
    assert mock_monarch_client.gql_call.await_count == 1
